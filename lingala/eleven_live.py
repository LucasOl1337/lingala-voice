"""Private /live relay: Scribe v2 Realtime -> Gemini SSE -> ElevenLabs Flash or v3.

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

from . import live_cloud
from .native_live import _no_redirect

ELEVEN = 'wss://api.elevenlabs.io/v1'
ELEVEN_HTTP = live_cloud.ELEVEN
GEMINI = live_cloud.GEMINI
LANGUAGES = {'pt': 'Brazilian Portuguese', 'en': 'English', 'ln': 'Kinshasa Lingala'}
SESSION_SECONDS = 600
SETUP_SECONDS = 15
IDLE_SECONDS = 90
ANSWER_SECONDS = 25
MAX_TURNS = 12
MAX_AUDIO = 30 * 24_000 * 2
CONTAINER_HEADERS = (b'RIFF', b'ID3', b'OggS', b'fLaC')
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
    instruction = (
        f'Casual voice chat in {LANGUAGES[lang]} only. Give the answer first, in one short '
        'spoken sentence of at most 12 words. No preamble or formatting. Follow corrections. '
        'Do not interview, request or repeat personal data, or assess age or consent.'
    )
    if lang == 'ln':
        instruction += (' Respond only in natural Lingala as spoken in Kinshasa. '
                        'Never respond in French or English, even if the user switches languages.')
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

    async def phrases(self, stream, *, early):
        # Flash normally buffers at least 50 characters. Flush the first short
        # phrase immediately. HTTP v3 needs the complete answer after STOP.
        sent = 0
        async for text, final in stream:
            if text.strip() and 'firstTextMs' not in self.timing:
                self.mark('firstTextMs')
            self.prompt += text
            if len(self.prompt) > 500:
                raise ValueError
            if final or not early:
                continue
            end = self.prompt.rfind(' ') + 1
            phrase = self.prompt[:end].rstrip()
            if not sent and (phrase.endswith(('.', '!', '?', ',', ':')) or len(phrase.split()) >= 3):
                self.mark('firstFlushMs')
                yield phrase
                sent = end
        if not self.prompt.strip():
            raise ValueError
        tail = self.prompt[sent:].strip()
        if tail:
            if not sent:
                self.mark('firstFlushMs')
            yield tail


class _Relay:
    def __init__(self, ws, lang, deadline):
        self.ws = ws
        self.lang = lang
        self.deadline = deadline
        self.scribe = None
        self.tts = None  # Only Flash uses a persistent TTS WebSocket.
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
            synthesis = None
            if self.lang != 'ln':
                synthesis = setup.create_task(connect(
                    f'/text-to-speech/{voice_id}/multi-stream-input', tts_key,
                    model_id='eleven_flash_v2_5', output_format='pcm_24000', inactivity_timeout='180'))
        if synthesis is None:
            # Flash has no Lingala. Backpressure the HTTP stream behind the same
            # single browser writer and stale-context filter as Flash.
            self.v3_url = f'{ELEVEN_HTTP}/text-to-speech/{voice_id}/stream'
            self.v3_key = tts_key
            self.pcm = asyncio.Queue(maxsize=1)
        else:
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
        if self.tts is not None and not old.closed:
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
        if self.tts is not None and self.turns > 1:
            await self._start_context(self.answer.context)
        stream = _generate(client, brain, self.lang, self.history + [('user', heard)])
        self.generation = tasks.create_task(self._speak(client, self.answer, stream))

    async def _speak(self, client, answer, stream):
        if self.tts is not None:
            async for phrase in answer.phrases(stream, early=True):
                await self.tts.send_json({'context_id': answer.context, 'text': phrase + ' ', 'flush': True})
            answer.closed = True
            await self.tts.send_json({'context_id': answer.context, 'close_context': True})
            return

        async for text in answer.phrases(stream, early=False):
            await self._stream_v3(client, answer.context, text)
        answer.closed = True
        await self.pcm.put({'contextId': answer.context, 'isFinal': True})

    async def _stream_v3(self, client, context, text):
        body = {'model_id': 'eleven_v3', 'language_code': self.lang, 'text': text}
        async with client.post(self.v3_url, params={'output_format': 'pcm_24000'},
                               headers={'xi-api-key': self.v3_key}, json=body,
                               allow_redirects=False) as response:
            if response.status != 200 or response.content_type not in (
                    'audio/pcm', 'audio/x-pcm', 'application/octet-stream'):
                raise ValueError
            pending = b''
            async for chunk in response.content.iter_chunked(8192):
                # HTTP boundaries can split a PCM16 sample or a container signature.
                block = pending + chunk
                if len(block) < 4 and any(h.startswith(block) for h in CONTAINER_HEADERS):
                    pending = block
                    continue
                end = len(block) - len(block) % 2
                pending = block[end:]
                if end:
                    await self.pcm.put({'contextId': context, 'audio': block[:end]})
            if pending:
                # The common audio validator rejects an incomplete final sample.
                await self.pcm.put({'contextId': context, 'audio': pending})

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
            pcm = event['audio']
            if self.tts is not None:
                pcm = base64.b64decode(pcm, validate=True)
            if not answer.audio_bytes:
                answer.mark('firstPcmMs')
            answer.audio_bytes += len(pcm)
            if (len(pcm) % 2 or answer.audio_bytes > MAX_AUDIO
                    or pcm.startswith(CONTAINER_HEADERS)):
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
        receive_audio = self.tts.receive_json if self.tts is not None else self.pcm.get
        audio = tasks.create_task(receive_audio())
        while True:
            done, _ = await asyncio.wait((transcript, audio), return_when=asyncio.FIRST_COMPLETED)
            if transcript in done:
                await self.transcript(transcript.result(), tasks, client, brain)
                transcript = tasks.create_task(self.scribe.receive_json())
            if audio in done:
                await self.audio(audio.result())
                audio = tasks.create_task(receive_audio())


async def run(ws, lang):
    """Run one opted-in conversation. Close both providers on any exit."""
    error = None
    try:
        if not isinstance(lang, str) or lang not in LANGUAGES:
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
