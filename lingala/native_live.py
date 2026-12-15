"""Private Gemini Live audio relay. The /live handler checks origin and opt-in."""

import asyncio
import base64
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
import json
import os

import aiohttp

# https://ai.google.dev/api/live and https://ai.google.dev/gemini-api/docs/live-guide
URL = ('wss://generativelanguage.googleapis.com/ws/'
       'google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent')
DEFAULT_MODEL = 'gemini-3.1-flash-live-preview'
MAX_TURNS = 12
MAX_PCM = 20 * 16_000 * 2
SESSION_SECONDS = 600
SETUP_SECONDS = 15
IDLE_SECONDS = 110  # Before the provider's 120-second inactivity close.
GENERATION_SECONDS = 60


class _Invalid(Exception):
    pass


def _setup(lang):
    model = os.environ.get('GEMINI_LIVE_MODEL', '').strip() or DEFAULT_MODEL
    language = 'Brazilian Portuguese' if lang == 'pt' else 'English'
    instruction = (
        f'Speak only in {language}. This is a casual voice chat for testing. '
        'Wait for the user to speak first. Reply naturally in one or two short sentences. '
        'Do not conduct an interview or ask for personal information.'
    )
    return {'setup': {
        'model': 'models/' + model.removeprefix('models/'),
        'generationConfig': {'responseModalities': ['AUDIO'], 'maxOutputTokens': 512},
        'systemInstruction': {'parts': [{'text': instruction}]},
        'realtimeInputConfig': {
            'automaticActivityDetection': {'disabled': True},
            'activityHandling': 'START_OF_ACTIVITY_INTERRUPTS',
        },
        'inputAudioTranscription': {},
        'outputAudioTranscription': {},
    }}


async def _no_redirect(session, context, params):
    # ws_connect follows HTTP redirects, including custom headers, by default.
    params.response.close()
    raise ValueError


async def _receive(gemini):
    message = await gemini.receive()
    if message.type not in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
        raise ValueError
    data = json.loads(message.data)
    if not isinstance(data, dict) or 'error' in data or 'goAway' in data:
        raise ValueError
    return data


def _is_end(message):
    if message.type == aiohttp.WSMsgType.TEXT and len(message.data) <= 128:
        with suppress(json.JSONDecodeError):
            return json.loads(message.data) == {'action': 'end'}
    return False


@dataclass
class _Turn:
    heard: str = ''
    prompt: str = ''
    ended: bool = False
    interrupted: bool = False


class _Relay:
    def __init__(self, ws, deadline):
        self.ws = ws
        self.deadline = deadline
        self.gemini = None
        self.count = 0
        self.pending = deque()

    def _timeout(self, seconds):
        self.deadline.reschedule(asyncio.get_running_loop().time() + seconds)

    async def upload(self):
        size = 0
        async for message in self.ws:
            if self.gemini is None:
                raise _Invalid  # No audio before setupComplete.
            if message.type == aiohttp.WSMsgType.BINARY:
                pcm = message.data
                if not pcm or len(pcm) % 2 or size + len(pcm) > MAX_PCM or pcm.startswith(b'RIFF'):
                    raise _Invalid
                if not size:
                    if self.count >= MAX_TURNS:
                        raise _Invalid
                    self.count += 1
                    self.pending.append(_Turn())
                    await self.gemini.send_json({'realtimeInput': {'activityStart': {}}})
                size += len(pcm)
                self._timeout(IDLE_SECONDS)
                audio = {'mimeType': 'audio/pcm;rate=16000',
                         'data': base64.b64encode(pcm).decode('ascii')}
                await self.gemini.send_json({'realtimeInput': {'audio': audio}})
            elif size and _is_end(message):
                size = 0
                self.pending[-1].ended = True
                self._timeout(GENERATION_SECONDS)
                await self.gemini.send_json({'realtimeInput': {'activityEnd': {}}})
            else:
                raise _Invalid

    async def _content(self, content):
        # A new utterance can already be arriving when the previous answer
        # is interrupted. Gemini still sends turnComplete for that answer.
        if not self.pending:
            if content.get('modelTurn') or content.get('turnComplete'):
                raise ValueError
            return  # Late input transcriptions have no guaranteed ordering.
        turn = self.pending[0]
        self.pending[-1].heard += content.get('inputTranscription', {}).get('text', '')
        if content.get('interrupted') and not turn.interrupted:
            turn.interrupted = True
            await self.ws.send_json({'event': 'interrupted'})
        if not turn.interrupted:
            turn.prompt += content.get('outputTranscription', {}).get('text', '')
            for part in content.get('modelTurn', {}).get('parts', []):
                if 'inlineData' not in part:
                    continue
                blob = part['inlineData']
                if not turn.ended or blob['mimeType'].replace(' ', '') not in (
                        'audio/pcm;rate=24000', 'audio/pcm'):
                    raise ValueError
                pcm = base64.b64decode(blob['data'], validate=True)
                if not pcm or len(pcm) % 2:
                    raise ValueError
                await self.ws.send_bytes(pcm)
        if content.get('turnComplete'):
            if not turn.ended:
                raise ValueError
            self.pending.popleft()
            if not turn.interrupted:
                await self.ws.send_json({'event': 'turn', 'heard': turn.heard.strip(),
                                         'prompt': turn.prompt.strip()})
            if not self.pending:
                self._timeout(IDLE_SECONDS)

    async def download(self, lang, key):
        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(_no_redirect)
        async with aiohttp.ClientSession(trace_configs=[trace]) as client:
            async with client.ws_connect(URL, headers={'x-goog-api-key': key},
                                         timeout=aiohttp.ClientWSTimeout(ws_close=1)) as gemini:
                await gemini.send_json(_setup(lang))
                handshake = await _receive(gemini)
                if not isinstance(handshake.get('setupComplete'), dict):
                    raise ValueError
                self.gemini = gemini
                self._timeout(IDLE_SECONDS)
                await self.ws.send_json({'event': 'ready'})
                while self.count < MAX_TURNS or self.pending:
                    data = await _receive(gemini)
                    if 'serverContent' in data:
                        await self._content(data['serverContent'])
                    # The provider may announce a resumable session between the
                    # last PCM block and turnComplete. Never retain the handle.
                    elif not ('usageMetadata' in data or 'sessionResumptionUpdate' in data):
                        raise ValueError


async def run(ws, lang):
    """Relay one opted-in conversation and close both sockets on either exit."""
    error = None
    try:
        if lang not in ('pt', 'en'):
            raise _Invalid
        if os.environ.get('LIVE_CLOUD') != '1':
            raise ValueError
        key = os.environ.get('GEMINI_API_KEY', '').strip()
        if not key:
            raise ValueError
        async with asyncio.timeout(SESSION_SECONDS), asyncio.timeout(SETUP_SECONDS) as deadline:
            relay = _Relay(ws, deadline)
            # Read the browser even while connecting, so a disconnect cancels setup too.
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
        error = 'provider'  # Never expose provider payloads, headers or close reasons.
    finally:
        if error and not ws.closed:
            with suppress(Exception):
                await ws.send_json({'error': error})
        with suppress(Exception):
            await ws.close()
