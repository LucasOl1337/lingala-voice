"""Exercise both sides of the native relay on loopback, without API access."""

import asyncio
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from lingala import native_live as live


PCM = b'\x04\x01' * 640
KEY = 'fictitious-local-test-key'


def part(pcm, mime='audio/pcm;rate=24000'):
    return {'inlineData': {'mimeType': mime, 'data': base64.b64encode(pcm).decode()}}


class NativeLiveTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.connections = asyncio.Queue()
        self.env = {'LIVE_CLOUD': '1', 'GEMINI_API_KEY': KEY}
        self.enterContext(patch.object(live, 'os', SimpleNamespace(environ=self.env)))

        async def browser(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await live.run(ws, request.match_info['lang'])
            return ws

        async def provider(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            frames = asyncio.Queue()
            self.connections.put_nowait((request, ws, frames))
            async for message in ws:
                frames.put_nowait(message.data)
            frames.put_nowait(None)
            return ws

        async def redirect(request):
            raise web.HTTPFound('/provider')

        app = web.Application()
        app.router.add_get('/live/{lang}', browser)
        app.router.add_get('/provider', provider)
        app.router.add_get('/redirect', redirect)
        self.client = TestClient(TestServer(app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        url = self.client.make_url('/provider').with_scheme('ws')
        self.enterContext(patch.object(live, 'URL', url))

    async def connect(self, lang='pt', ready=True):
        self.ws = await self.client.ws_connect('/live/' + lang)
        request, self.provider, self.frames = await asyncio.wait_for(self.connections.get(), 2)
        self.assertEqual(request.path_qs, '/provider')
        self.assertEqual(request.headers.getall('x-goog-api-key'), [KEY])
        setup = await self.frame()
        self.assertEqual(list(setup), ['setup'])
        if ready:
            await self.provider.send_bytes(b'{"setupComplete":{}}')
            await self.expect({'event': 'ready'})
        return setup['setup']

    async def frame(self):
        data = await asyncio.wait_for(self.frames.get(), 2)
        self.assertNotIn(KEY, data)
        return json.loads(data)

    async def expect(self, event):
        self.assertEqual(await self.ws.receive_json(timeout=2), event)

    async def assert_closed(self, error=None):
        if error:
            await self.expect({'error': error})
        message = await self.ws.receive(timeout=2)
        self.assertEqual((message.type, message.data), (WSMsgType.CLOSE, 1000))

    async def content(self, **fields):
        await self.provider.send_json({'serverContent': fields})

    async def chunk(self, pcm=PCM, first=True):
        await self.ws.send_bytes(pcm)
        if first:
            self.assertEqual(await self.frame(), {'realtimeInput': {'activityStart': {}}})
        frame = await self.frame()
        self.assertEqual(frame, {'realtimeInput': {'audio': {
            'data': base64.b64encode(pcm).decode(), 'mimeType': 'audio/pcm;rate=16000'}}})

    async def end(self):
        await self.ws.send_json({'action': 'end'})
        self.assertEqual(await self.frame(), {'realtimeInput': {'activityEnd': {}}})

    async def test_native_setup_and_stream_before_end_or_turn_complete(self):
        setup = await self.connect(ready=False)
        self.assertEqual(setup['model'], 'models/gemini-3.1-flash-live-preview')
        self.assertIn('Brazilian Portuguese', setup['systemInstruction']['parts'][0]['text'])
        self.assertEqual(setup['generationConfig']['responseModalities'], ['AUDIO'])
        vad = setup['realtimeInputConfig']
        self.assertEqual(vad['automaticActivityDetection'], {'disabled': True})
        self.assertEqual(vad['activityHandling'], 'START_OF_ACTIVITY_INTERRUPTS')
        self.assertEqual(setup['inputAudioTranscription'], {})
        self.assertEqual(setup['outputAudioTranscription'], {})
        with self.assertRaises(TimeoutError):
            await self.ws.receive(timeout=.03)
        await self.provider.send_json({'setupComplete': {}})
        await self.expect({'event': 'ready'})
        await self.chunk()
        await self.content(inputTranscription={'text': ' O'})
        await self.chunk(b'\x34\x12', first=False)
        await self.end()
        await self.provider.send_json({'usageMetadata': {}})
        await self.content(modelTurn={'parts': [part(PCM), {'text': 'not a caption'}, part(b'ab')]},
                           inputTranscription={'text': 'i!'}, outputTranscription={'text': 'Olá'})
        self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'ab')
        # Real Live sessions can announce resumption just before generationComplete.
        await self.provider.send_json({'sessionResumptionUpdate': {'resumable': True}})
        await self.provider.send_bytes(json.dumps({'serverContent': {
            'outputTranscription': {'text': ', tudo bem? '}, 'generationComplete': True,
        }}).encode())
        await self.content(turnComplete=True)
        await self.expect({'event': 'turn', 'heard': 'Oi!', 'prompt': 'Olá, tudo bem?'})

    async def test_english_override_and_barge_in_before_previous_turn_complete(self):
        self.env['GEMINI_LIVE_MODEL'] = 'models/custom-live'
        setup = await self.connect('en')
        self.assertEqual(setup['model'], 'models/custom-live')
        self.assertIn('English', setup['systemInstruction']['parts'][0]['text'])
        await self.chunk()
        await self.end()
        await self.content(inputTranscription={'text': 'One'}, outputTranscription={'text': 'Old'},
                           modelTurn={'parts': [part(PCM)]})
        self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
        await self.chunk()
        await self.end()
        await self.content(interrupted=True, modelTurn={'parts': [part(b'xx')]})
        await self.expect({'event': 'interrupted'})
        await self.content(inputTranscription={'text': 'Two'})
        await self.content(turnComplete=True)
        await self.content(outputTranscription={'text': 'New'}, modelTurn={'parts': [part(b'yy')]},
                           turnComplete=True)
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'yy')
        await self.expect({'event': 'turn', 'heard': 'Two', 'prompt': 'New'})

    async def test_twenty_seconds_and_twelve_utterances_close_after_last_audio(self):
        await self.connect()
        for i in range(12):
            await self.chunk()
            if i == 0:
                await self.chunk(bytes(640000 - len(PCM)), first=False)
            await self.end()
            if i == 1:
                await self.content(interrupted=True, turnComplete=True)
                await self.expect({'event': 'interrupted'})
            else:
                await self.content(modelTurn={'parts': [part(PCM)]}, turnComplete=True)
                self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
                await self.expect({'event': 'turn', 'heard': '', 'prompt': ''})
        await self.assert_closed()
        self.assertIsNone(await asyncio.wait_for(self.frames.get(), 2))

    async def test_invalid_input_is_not_forwarded(self):
        for data in (b'', b'x', b'RIFF....WAVE', 'bad', '{"action":"end"}',
                     '{"action":"end","extra":true}', '{"action":"start"}'):
            with self.subTest(data=data):
                await self.connect()
                send = self.ws.send_bytes if isinstance(data, bytes) else self.ws.send_str
                await send(data)
                await self.assert_closed('invalid')
                self.assertIsNone(await asyncio.wait_for(self.frames.get(), 2))
        await self.connect()
        await self.chunk()
        await self.ws.send_bytes(bytes(640002 - len(PCM)))
        await self.assert_closed('invalid')
        self.assertIsNone(await asyncio.wait_for(self.frames.get(), 2))

    async def test_no_audio_before_ready_or_unsolicited_greeting(self):
        await self.connect(ready=False)
        await self.ws.send_bytes(PCM)
        await self.assert_closed('invalid')
        self.assertIsNone(await asyncio.wait_for(self.frames.get(), 2))
        await self.connect(ready=False)
        await self.provider.send_json({'setupComplete': False})
        await self.assert_closed('provider')
        await self.connect()
        await self.content(modelTurn={'parts': [part(PCM)]})
        await self.assert_closed('provider')

    async def test_disabled_cloud_missing_key_and_language_guard(self):
        for lang, flag, key, error in (('ln', '1', KEY, 'invalid'), ('pt', 'true', KEY, 'provider'),
                                       ('en', '1', ' ', 'provider')):
            self.env.update(LIVE_CLOUD=flag, GEMINI_API_KEY=key)
            self.ws = await self.client.ws_connect('/live/' + lang)
            await self.assert_closed(error)
            self.assertTrue(self.connections.empty())

    async def test_redirect_is_not_followed(self):
        with patch.object(live, 'URL', live.URL.with_path('/redirect')):
            self.ws = await self.client.ws_connect('/live/pt')
            await self.assert_closed('provider')
        self.assertTrue(self.connections.empty())

    async def test_provider_errors_are_private(self):
        with self.assertNoLogs(level='WARNING'):
            await self.connect(ready=False)
            await self.provider.send_json({'error': {'message': KEY}})
            await self.assert_closed('provider')
            await self.connect()
            await self.provider.close(code=1008, message=KEY.encode())
            await self.assert_closed('provider')
            for blob in (part(b'x'), part(PCM, 'audio/pcm;rate=16000'),
                         {'inlineData': {'mimeType': 'audio/pcm', 'data': '???'}}):
                await self.connect()
                await self.chunk()
                await self.end()
                await self.content(modelTurn={'parts': [blob]})
                await self.assert_closed('provider')

    async def test_setup_idle_generation_and_absolute_timeout(self):
        for setting in ('SETUP_SECONDS', 'IDLE_SECONDS', 'GENERATION_SECONDS', 'SESSION_SECONDS'):
            with self.subTest(setting=setting), patch.object(live, setting, .1):
                await self.connect(ready=setting != 'SETUP_SECONDS')
                if setting in ('GENERATION_SECONDS', 'SESSION_SECONDS'):
                    await self.chunk()
                    await self.end()
                    await self.content(modelTurn={'parts': [part(PCM)]})
                    self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
                await self.assert_closed('timeout')
                self.assertIsNone(await asyncio.wait_for(self.frames.get(), 2))

    async def test_disconnect_cancels_setup_and_generation(self):
        for ready in (False, True):
            await self.connect(ready=ready)
            if ready:
                await self.chunk()
                await self.end()
            await asyncio.wait_for(self.ws.close(), 1)
            self.assertIsNone(await asyncio.wait_for(self.frames.get(), 1))
