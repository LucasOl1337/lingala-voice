"""Voice relay: Gemini Live -> Eleven v3 (LN), Scribe -> Gemini -> Flash (PT/EN).

The caller checks loopback, origin and per-session opt-in. Only the browser
and this conversation's sockets share state. No recording or session resume.
"""

import asyncio
import base64
from contextlib import AsyncExitStack, suppress
from dataclasses import dataclass, field
import json
from time import monotonic

import aiohttp

from . import duplex, live_cloud
from .native_live import _no_redirect

ELEVEN = 'wss://api.elevenlabs.io/v1'
ELEVEN_HTTP = live_cloud.ELEVEN
GEMINI = live_cloud.GEMINI
SESSION_SECONDS = 600
SETUP_SECONDS = 15
IDLE_SECONDS = 90
ANSWER_SECONDS = 25
MAX_TURNS = 12
MAX_AUDIO = 30 * 24_000 * 2
FRAME_BYTES = 640  # 20 ms, PCM16LE mono at 16 kHz
BURST_SECONDS = 1


class _Invalid(Exception):
    pass


class _Done(Exception):
    """Normal exit of one side cancels the whole task group."""


async def _events(content):
    # https://ai.google.dev/api/generate-content#method:-models.streamgeneratecontent
    size = 0
    lines = []
    async for line in content:
        size += len(line)
        if size > 256 * 1024:
            raise ValueError
        if line.startswith(b'data:'):
            lines.append(line[5:].strip())
        elif not line.strip() and lines:
            yield json.loads(b'\n'.join(lines))
            lines.clear()


async def _generate(client, brain, lang, history):
    key, model = brain
    language = 'Brazilian Portuguese' if lang == 'pt' else 'English'
    instruction = (
        f'Casual voice chat in {language} only. Give the answer first, in one short '
        'spoken sentence of at most 12 words. No preamble or formatting. Follow corrections. '
        'Do not interview, request or repeat personal data, or assess age or consent.'
    )
    config = {'maxOutputTokens': 128}
    if model.startswith(('gemini-3-flash', 'gemini-3.1-flash-lite')):
        config['thinkingConfig'] = {'thinkingLevel': 'MINIMAL'}
    elif model.startswith('gemini-2.5-flash'):
        config['thinkingConfig'] = {'thinkingBudget': 0}
    body = {'systemInstruction': {'parts': [{'text': instruction}]},
            'contents': [{'role': role, 'parts': [{'text': text}]} for role, text in history],
            'generationConfig': config}
    async with client.post(f'{GEMINI}/{model}:streamGenerateContent', params={'alt': 'sse'},
                           headers={'x-goog-api-key': key}, json=body,
                           allow_redirects=False) as response:
        if response.status != 200 or response.content_type != 'text/event-stream':
            raise ValueError
        async for event in _events(response.content):
            if 'error' in event:
                raise ValueError
            candidate = event['candidates'][0]
            finish = candidate.get('finishReason')
            if finish and finish != 'STOP':
                raise ValueError
            for part in candidate.get('content', {}).get('parts', []):
                if 'text' in part and not part.get('thought'):
                    yield part['text'], bool(finish)
            if finish:
                return
        raise ValueError  # Truncated stream, not an answer.


@dataclass
class _Answer:
    context: str
    heard: str
    prompt: str = ''
    audio_bytes: int = 0
    closed: bool = False
    committed: float = field(default_factory=monotonic)
    timing: dict = field(default_factory=dict)

    def mark(self, name):
        # Durations only, relative to Scribe's commit. No session identifiers.
        self.timing[name] = round((monotonic() - self.committed) * 1000)

    async def speak(self, tts, stream):
        # Flash normally buffers at least 50 characters. Flush the first short
        # phrase immediately, but don't break a word at an SSE token boundary.
        sent = 0
        async for text, final in stream:
            if text.strip() and 'firstTextMs' not in self.timing:
                self.mark('firstTextMs')
            self.prompt += text
            if len(self.prompt) > 500:
                raise ValueError
            if final:
                continue
            end = self.prompt.rfind(' ') + 1
            phrase = self.prompt[:end].rstrip()
            if not sent and (phrase.endswith(('.', '!', '?', ',', ':')) or len(phrase.split()) >= 3):
                self.mark('firstFlushMs')
                await tts.send_json({'context_id': self.context, 'text': phrase + ' ', 'flush': True})
                sent = end
        if not self.prompt.strip():
            raise ValueError
        tail = self.prompt[sent:].strip()
        if tail:
            if not sent:
                self.mark('firstFlushMs')
            await tts.send_json({'context_id': self.context, 'text': tail + ' ', 'flush': True})
        self.closed = True
        await tts.send_json({'context_id': self.context, 'close_context': True})


class _Relay:
    def __init__(self, ws, lang, deadline):
        self.ws = ws
        self.lang = lang
        self.deadline = deadline
        self.scribe = None
        self.turns = 0
        self.answer = None
        self.history = []
        self.prefix = ''
        self.partial = ''
        self.partial_at = None

    def timeout(self, seconds):
        self.deadline.reschedule(asyncio.get_running_loop().time() + seconds)

    async def upload(self):
        # Keep receiving during setup and generation. Silence is sent too but
        # does NOT extend the idle deadline. Bound bursts even after a long gap.
        ahead = 0
        async for message in self.ws:
            if (self.scribe is None or message.type != aiohttp.WSMsgType.BINARY
                    or len(message.data) != FRAME_BYTES or message.data.startswith(b'RIFF')):
                raise _Invalid
            now = asyncio.get_running_loop().time()
            ahead = max(now, ahead) + .020
            if ahead > now + BURST_SECONDS:
                raise _Invalid
            await self.scribe.send_json({'message_type': 'input_audio_chunk', 'sample_rate': 16000,
                                         'audio_base_64': base64.b64encode(message.data).decode(),
                                         'commit': False})
        raise _Done

    async def _start_context(self, context):
        await self.tts.send_json({'context_id': context, 'text': ' ',
                                  'generation_config': {'chunk_length_schedule': [50, 80, 120, 160]}})

    async def connect(self, stack, client, voice):
        # https://elevenlabs.io/docs/api-reference/speech-to-text/v-1-speech-to-text-realtime
        # https://elevenlabs.io/docs/api-reference/text-to-speech/v-1-text-to-speech-voice-id-multi-stream-input
        stt_key, tts_key, voice_id = voice

        async def connect(path, key, **params):
            return await stack.enter_async_context(client.ws_connect(
                ELEVEN + path, headers={'xi-api-key': key}, params=dict(language_code=self.lang, **params),
                timeout=aiohttp.ClientWSTimeout(ws_close=1), max_msg_size=2 * 1024 * 1024))

        async with asyncio.TaskGroup() as setup:
            recognition = setup.create_task(connect(
                '/speech-to-text/realtime', stt_key, model_id='scribe_v2_realtime',
                audio_format='pcm_16000', commit_strategy='vad', vad_silence_threshold_secs='0.3',
                vad_threshold='0.35', min_speech_duration_ms='100', min_silence_duration_ms='100'))
            synthesis = setup.create_task(connect(
                f'/text-to-speech/{voice_id}/multi-stream-input', tts_key,
                model_id='eleven_flash_v2_5', output_format='pcm_24000', inactivity_timeout='180'))
        self.tts = synthesis.result()
        await self._start_context('1')
        scribe = recognition.result()
        if (await scribe.receive_json()).get('message_type') != 'session_started':
            raise ValueError
        self.scribe = scribe
        self.timeout(IDLE_SECONDS)
        await self.ws.send_json({'event': 'ready'})

    async def _speech(self):
        if self.answer is None:
            await self.ws.send_json({'event': 'speech'})  # Also stop buffered playback after turn.
            return
        old, self.answer = self.answer, None
        self.generation.cancel()
        await self.ws.send_json({'event': 'interrupted'})
        if not old.closed:
            await self.tts.send_json({'context_id': old.context, 'close_context': True})
        if self.turns == MAX_TURNS:
            raise _Done
        # A pause inside a sentence can create a Scribe commit. Retain the
        # question for its continuation, never the interrupted model text.
        self.prefix = old.heard + ' '

    async def transcript(self, event, tasks, client, brain):
        kind = event['message_type']
        if kind == 'warning':
            return
        if kind not in ('partial_transcript', 'committed_transcript'):
            raise ValueError
        text = event['text'].strip()
        if len(text) > 1000:
            raise ValueError
        if not any(c.isalnum() for c in text):
            return
        if not self.partial:
            await self._speech()
        heard = (self.prefix + text)[-1000:]
        if kind == 'partial_transcript':
            if heard != self.partial:
                if not self.partial:
                    self.partial_at = monotonic()
                self.partial = heard
                self.timeout(IDLE_SECONDS)
                await self.ws.send_json({'event': 'partial', 'heard': heard})
            return
        self.prefix = self.partial = ''
        self.timeout(ANSWER_SECONDS)
        self.turns += 1
        self.answer = _Answer(str(self.turns), heard)
        if self.partial_at is not None:
            self.answer.timing['partialToCommitMs'] = round((self.answer.committed - self.partial_at) * 1000)
            self.partial_at = None
        if self.turns > 1:
            await self._start_context(self.answer.context)
        stream = _generate(client, brain, self.lang, self.history + [('user', heard)])
        self.generation = tasks.create_task(self.answer.speak(self.tts, stream))

    async def audio(self, event):
        if 'error' in event:
            raise ValueError
        context = event['contextId']
        answer = self.answer
        if not answer or context != answer.context:
            # close_context cannot retract audio already in flight. Never let
            # those samples or a delayed isFinal reach the next response.
            if context not in {str(i) for i in range(1, self.turns + 1)}:
                raise ValueError
            return
        if event.get('audio'):
            pcm = base64.b64decode(event['audio'], validate=True)
            if not answer.audio_bytes:
                answer.mark('firstPcmMs')
            answer.audio_bytes += len(pcm)
            if (len(pcm) % 2 or answer.audio_bytes > MAX_AUDIO
                    or pcm.startswith((b'RIFF', b'ID3', b'OggS', b'fLaC'))):
                raise ValueError
            await self.ws.send_bytes(pcm)
        if event.get('isFinal', event.get('is_final')) is True:
            if not answer.closed or not answer.audio_bytes:
                raise ValueError
            prompt = ' '.join(answer.prompt.split())
            self.history = (self.history + [('user', answer.heard), ('model', prompt)])[-8:]
            self.answer = None
            await self.ws.send_json({'event': 'turn', 'heard': answer.heard, 'prompt': prompt,
                                     'timing': answer.timing})
            if self.turns == MAX_TURNS:
                raise _Done
            self.timeout(IDLE_SECONDS)
        elif not event.get('audio'):
            raise ValueError

    async def relay(self, tasks, client, brain):
        # One writer to the browser. If both sides are ready, the new speech
        # invalidates the old context before considering its next PCM block.
        transcript = tasks.create_task(self.scribe.receive_json())
        audio = tasks.create_task(self.tts.receive_json())
        while True:
            done, _ = await asyncio.wait((transcript, audio), return_when=asyncio.FIRST_COMPLETED)
            if transcript in done:
                await self.transcript(transcript.result(), tasks, client, brain)
                transcript = tasks.create_task(self.scribe.receive_json())
            if audio in done:
                await self.audio(audio.result())
                audio = tasks.create_task(self.tts.receive_json())


async def _lingala_voice(client, text):
    """Read only the answer, never the user's audio or the conversation history."""
    voice = live_cloud._voice()
    if not voice or not text or len(text) > 1000:
        raise ValueError
    _, tts_key, voice_id = voice
    url = f'{ELEVEN_HTTP}/text-to-speech/{voice_id}/stream'
    body = {'model_id': 'eleven_v3', 'language_code': 'ln', 'text': text}
    async with asyncio.timeout(ANSWER_SECONDS), client.post(
            url, params={'output_format': 'pcm_24000'}, headers={'xi-api-key': tts_key},
            json=body, allow_redirects=False) as response:
        if response.status != 200 or response.content_type not in (
                'audio/pcm', 'audio/x-pcm', 'application/octet-stream'):
            raise ValueError
        size = 0
        pending = b''
        async for chunk in response.content.iter_chunked(8192):
            block = pending + chunk
            if not size:
                if len(block) < 4:
                    pending = block
                    continue
                if block.startswith((b'RIFF', b'ID3', b'OggS', b'fLaC')):
                    raise ValueError
            end = len(block) - len(block) % 2
            pending = block[end:]
            size += end
            if size > MAX_AUDIO:
                raise ValueError
            if end:
                yield block[:end]
        if pending or not size:
            raise ValueError


async def run(ws, lang):
    """Run one opted-in conversation. Close both providers on any exit."""
    if lang == 'ln':
        # Scribe Realtime failed setup with ln. Only Gemini receives the mic.
        return await duplex.run(ws, lang, synthesize=_lingala_voice)
    error = None
    try:
        if lang not in live_cloud.LANGUAGES:
            raise _Invalid
        voice, brain = live_cloud._voice(), live_cloud._brain('gemini')
        if not voice or not brain:
            raise ValueError
        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(_no_redirect)
        async with (asyncio.timeout(SESSION_SECONDS), asyncio.timeout(SETUP_SECONDS) as deadline,
                    aiohttp.ClientSession(trace_configs=[trace], cookie_jar=aiohttp.DummyCookieJar()) as client,
                    AsyncExitStack() as stack, asyncio.TaskGroup() as tasks):
            relay = _Relay(ws, lang, deadline)
            tasks.create_task(relay.upload())
            await relay.connect(stack, client, voice)
            await relay.relay(tasks, client, brain)
    except* _Done:
        pass
    except* _Invalid:
        error = 'invalid'
    except* TimeoutError:
        error = 'timeout'
    except* Exception:
        error = 'provider'  # No provider messages, HTTP errors or close details.
    finally:
        if error and not ws.closed:
            with suppress(Exception):
                await ws.send_json({'error': error})
        with suppress(Exception):
            await ws.close()
