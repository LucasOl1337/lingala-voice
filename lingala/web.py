"""In-memory voice preview. Run with python -m lingala.web."""

import asyncio
import base64
from functools import lru_cache
import io
import json
import os
from pathlib import Path
import wave

from aiohttp import WSMsgType, web

from . import live
from .dialogue import Interview, OPENING
from .live import InvalidTurn

ROOT = Path(__file__).resolve().parents[1]
EXAMPLES = {stage: ROOT / 'demo' / f'{number:02}.wav' for number, stage in enumerate(
    ('consent', 'age', 'perception', 'probe', 'information', 'closing'), 1
)}
WEB_OPENING = (
    'Mbote! Tozali komeka lisolo na ntina na mangwele. '
    'Kosangana ezali na bolingi na yo. '
    'Tokobomba mongongo mpe biyano na yo te. '
    'Okoki koleka motuna to kotika lisolo ntango nyonso. '
    'Ondimi kosangana?'
)
RATE = 16_000
MAX_PCM = 20 * RATE * 2
MAX_SESSIONS = 4
IDLE_SECONDS = 120
TURN_SECONDS = 60


def _input(message, stage):
    if message.type == WSMsgType.BINARY:
        pcm = message.data
        if 0 < len(pcm) <= MAX_PCM and len(pcm) % 2 == 0 and not pcm.startswith(b'RIFF'):
            return pcm
    if message.type == WSMsgType.TEXT and len(message.data) <= 128:
        try:
            if json.loads(message.data) == {'action': 'example'}:
                return EXAMPLES[stage]
        except json.JSONDecodeError:
            pass
    raise InvalidTurn


def _wav(pcm):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as clip:
        clip.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        clip.writeframes(pcm)
    return base64.b64encode(buffer.getvalue()).decode('ascii')


def _load_speech():
    from .speech import Speech
    return Speech()


class Engine:
    def __init__(self, speech):
        self.speech = speech
        self.lock = asyncio.Lock()
        # Interview returns only public, predefined prompts, never user text.
        self.audio = lru_cache(maxsize=48)(lambda prompt: _wav(speech.synthesize(prompt)))

    def transcribe(self, source):
        if isinstance(source, Path):
            with wave.open(str(source)) as clip:
                source = clip.readframes(clip.getnframes())
        # Match the endpoint silence of the offline speech tests (200/480 ms).
        return self.speech.transcribe(bytes(6400) + source + bytes(15360))

    async def infer(self, operation, arg):
        # At most one waiter per live session. A disconnect removes the waiter,
        # but a native inference already running owns the lock until it exits.
        await self.lock.acquire()
        job = asyncio.get_running_loop().run_in_executor(None, operation, arg)
        job.add_done_callback(self._finished)
        return await asyncio.shield(job)

    def _finished(self, job):
        self.lock.release()
        if not job.cancelled():
            job.exception()  # Also consume errors after a client has disconnected.

    async def reply(self, interview, source):
        if source is None:
            heard = ''
            prompt = interview.start()
        else:
            heard = await self.infer(self.transcribe, source)
            prompt = interview.respond(heard)
        # A clarification can prefix the original opening. Keep CLI policy intact.
        prompt = prompt.replace(OPENING, WEB_OPENING)
        result = interview.result()
        reply = dict(stage=interview.stage, status=result['status'], prompt=prompt,
                     heard=heard, audio=await self.infer(self.audio, prompt))
        if interview.done:
            reply['themes'] = result['themes']
        return reply


async def _turns(ws, respond, read_turn):
    source = None
    while True:
        # Keep reading during ASR/TTS so closing the socket cancels immediately.
        incoming = asyncio.create_task(ws.receive())
        reply = asyncio.create_task(respond(source))
        source = None
        try:
            async with asyncio.timeout(TURN_SECONDS):
                await asyncio.wait((incoming, reply), return_when=asyncio.FIRST_COMPLETED)
                if incoming.done():
                    if incoming.result().type in (WSMsgType.BINARY, WSMsgType.TEXT):
                        raise InvalidTurn  # No pipelined answers before the question.
                    return
                response = reply.result()
                await ws.send_json(response)
            if response['status'] not in ('in_progress', 'active'):
                return
            async with asyncio.timeout(IDLE_SECONDS):
                message = await incoming
                if message.type not in (WSMsgType.BINARY, WSMsgType.TEXT):
                    return
                source = await read_turn(message)
                del message
                if source is None:
                    return
        finally:
            incoming.cancel()
            reply.cancel()
            await asyncio.gather(incoming, reply, return_exceptions=True)


async def create_app(origin):
    engine = Engine(await asyncio.to_thread(_load_speech))
    bridge = await asyncio.to_thread(live.Bridge, engine, _wav)
    sessions = set()

    async def health(request):
        return web.json_response({'ok': True})

    async def options(request):
        private = live.private_request(request, origin)
        return web.json_response(bridge.options(private), headers={'Cache-Control': 'no-store'})

    async def guided(ws):
        interview = Interview()

        async def read_turn(message):
            return _input(message, interview.stage)

        await _turns(ws, lambda source: engine.reply(interview, source), read_turn)

    async def conversation(ws, private):
        deadline = asyncio.get_running_loop().time() + live.SESSION_SECONDS
        async with asyncio.timeout(min(IDLE_SECONDS, live.SESSION_SECONDS)):
            message = await ws.receive()
        if message.type not in (WSMsgType.BINARY, WSMsgType.TEXT):
            return
        config = live.configure(message, bridge.options(private))
        if config.stream:
            await bridge.relays[config.voice].run(ws, config.lang)
            return
        if config.brain == live.NATIVE:
            # Older clients use explicit utterance boundaries.
            await bridge.native.run(ws, config.lang)
            return
        session = live.Session(bridge, config)
        async with asyncio.timeout_at(deadline):
            await _turns(ws, session.reply, lambda message: live.read_pcm(ws, message, MAX_PCM))

    async def socket(request):
        if not origin or request.headers.getall('Origin', []) != [origin]:
            raise web.HTTPForbidden()
        is_live = request.path == '/live'
        private = is_live and live.private_request(request, origin)
        # Leave room to return 'invalid' for a turn just over 20 seconds.
        ws = web.WebSocketResponse(max_msg_size=MAX_PCM + 65536, compress=False,
                                   heartbeat=25, timeout=3)
        await ws.prepare(request)
        try:
            if len(sessions) >= MAX_SESSIONS:
                error = 'busy'
            else:
                sessions.add(ws)
                try:
                    if is_live:
                        await conversation(ws, private)
                    else:
                        await guided(ws)
                    return ws
                except InvalidTurn:
                    error = 'invalid'
                except live.Unavailable:
                    error = 'unavailable'
                except live.ProviderError:
                    error = 'provider'
                except TimeoutError:
                    error = 'timeout'
                except ConnectionError:
                    return ws
                except Exception:
                    error = 'internal'  # Do not expose or log utterances or model errors.
            if not ws.closed:
                await ws.send_json({'error': error})
        finally:
            sessions.discard(ws)
            await ws.close()
        return ws

    async def shutdown(app):
        await asyncio.gather(*(ws.close(code=1001) for ws in sessions))

    app = web.Application()
    app.on_shutdown.append(shutdown)
    app.router.add_get('/healthz', health)
    app.router.add_get('/ws', socket)
    app.router.add_get('/live/options', options)
    app.router.add_get('/live', socket)
    static = ROOT / 'web'
    if static.is_dir() and not static.is_symlink():
        async def index(request):
            return web.FileResponse(static / 'index.html')
        app.router.add_get('/', index)
        app.router.add_static('/', static)
    return app


if __name__ == '__main__':
    port = int(os.environ.get('PORT', '8765'))
    origin = os.environ.get('WEB_ORIGIN', f'http://127.0.0.1:{port}')
    public_container = Path('/.dockerenv').exists() and os.environ.get('LIVE_CLOUD') != '1'
    host = '0.0.0.0' if public_container else '127.0.0.1'
    web.run_app(create_app(origin), host=host, port=port, access_log=None)
