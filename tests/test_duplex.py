"""Gemini automatic VAD protocol exercised entirely over loopback sockets."""

import asyncio
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from lingala import duplex

KEY = 'local-fictional-key'
FRAME = b'\x01\x00' * 320
SILENCE = bytes(640)


def part(pcm, mime='audio/pcm;rate=24000'):
    return {'inlineData': {'mimeType': mime, 'data': base64.b64encode(pcm).decode()}}


class DuplexTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = {'LIVE_CLOUD': '1', 'GEMINI_API_KEY': KEY}
        self.enterContext(patch.object(duplex, 'os', SimpleNamespace(environ=self.env)))
        self.connections = asyncio.Queue()

        async def browser(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await duplex.run(ws, request.match_info['lang'])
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

        app = web.Application()
        app.router.add_get('/live/{lang}', browser)
        app.router.add_get('/provider', provider)
        self.client = TestClient(TestServer(app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.enterContext(patch.object(duplex, 'URL', self.client.make_url('/provider').with_scheme('ws')))

    async def connect(self, lang='pt', ready=True):
        self.ws = await self.client.ws_connect('/live/' + lang)
        request, self.provider, self.frames = await asyncio.wait_for(self.connections.get(), 2)
        self.assertEqual(request.path_qs, '/provider')
        self.assertEqual(request.headers.getall('x-goog-api-key'), [KEY])
        data = await asyncio.wait_for(self.frames.get(), 2)
        self.assertNotIn(KEY, data)
        if ready:
            await self.provider.send_bytes(b'{"setupComplete":{}}')
            await self.expect(event='ready')
        return json.loads(data)['setup']

    async def expect(self, **event):
        self.assertEqual(await self.ws.receive_json(timeout=2), event)

    async def content(self, **fields):
        await self.provider.send_json({'serverContent': fields})

    async def upload(self, pcm=FRAME):
        await self.ws.send_bytes(pcm)
        frame = json.loads(await asyncio.wait_for(self.frames.get(), 2))
        self.assertEqual(frame, {'realtimeInput': {'audio': {
            'data': base64.b64encode(pcm).decode(), 'mimeType': 'audio/pcm;rate=16000'}}})

    async def test_ready_continuous_stream_and_partial_captions(self):
        setup = await self.connect(ready=False)
        self.assertEqual(setup['model'], 'models/gemini-3.1-flash-live-preview')
        self.assertIn('Brazilian Portuguese', setup['systemInstruction']['parts'][0]['text'])
        generation = setup['generationConfig']
        self.assertEqual(generation['responseModalities'], ['AUDIO'])
        self.assertEqual(generation['thinkingConfig'], {'thinkingLevel': 'MINIMAL'})
        config = setup['realtimeInputConfig']
        self.assertEqual(config['activityHandling'], 'START_OF_ACTIVITY_INTERRUPTS')
        self.assertEqual(config['automaticActivityDetection'], {
            'disabled': False, 'startOfSpeechSensitivity': 'START_SENSITIVITY_HIGH',
            'endOfSpeechSensitivity': 'END_SENSITIVITY_LOW',
            'prefixPaddingMs': 160, 'silenceDurationMs': 260})
        self.assertEqual(setup['inputAudioTranscription'], {})
        self.assertEqual(setup['outputAudioTranscription'], {})
        with self.assertRaises(TimeoutError):
            await self.ws.receive(timeout=.03)
        await self.provider.send_json({'setupComplete': {}})
        await self.expect(event='ready')
        await self.upload(SILENCE)
        await self.upload()
        await self.provider.send_json({'voiceActivity': {'type': 'ACTIVITY_START'}})
        await self.expect(event='speech')
        await self.content(inputTranscription={'text': ' O'})
        await self.expect(event='partial', heard='O')
        await self.upload(SILENCE)
        await self.provider.send_json({'voiceActivity': {'type': 'ACTIVITY_END'}})
        await self.content(inputTranscription={'text': 'i!'}, outputTranscription={'text': 'Olá'},
                           modelTurn={'parts': [part(b''), part(bytes(4)), part(b'ab'), part(b'cd')]})
        await self.expect(event='partial', heard='Oi!')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'ab')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'cd')
        await self.upload(SILENCE)
        await self.provider.send_json({'usageMetadata': {}})
        await self.provider.send_json({'sessionResumptionUpdate': {'newHandle': KEY}})
        await self.content(outputTranscription={'text': '! '}, generationComplete=True)
        await self.content(turnComplete=True)
        await self.expect(event='turn', heard='Oi!', prompt='Olá!')
        await self.upload()

    async def test_barge_in_suppresses_stale_audio_and_keeps_next_input(self):
        self.env['GEMINI_LIVE_MODEL'] = 'models/custom-live'
        setup = await self.connect('en')
        self.assertIn('English', setup['systemInstruction']['parts'][0]['text'])
        self.assertEqual(setup['model'], 'models/custom-live')
        self.assertNotIn('thinkingConfig', setup['generationConfig'])
        await self.upload()
        await self.content(inputTranscription={'text': 'Hello'}, outputTranscription={'text': 'Old'},
                           modelTurn={'parts': [part(b'ab')]})
        await self.expect(event='partial', heard='Hello')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'ab')
        await self.upload()
        await self.content(interrupted=True, modelTurn={'parts': [part(b'xx')]})
        await self.expect(event='interrupted')
        await self.content(inputTranscription={'text': 'Wait!'}, modelTurn={'parts': [part(b'yy')]})
        await self.expect(event='partial', heard='Wait!')
        await self.content(outputTranscription={'text': ' stale'}, turnComplete=True)
        await self.content(outputTranscription={'text': 'New'}, modelTurn={'parts': [part(b'cd')]},
                           turnComplete=True)
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'cd')
        await self.expect(event='turn', heard='Wait!', prompt='New')
