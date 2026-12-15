"""Live protocol over real loopback sockets. All speech and cloud calls are stubs."""

import asyncio
import base64
import io
import socket
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch
import wave

from aiohttp import WSServerHandshakeError, WSMsgType
from aiohttp.test_utils import get_port_socket, TestClient, TestServer

from lingala import dialogue, live, web

PCM = b'\x12\x34' * 3200
END = {'action': 'end'}
LOCAL = dict(lang='pt', voice='local', brain='rules', cloud=False)
ELEVEN = dict(LOCAL, voice='elevenlabs', cloud=True)
CHAT = dict(LOCAL, lang='en', brain='gemini', cloud=True)
NATIVE = dict(CHAT, voice='gemini-live', brain='gemini-live')
LANGUAGES = ['ln', 'pt', 'en']


class CloudError(Exception):
    pass


async def send_turn(ws, pcm=PCM):
    for i in range(0, len(pcm), 1280):
        await ws.send_bytes(pcm[i:i + 1280])
    await ws.send_json(END)


class LiveTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.env = {'LIVE_CLOUD': '1'}
        self.enterContext(patch.object(live, 'os', SimpleNamespace(environ=self.env)))
        self.ln = Mock()
        self.ln.synthesize.return_value = PCM
        self.local = Mock()
        self.local.synthesize.return_value = PCM
        self.local.transcribe.return_value = 'ee'
        self.speech = Mock()
        self.speech.available.return_value = True
        self.speech.LocalSpeech.return_value = self.local
        self.cloud = SimpleNamespace(CloudError=CloudError, enabled=Mock(return_value=(True, True, True)),
                                     transcribe=AsyncMock(return_value='ee'), synthesize=AsyncMock(return_value=PCM),
                                     chat=AsyncMock(return_value='Hello!'))
        self.native = SimpleNamespace(run=AsyncMock())
        self.make = Mock(side_effect=lambda lang: dialogue.Interview())
        self.modules = dict(live_dialogue=SimpleNamespace(make_interview=self.make),
                            live_speech=self.speech, live_cloud=self.cloud, native_live=self.native)

    async def start(self, origin=None):
        sock = get_port_socket('127.0.0.1', 0, socket.AF_INET)
        self.addCleanup(sock.close)
        self.origin = origin or 'http://127.0.0.1:' + str(sock.getsockname()[1])
        with patch.object(web, '_load_speech', return_value=self.ln), \
                patch.object(live, '_optional', side_effect=self.modules.get):
            app = await web.create_app(self.origin)
        self.client = TestClient(TestServer(app, socket_factory=lambda *_: sock))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()

    async def options(self):
        response = await self.client.get('/live/options')
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        return await response.json()

    async def connect(self, config=None):
        ws = await self.client.ws_connect('/live', origin=self.origin)
        if config is not None:
            await ws.send_json(config)
        return ws

    async def assert_reply(self, ws, stage='consent', status='active', heard=''):
        reply = await ws.receive_json(timeout=2)
        self.assertEqual((reply['stage'], reply['status'], reply['heard']), (stage, status, heard))
        self.assertTrue(reply['prompt'])
        with wave.open(io.BytesIO(base64.b64decode(reply['audio'], validate=True))) as clip:
            self.assertEqual(clip.getparams()[:3], (1, 2, 16000))
            self.assertEqual(clip.readframes(clip.getnframes()), PCM)
        self.assertNotIn('answers', reply)
        return reply['prompt']

    async def assert_error(self, ws, code):
        self.assertEqual(await ws.receive_json(timeout=2), {'error': code})
        self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)

    def assert_no_cloud(self):
        self.cloud.transcribe.assert_not_called()
        self.cloud.synthesize.assert_not_called()
        self.cloud.chat.assert_not_called()
        self.native.run.assert_not_called()

    async def test_no_extras_keeps_lingala_and_guided_preview(self):
        self.modules.clear()
        await self.start()
        self.assertEqual(await self.options(), dict(languages=['ln'], voices=['local'], brains=['rules']))
        await self.assert_error(await self.connect(LOCAL), 'unavailable')
        guided = await self.client.ws_connect('/ws', origin=self.origin)
        self.assertEqual(await self.assert_reply(guided, status='in_progress'), web.WEB_OPENING)
        ws = await self.connect(dict(LOCAL, lang='ln'))
        self.assertEqual(await self.assert_reply(ws), web.WEB_OPENING)
        self.ln.synthesize.assert_called_once_with(web.WEB_OPENING)
        self.ln.transcribe.side_effect = ('ee', 'na boyi')
        await send_turn(ws)
        await self.assert_reply(ws, stage='age', heard='ee')
        self.ln.transcribe.assert_called_once_with(bytes(6400) + PCM + bytes(15360))
        await send_turn(ws)
        await self.assert_reply(ws, 'done', 'withdrawn', 'na boyi')
        self.assertEqual((await ws.receive(timeout=2)).data, 1000)
        self.assert_no_cloud()

    async def test_public_is_local_only_even_with_enabled_providers(self):
        await self.start('https://preview.example')
        self.assertEqual(await self.options(), dict(languages=LANGUAGES, voices=['local'], brains=['rules']))
        for config in (CHAT, ELEVEN, NATIVE):
            await self.assert_error(await self.connect(config), 'unavailable')
        self.cloud.enabled.assert_not_called()
        self.assert_no_cloud()
        await self.assert_reply(await self.connect(LOCAL))

    async def test_private_requires_exact_origin_host_and_no_proxy(self):
        await self.start()
        for origin in (None, self.origin + '/', 'https://preview.example'):
            with self.assertRaises(WSServerHandshakeError) as ctx:
                await self.client.ws_connect('/live', origin=origin)
            self.assertEqual(ctx.exception.status, 403)
        for headers in ({'Host': 'localhost'}, {'Origin': 'https://preview.example'},
                        {'X-Forwarded-For': '127.0.0.1'}, {'Forwarded': 'proto=https'}, {'Via': 'proxy'}):
            self.assertEqual((await self.client.get('/live/options', headers=headers)).status, 403)
            with self.assertRaises(WSServerHandshakeError) as ctx:
                await self.client.ws_connect('/live', headers={'Origin': self.origin, **headers})
            self.assertEqual(ctx.exception.status, 403)
        self.assert_no_cloud()

    async def test_polling_and_negotiation_check_same_switches(self):
        await self.start()
        self.assertEqual(await self.options(), dict(languages=LANGUAGES,
                         voices=['local', 'elevenlabs', 'gemini-live'],
                         brains=['rules', 'gemini', 'grok', 'gemini-live']))
        self.cloud.enabled.return_value = False, False, True
        self.assertEqual(await self.options(), dict(languages=LANGUAGES, voices=['local'], brains=['rules', 'grok']))
        for config in (CHAT, ELEVEN, NATIVE):
            await self.assert_error(await self.connect(config), 'unavailable')
        self.env.clear()
        self.assertEqual((await self.options())['brains'], ['rules'])
        await self.assert_error(await self.connect(dict(CHAT, brain='grok')), 'unavailable')
        self.assert_no_cloud()

    async def test_no_pt_en_local_voice_never_falls_back_to_cloud(self):
        self.speech.available.return_value = False
        await self.start()
        self.assertEqual((await self.options())['localLanguages'], ['ln'])
        for config in (LOCAL, CHAT):
            await self.assert_error(await self.connect(config), 'unavailable')
        self.cloud.enabled.return_value = False, True, True
        self.assertEqual(await self.options(), dict(languages=LANGUAGES, localLanguages=['ln'],
                         voices=['local', 'gemini-live'], brains=['rules', 'gemini-live']))
        self.assert_no_cloud()

    async def test_strict_handshake_and_explicit_opt_in_before_any_audio(self):
        await self.start()
        for config in ({}, END, dict(LOCAL, lang='fr'), dict(LOCAL, voice=[]), dict(LOCAL, brain='other'),
                       dict(LOCAL, extra=True), dict(LOCAL, cloud=True), dict(LOCAL, cloud=0),
                       dict(ELEVEN, lang='ln'), dict(CHAT, lang='ln'), dict(CHAT, cloud=False),
                       dict(ELEVEN, cloud=1), dict(ELEVEN, cloud='true'), dict(NATIVE, cloud=False),
                       dict(NATIVE, voice='elevenlabs'), dict(NATIVE, brain='gemini')):
            with self.subTest(config=config):
                await self.assert_error(await self.connect(config), 'invalid')
        for data in (PCM, 'not JSON', ' ' * 300,
                     '{"cloud":false,"cloud":true,"brain":"rules","lang":"pt","voice":"elevenlabs"}'):
            ws = await self.connect()
            await (ws.send_str(data) if isinstance(data, str) else ws.send_bytes(data))
            await self.assert_error(ws, 'invalid')
        self.assert_no_cloud()
        self.speech.LocalSpeech.assert_not_called()
        self.ln.synthesize.assert_not_called()

    async def test_pcm_blocks_are_atomic_and_bounded(self):
        await self.start()
        for invalid in ((END,), (PCM, {'action': 'example'}), (PCM, dict(END, extra=True)),
                        (b'',), (b'x',), (b'RI', b'FF....'), (bytes(640000), bytes(2))):
            ws = await self.connect(LOCAL)
            await self.assert_reply(ws)
            for data in invalid:
                await (ws.send_json(data) if isinstance(data, dict) else ws.send_bytes(data))
            await self.assert_error(ws, 'invalid')
        ws = await self.connect(LOCAL)
        await self.assert_reply(ws)
        await ws.send_bytes(PCM)
        await ws.close()
        self.local.transcribe.assert_not_called()
        ws = await self.connect(dict(LOCAL, lang='en'))
        await self.assert_reply(ws)
        await send_turn(ws, PCM * 100)
        await self.assert_reply(ws, stage='age', heard='ee')
        self.local.transcribe.assert_called_once_with('en', PCM * 100)
        self.speech.LocalSpeech.assert_called_once_with()
        self.assert_no_cloud()

    async def test_rules_can_use_elevenlabs_but_never_chat(self):
        await self.start()
        ws = await self.connect(ELEVEN)
        await self.assert_reply(ws)
        self.cloud.transcribe.return_value = 'na boyi'
        await send_turn(ws)
        await self.assert_reply(ws, 'done', 'declined', 'na boyi')
        self.assertEqual((await ws.receive(timeout=2)).data, 1000)
        self.make.assert_called_once_with('pt')
        self.cloud.transcribe.assert_awaited_once_with('pt', PCM)
        self.assertEqual(self.cloud.synthesize.await_count, 2)
        self.cloud.chat.assert_not_called()
        self.speech.LocalSpeech.assert_not_called()

    async def test_chat_local_voice_no_dynamic_audio_cache_or_cross_session_history(self):
        await self.start()
        self.local.transcribe.side_effect = ('', 'do not stop', 'hello', 'Stop, please!', 'new topic')
        ws = await self.connect(CHAT)
        await self.assert_reply(ws, 'chat')
        await send_turn(ws)
        await self.assert_reply(ws, 'chat')
        self.cloud.chat.assert_not_called()
        for heard in ('do not stop', 'hello'):
            await send_turn(ws)
            self.assertEqual(await self.assert_reply(ws, 'chat', heard=heard), 'Hello!')
        self.cloud.chat.assert_awaited_with('gemini', 'en', [
            ('user', 'do not stop'), ('assistant', 'Hello!'), ('user', 'hello')])
        await send_turn(ws)
        await self.assert_reply(ws, 'chat', 'completed', 'Stop, please!')
        self.assertEqual((await ws.receive(timeout=2)).data, 1000)
        self.assertEqual(self.cloud.chat.await_count, 2)
        other = await self.connect(CHAT)
        await self.assert_reply(other, 'chat')
        await send_turn(other)
        await self.assert_reply(other, 'chat', heard='new topic')
        self.cloud.chat.assert_awaited_with('gemini', 'en', [('user', 'new topic')])
        self.speech.LocalSpeech.assert_called_once_with()
        self.assertEqual(self.local.synthesize.call_count, 7)
        self.cloud.transcribe.assert_not_called()
        self.cloud.synthesize.assert_not_called()
        self.make.assert_not_called()

    async def test_chat_elevenlabs_and_grok_stop_locally_in_portuguese(self):
        await self.start()
        ws = await self.connect(dict(ELEVEN, brain='grok'))
        await self.assert_reply(ws, 'chat')
        self.cloud.transcribe.side_effect = ('olá', 'Eu quero parar agora.')
        await send_turn(ws)
        await self.assert_reply(ws, 'chat', heard='olá')
        await send_turn(ws)
        await self.assert_reply(ws, 'chat', 'completed', 'Eu quero parar agora.')
        self.cloud.chat.assert_awaited_once_with('grok', 'pt', [('user', 'olá')])
        self.speech.LocalSpeech.assert_not_called()

    async def test_native_stream_only_after_valid_negotiation(self):
        async def native(ws, lang):
            await ws.send_json({'event': 'ready'})
            await ws.send_bytes(PCM)

        self.native.run.side_effect = native
        await self.start()
        ws = await self.connect(NATIVE)
        self.assertEqual(await ws.receive_json(timeout=2), {'event': 'ready'})
        self.assertEqual(await ws.receive_bytes(timeout=2), PCM)
        self.assertEqual((await ws.receive(timeout=2)).data, 1000)
        self.assertEqual(self.native.run.await_args.args[1], 'en')
        self.cloud.chat.assert_not_called()
        self.cloud.synthesize.assert_not_called()
        self.speech.LocalSpeech.assert_not_called()

    async def test_duplex_is_negotiated_separately_and_only_on_loopback(self):
        async def stream(ws, lang):
            await ws.send_json({'event': 'ready'})
            await ws.send_bytes(await ws.receive_bytes(timeout=2))

        gemini = SimpleNamespace(run=AsyncMock(side_effect=stream))
        eleven = SimpleNamespace(run=AsyncMock(side_effect=stream))
        self.modules.update(duplex=gemini, eleven_live=eleven)
        await self.start()
        self.assertCountEqual((await self.options())['streams'], ['gemini-live', 'elevenlabs'])
        for config in (dict(LOCAL, stream=True), dict(CHAT, stream=True), dict(ELEVEN, stream=True),
                       dict(NATIVE, stream=True, cloud=False), dict(NATIVE, stream=1),
                       dict(NATIVE, stream=True, lang='ln'), dict(NATIVE, stream=False)):
            await self.assert_error(await self.connect(config), 'invalid')
        gemini.run.assert_not_called()
        eleven.run.assert_not_called()
        for config, relay in ((NATIVE, gemini), (dict(ELEVEN, brain='gemini'), eleven)):
            ws = await self.connect(dict(config, stream=True))
            self.assertEqual(await ws.receive_json(timeout=2), {'event': 'ready'})
            await ws.send_bytes(PCM[:640])
            self.assertEqual(await ws.receive_bytes(timeout=2), PCM[:640])
            self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)
            self.assertEqual(relay.run.await_args.args[1], config['lang'])
        self.env.clear()
        self.assertNotIn('streams', await self.options())
        await self.assert_error(await self.connect(dict(NATIVE, stream=True)), 'unavailable')
        self.assert_no_cloud()

    async def test_stream_never_silently_downgrades_to_turns(self):
        await self.start()
        for config in (NATIVE, dict(ELEVEN, brain='gemini')):
            await self.assert_error(await self.connect(dict(config, stream=True)), 'unavailable')
        self.assert_no_cloud()

    async def test_history_and_paid_turn_limit_include_speech_calls(self):
        await self.start()
        ws = await self.connect(dict(ELEVEN, brain='gemini'))
        await self.assert_reply(ws, 'chat')
        for i in range(12):
            self.cloud.transcribe.return_value = str(i)
            await send_turn(ws)
            await self.assert_reply(ws, 'chat', heard=str(i))
        history = self.cloud.chat.await_args.args[-1]
        self.assertEqual((len(history), history[0], history[-1]), (9, ('user', '7'), ('user', '11')))
        await send_turn(ws)
        await self.assert_error(ws, 'timeout')
        self.assertEqual(self.cloud.transcribe.await_count, 12)
        self.assertEqual(self.cloud.chat.await_count, 12)
        self.assertEqual(self.cloud.synthesize.await_count, 13)

    async def test_provider_and_internal_failures_are_opaque(self):
        await self.start()
        self.cloud.synthesize.side_effect = CloudError('not public')
        await self.assert_error(await self.connect(ELEVEN), 'provider')
        self.local.synthesize.side_effect = RuntimeError('not public')
        await self.assert_error(await self.connect(LOCAL), 'internal')

    async def test_limits_shared_with_preview_and_released_on_disconnect(self):
        await self.start()
        preview = await self.client.ws_connect('/ws', origin=self.origin)
        await self.assert_reply(preview, status='in_progress')
        waiting = [await self.connect() for _ in range(web.MAX_SESSIONS - 1)]
        await self.assert_error(await self.connect(), 'busy')
        await self.assert_error(await self.client.ws_connect('/ws', origin=self.origin), 'busy')
        await waiting[0].close()
        await self.assert_reply(await self.connect(LOCAL))

    async def test_timeouts_on_config_partial_audio_and_whole_session(self):
        await self.start()
        with patch.object(web, 'IDLE_SECONDS', .08):
            await self.assert_error(await self.connect(), 'timeout')
            ws = await self.connect(LOCAL)
            await self.assert_reply(ws)
            await ws.send_bytes(PCM)
            await self.assert_error(ws, 'timeout')
        with patch.object(live, 'SESSION_SECONDS', .08):
            ws = await self.connect(LOCAL)
            await self.assert_reply(ws)
            await self.assert_error(ws, 'timeout')
        self.local.transcribe.assert_not_called()

    async def test_disconnect_releases_socket_not_native_lock(self):
        await self.start()
        entered, release = threading.Event(), threading.Event()

        def blocked(lang, pcm):
            entered.set()
            release.wait(5)
            return 'not public'

        self.local.transcribe.side_effect = blocked
        ws = await self.connect(CHAT)
        await self.assert_reply(ws, 'chat')
        try:
            await send_turn(ws)
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            await asyncio.wait_for(ws.close(), 1)
            with patch.object(web, 'TURN_SECONDS', .08):
                preview = await self.client.ws_connect('/ws', origin=self.origin)
                await self.assert_error(preview, 'timeout')
            self.ln.synthesize.assert_not_called()
        finally:
            release.set()
        await self.assert_reply(await self.connect(LOCAL))
        self.assert_no_cloud()

    async def test_early_input_cancels_in_flight_provider(self):
        await self.start()
        started, cancelled = asyncio.Event(), asyncio.Event()

        async def blocked(lang, pcm):
            started.set()
            try:
                await asyncio.Future()
            finally:
                cancelled.set()

        self.cloud.transcribe.side_effect = blocked
        ws = await self.connect(dict(ELEVEN, brain='gemini'))
        await self.assert_reply(ws, 'chat')
        await send_turn(ws)
        await asyncio.wait_for(started.wait(), 1)
        await ws.send_bytes(PCM)
        await self.assert_error(ws, 'invalid')
        self.assertTrue(cancelled.is_set())
        self.cloud.chat.assert_not_called()
        self.assertEqual(self.cloud.synthesize.await_count, 1)
