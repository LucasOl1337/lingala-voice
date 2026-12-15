"""Opted-in Gemini Live relay with server-side VAD. /live checks origin and consent."""

import asyncio
import base64
from collections import deque
from contextlib import suppress
import os
import struct

import aiohttp

from .native_live import (DEFAULT_MODEL, MAX_TURNS, SESSION_SECONDS, SETUP_SECONDS, URL,
                          _Invalid, _no_redirect, _receive)

FRAME_BYTES = 640  # 20 ms of mono PCM16 at 16 kHz
FRAMES_PER_SECOND = 50
BURST_SECONDS = 1  # Allow browser scheduling jitter, not a prerecorded dump.
IDLE_SECONDS = 90
MAX_CAPTION = 4096


class _Pause:
    """One optional endpoint hint, never a gate on microphone samples."""

    def __init__(self):
        self.levels = deque(maxlen=100)  # Two seconds of power levels, not PCM.
        self.quiet = 0

    def detected(self, pcm):
        samples = struct.unpack('<320h', pcm)
        power = sum(x * x for x in samples) / len(samples)
        # Require a ~40 dB drop for quiet voices too. Avoid counting quiet
        # consonants as silence, especially at the end of a sentence.
        floor = max(4 ** 2, min(32 ** 2, max(self.levels, default=0) / 10000))
        if power <= floor:
            self.quiet += 1
        else:
            # After a hesitation require fresh evidence, rather than treating
            # an isolated word as the endpoint of the entire conversation.
            if self.quiet >= 7:
                self.levels.clear()
            self.quiet = 0
        self.levels.append(power)
        if self.quiet != 13:
            return False
        active = sorted(p for p in self.levels if p >= 64 ** 2)
        self.levels.clear()
        # At least 900 ms of activity, with 6 dB of modulation even after
        # ignoring two outliers at either end. Reject clicks and steady hum.
        return len(active) >= 45 and active[-3] >= 4 * active[2]


def _setup(lang):
    model = os.environ.get('GEMINI_LIVE_MODEL', '').strip() or DEFAULT_MODEL
    model = model.removeprefix('models/')
    language = {'pt': 'Brazilian Portuguese', 'en': 'English',
                'ln': 'Lingala (Kinshasa, Democratic Republic of the Congo)'}[lang]
    instruction = (
        f'Speak only in {language}. Wait for the user to speak first. '
        'Have a natural conversation. Answer directly in one or two short sentences. '
        'Listen for corrections. If interrupted, follow the new request. '
        'Do not conduct an interview or ask for personal information.'
    )
    if lang == 'ln':
        instruction += (
            ' The user is speaking Lingala, not French or Swahili. '
            'Use natural spoken Lingala, not a translation. If unclear, ask in Lingala: '
            'Okoki kozongela?'
        )
    generation = {'responseModalities': ['AUDIO'], 'maxOutputTokens': 512}
    # 3.1 Flash Live uses thinkingLevel, not 2.5's thinkingBudget. Other
    # configured models may not support this field, so keep their defaults.
    if model == 'gemini-3.1-flash-live-preview':
        generation['thinkingConfig'] = {'thinkingLevel': 'MINIMAL'}
    return {'setup': {
        'model': 'models/' + model,
        'generationConfig': generation,
        'systemInstruction': {'parts': [{'text': instruction}]},
        'realtimeInputConfig': {
            'automaticActivityDetection': {
                'disabled': False,
                'startOfSpeechSensitivity': 'START_SENSITIVITY_HIGH',
                'endOfSpeechSensitivity': 'END_SENSITIVITY_LOW',
                'prefixPaddingMs': 160,
                'silenceDurationMs': 260,
            },
            'activityHandling': 'START_OF_ACTIVITY_INTERRUPTS',
        },
        'inputAudioTranscription': {},
        'outputAudioTranscription': {},
    }}


class _Relay:
    def __init__(self, ws, deadline, synthesize):
        self.synthesize = synthesize
        self.reading = None
        self.ws = ws
        self.deadline = deadline
        self.gemini = None
        self.has_input = False
        self.count = 0
        self.pause = _Pause()
        self.heard = self.prompt = ''
        self.playing = self.interrupted = False

    def _activity(self):
        # Continuous microphone frames (including noise) are not interaction.
        self.deadline.reschedule(asyncio.get_running_loop().time() + IDLE_SECONDS)

    async def upload(self):
        loop = asyncio.get_running_loop()
        audio_time = 0
        frames = 0
        async for message in self.ws:
            # The browser is still streaming during Gemini's close handshake.
            # Do not turn a normal final turn into a failed write upstream.
            if self.count >= MAX_TURNS:
                continue
            if self.gemini is None or message.type != aiohttp.WSMsgType.BINARY:
                raise _Invalid
            pcm = message.data
            if len(pcm) != FRAME_BYTES or pcm.startswith(b'RIFF'):
                raise _Invalid
            now = loop.time()
            audio_time = max(now, audio_time) + 1 / FRAMES_PER_SECOND
            frames += 1
            if audio_time > now + BURST_SECONDS or frames > SESSION_SECONDS * FRAMES_PER_SECOND:
                raise _Invalid
            if not self.has_input and any(pcm):
                self.has_input = True
            audio = {'mimeType': 'audio/pcm;rate=16000',
                     'data': base64.b64encode(pcm).decode('ascii')}
            await self.gemini.send_json({'realtimeInput': {'audio': audio}})
            # https://ai.google.dev/gemini-api/docs/live-api/capabilities#hybrid-vad
            # The next PCM frame reopens the stream. Never force an endpoint
            # during playback, when microphone energy may be speaker echo.
            if (not self.playing or self.interrupted) and self.pause.detected(pcm):
                await self.gemini.send_json({'realtimeInput': {'audioStreamEnd': True}})

    async def _audio(self, blob):
        if not self.has_input or blob['mimeType'].replace(' ', '') not in (
                'audio/pcm;rate=24000', 'audio/pcm'):
            raise ValueError
        pcm = base64.b64decode(blob['data'], validate=True)
        # https://ai.google.dev/gemini-api/docs/live-api/best-practices#streaming-guidelines
        if not self.playing and len(pcm) <= 4 and not any(pcm):
            return
        if not pcm or len(pcm) % 2:
            raise ValueError
        if not self.playing:
            self.pause = _Pause()
            self.playing = True
        self._activity()
        if self.synthesize is None:
            await self.ws.send_bytes(pcm)

    async def _read(self, turn):
        if not self.has_input or not turn['prompt']:
            raise ValueError
        async for pcm in self.synthesize(self.client, turn['prompt']):
            await self.ws.send_bytes(pcm)
        await self.ws.send_json(turn)

    async def _stop_reading(self):
        # Gemini may already have completed its turn when the user interrupts
        # ElevenLabs. Stop that HTTP stream before delivering new captions.
        if self.reading is not None:
            reading, self.reading = self.reading, None
            if reading.cancel():
                with suppress(asyncio.CancelledError):
                    await reading
                await self.ws.send_json({'event': 'interrupted'})
            else:
                await reading

    async def _content(self, content):
        # https://ai.google.dev/api/live#BidiGenerateContentServerContent
        # An interruption is followed by turnComplete, not generationComplete.
        # Drop old output immediately, but keep any new user speech in between.
        if content.get('interrupted') and not self.interrupted:
            self.interrupted = True
            self.prompt = ''
            # Only a reply that reached playback separates two user turns.
            # Before the first PCM, Gemini may have mistaken a pause for an
            # endpoint. Keep that caption when the user continues speaking.
            if self.playing:
                self.heard = ''
            elif self.heard:
                self.heard = self.heard.rstrip() + ' '
            self._activity()
            await self.ws.send_json({'event': 'interrupted'})
        text = content.get('inputTranscription', {}).get('text', '')
        if text:
            await self._stop_reading()
            self._activity()
            if self.heard.endswith(' '):
                text = text.lstrip()
            self.heard = (self.heard + text)[:MAX_CAPTION]
            await self.ws.send_json({'event': 'partial', 'heard': self.heard.strip()})
        if not self.interrupted:
            text = content.get('outputTranscription', {}).get('text', '')
            self.prompt = (self.prompt + text)[:MAX_CAPTION]
            for part in content.get('modelTurn', {}).get('parts', []):
                if 'inlineData' in part:
                    await self._audio(part['inlineData'])
        if content.get('turnComplete'):
            if not self.interrupted:
                turn = {'event': 'turn', 'heard': self.heard.strip(), 'prompt': self.prompt.strip()}
                if self.synthesize is None:
                    await self.ws.send_json(turn)
                else:
                    await self._stop_reading()
                    self.reading = self.tasks.create_task(self._read(turn))
                self.heard = self.prompt = ''
            self.playing = self.interrupted = False
            self.count += 1

    async def download(self, lang, key):
        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(_no_redirect)
        async with aiohttp.ClientSession(trace_configs=[trace], cookie_jar=aiohttp.DummyCookieJar()) as client:
            self.client = client
            async with client.ws_connect(URL, headers={'x-goog-api-key': key},
                                         timeout=aiohttp.ClientWSTimeout(ws_close=1)) as gemini, asyncio.TaskGroup() as tasks:
                self.tasks = tasks
                await gemini.send_json(_setup(lang))
                handshake = await _receive(gemini)
                if not isinstance(handshake.get('setupComplete'), dict):
                    raise ValueError
                self.gemini = gemini
                self._activity()
                await self.ws.send_json({'event': 'ready'})
                while self.count < MAX_TURNS:
                    data = await _receive(gemini)
                    if 'serverContent' in data:
                        await self._content(data['serverContent'])
                    elif 'voiceActivity' in data:
                        if data['voiceActivity'].get('type') == 'ACTIVITY_START':
                            self._activity()
                            await self._stop_reading()
                            await self.ws.send_json({'event': 'speech'})
                    elif not ('usageMetadata' in data or 'sessionResumptionUpdate' in data):
                        raise ValueError


async def run(ws, lang, *, synthesize=None):
    """Close both sockets on timeout, either disconnect or the last response."""
    error = None
    try:
        if lang not in ('pt', 'en', 'ln'):
            raise _Invalid
        key = os.environ.get('GEMINI_API_KEY', '').strip()
        if os.environ.get('LIVE_CLOUD') != '1' or not key:
            raise ValueError
        async with asyncio.timeout(SESSION_SECONDS), asyncio.timeout(SETUP_SECONDS) as deadline:
            relay = _Relay(ws, deadline, synthesize)
            # Also watch for disconnects during connection and setup.
            tasks = (asyncio.create_task(relay.upload()),
                     asyncio.create_task(relay.download(lang, key)))
            try:
                done, _ = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
                for task in done:
                    task.result()
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
    except _Invalid:
        error = 'invalid'
    except TimeoutError:
        error = 'timeout'
    except Exception:
        error = 'provider'  # Do not forward upstream errors or session handles.
    finally:
        if error and not ws.closed:
            with suppress(Exception):
                await ws.send_json({'error': error})
        with suppress(Exception):
            await ws.close()
