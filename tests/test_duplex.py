"""Gemini automatic VAD protocol exercised entirely over loopback sockets."""

import asyncio
import base64
import json
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from lingala import duplex

KEY = 'local-fictional-key'
FRAME = b'\x01\x00' * 320
SILENCE = bytes(640)


def tone(level):
    return struct.pack('<hh', level, -level) * 160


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
            ws = web.WebSocketResponse(autoclose=False)
            await ws.prepare(request)
            frames = asyncio.Queue()
            self.connections.put_nowait((request, ws, frames))
            async for message in ws:
                frames.put_nowait(message.data)
            frames.put_nowait(None)
            if self.delay_close:
                await asyncio.sleep(.12)
            return ws

        async def redirect(request):
            raise web.HTTPFound('/provider')

        app = web.Application()
        app.router.add_get('/live/{lang}', browser)
        app.router.add_get('/provider', provider)
        app.router.add_get('/redirect', redirect)
        self.delay_close = False
        self.client = TestClient(TestServer(app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        url = self.client.make_url('/provider').with_scheme('ws')
        self.enterContext(patch.object(duplex, 'URL', url))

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

    async def closed(self, error=None):
        if error:
            await self.expect(error=error)
        close = await self.ws.receive(timeout=2)
        self.assertEqual((close.type, close.data), (WSMsgType.CLOSE, 1000))

    async def upstream_closed(self):
        self.assertIsNone(await asyncio.wait_for(self.frames.get(), 2))

    async def content(self, **fields):
        await self.provider.send_json({'serverContent': fields})

    async def upload(self, pcm=FRAME):
        await self.ws.send_bytes(pcm)
        frame = json.loads(await asyncio.wait_for(self.frames.get(), 2))
        self.assertEqual(frame, {'realtimeInput': {'audio': {
            'data': base64.b64encode(pcm).decode(), 'mimeType': 'audio/pcm;rate=16000'}}})

    async def keep_streaming_until_close(self, error=None):
        # Browser does not stop the continuous source while a close is pending.
        closing = asyncio.create_task(self.closed(error))
        try:
            async with asyncio.timeout(1):
                while not closing.done():
                    await self.ws.send_bytes(SILENCE)
                    await asyncio.wait([closing], timeout=.02)
                await closing
        finally:
            closing.cancel()
            await asyncio.gather(closing, return_exceptions=True)

    async def test_lingala_session_uses_kinshasa_language_and_utf8_captions(self):
        setup = await self.connect(lang='ln')
        instruction = setup['systemInstruction']['parts'][0]['text']
        self.assertIn('Lingala', instruction)
        self.assertIn('Kinshasa', instruction)
        self.assertNotIn('Speak only in English', instruction)
        # Lingala guide: number words, ASR confusions and a caption vocabulary.
        for words in ('4 minei', '"wakisa" = bakisa', 'never answer in French'):
            self.assertIn(words, instruction.replace('\n', ' '))
        self.assertEqual(setup['generationConfig']['speechConfig'], {'languageCode': 'ln'})
        vocabulary = setup['inputAudioTranscription']['customVocabulary']
        self.assertIn('mibale', vocabulary)
        self.assertLessEqual(len(vocabulary), 100)
        await self.upload()
        await self.content(inputTranscription={'text': 'Mbote!'},
                           outputTranscription={'text': 'Mbote, ozali malamu?'}, turnComplete=True)
        await self.expect(event='partial', heard='Mbote!')
        await self.expect(event='turn', heard='Mbote!', prompt='Mbote, ozali malamu?')

    async def test_ready_continuous_stream_and_partial_captions(self):
        setup = await self.connect(ready=False)
        self.assertEqual(setup['model'], 'models/gemini-4-live')
        self.assertIn('Brazilian Portuguese', setup['systemInstruction']['parts'][0]['text'])
        generation = setup['generationConfig']
        self.assertEqual(generation['responseModalities'], ['AUDIO'])
        self.assertEqual(generation['thinkingConfig'], {'thinkingLevel': 'MINIMAL'})
        self.assertEqual(generation['speechConfig'], {'languageCode': 'pt-BR'})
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
        self.assertNotIn('speechConfig', setup['generationConfig'])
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

    async def test_barge_in_then_continuation_before_reply_keeps_only_new_caption(self):
        await self.connect()
        await self.upload()
        await self.content(inputTranscription={'text': 'Quanto é?'}, modelTurn={'parts': [part(FRAME)]})
        await self.expect(event='partial', heard='Quanto é?')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), FRAME)
        await self.upload()
        await self.content(interrupted=True, turnComplete=True)
        await self.expect(event='interrupted')
        await self.content(inputTranscription={'text': 'Três, não, quatro.'},
                           outputTranscription={'text': 'Descartar'}, modelTurn={'parts': [part(bytes(4))]})
        await self.expect(event='partial', heard='Três, não, quatro.')
        await self.upload()
        await self.content(interrupted=True)
        await self.expect(event='interrupted')
        await self.content(turnComplete=True)
        await self.content(inputTranscription={'text': 'Qual foi o palpite?'})
        caption = 'Três, não, quatro. Qual foi o palpite?'
        await self.expect(event='partial', heard=caption)
        await self.content(outputTranscription={'text': 'Quatro.'}, modelTurn={'parts': [part(FRAME)]},
                           turnComplete=True)
        self.assertEqual(await self.ws.receive_bytes(timeout=2), FRAME)
        await self.expect(event='turn', heard=caption, prompt='Quatro.')

    async def test_hybrid_preserves_every_frame_and_reopens_after_confirmed_pause(self):
        self.enterContext(patch.object(duplex, 'BURST_SECONDS', 2))
        await self.connect()
        for pcm in [tone(160), tone(600)] * 25 + [tone(12)] * 10 + [SILENCE] * 13:
            await self.upload(pcm)
        hint = json.loads(await asyncio.wait_for(self.frames.get(), 2))
        self.assertEqual(hint, {'realtimeInput': {'audioStreamEnd': True}})
        await self.upload(SILENCE)
        await self.upload(tone(210))
        await self.ws.close()
        await self.upstream_closed()

    async def test_hybrid_defers_click_hum_and_noise_to_gemini(self):
        for segment in ([tone(5000)], [tone(500)] * 55, [tone(120), tone(700)] * 18,
                        [tone(120), tone(700)] * 25 + [SILENCE] * 10 + [tone(120), tone(700)] * 10):
            pause = duplex._Pause()
            self.assertFalse(any(pause.detected(pcm) for pcm in segment + [SILENCE] * 20))
        pause = duplex._Pause()
        noisy = [tone(120), tone(700)] * 20 + [tone(60)] * 35
        self.assertFalse(any(pause.detected(pcm) for pcm in noisy))

    async def test_twelve_responses_include_interruption_while_waiting(self):
        self.delay_close = True
        await self.connect()
        for index in range(12):
            await self.upload()
            if index == 1:
                await self.content(interrupted=True, turnComplete=True)
                await self.expect(event='interrupted')
            else:
                await self.content(modelTurn={'parts': [part(FRAME)]}, turnComplete=True)
                self.assertEqual(await self.ws.receive_bytes(timeout=2), FRAME)
                await self.expect(event='turn', heard='', prompt='')
        await self.keep_streaming_until_close()
        await self.upstream_closed()

    async def test_only_exact_binary_frames_after_ready(self):
        await self.connect(ready=False)
        await self.ws.send_bytes(FRAME)
        await self.closed('invalid')
        await self.upstream_closed()
        for data in (b'', FRAME[1:], FRAME + FRAME, b'RIFF' + FRAME[4:], '{"action":"end"}'):
            await self.connect()
            send = self.ws.send_bytes if isinstance(data, bytes) else self.ws.send_str
            await send(data)
            await self.closed('invalid')
            await self.upstream_closed()

    async def test_reject_excess_audio_in_burst(self):
        with patch.object(duplex, 'BURST_SECONDS', .05):
            await self.connect()
            await self.ws.send_bytes(FRAME)
            await self.ws.send_bytes(FRAME)
            await self.ws.send_bytes(FRAME)
            await self.closed('invalid')
            for _ in range(2):
                self.assertIsNotNone(await asyncio.wait_for(self.frames.get(), 2))
            await self.upstream_closed()

    async def test_disabled_cloud_missing_key_and_bad_language_do_not_connect(self):
        for lang, cloud, key, error in (('en', 'true', KEY, 'provider'), ('pt', '1', ' ', 'provider'),
                                        ('fr', '1', KEY, 'invalid')):
            self.env.update(LIVE_CLOUD=cloud, GEMINI_API_KEY=key)
            self.ws = await self.client.ws_connect('/live/' + lang)
            await self.closed(error)
            self.assertTrue(self.connections.empty())

    async def test_redirect_never_reaches_another_endpoint(self):
        with patch.object(duplex, 'URL', duplex.URL.with_path('/redirect')):
            self.ws = await self.client.ws_connect('/live/pt')
            await self.closed('provider')
            self.assertTrue(self.connections.empty())

    async def test_no_unsolicited_audio_or_leaks_on_provider_failure(self):
        with self.assertNoLogs(level='WARNING'):
            await self.connect(ready=False)
            await self.provider.send_json({'setupComplete': False})
            await self.closed('provider')
            await self.connect()
            await self.upload(SILENCE)
            await self.content(modelTurn={'parts': [part(FRAME)]})
            await self.closed('provider')
            await self.connect()
            await self.provider.close(code=1008, message=KEY.encode())
            await self.closed('provider')
            for message in ({'error': {'message': KEY}}, {'goAway': {'timeLeft': '1s'}},
                            {'unknown': KEY}):
                await self.connect()
                await self.provider.send_json(message)
                await self.closed('provider')
                await self.upstream_closed()
            for blob in (part(b'x'), part(FRAME, 'audio/pcm;rate=16000'),
                         {'inlineData': {'mimeType': 'audio/pcm', 'data': '!!!'}}):
                await self.connect()
                await self.upload()
                await self.content(modelTurn={'parts': [blob]})
                await self.closed('provider')

    async def test_idle_expires_despite_live_mic_and_provider_metadata(self):
        with patch.object(duplex, 'IDLE_SECONDS', .2):
            await self.connect()
            await self.upload()
            await self.provider.send_json({'usageMetadata': {}})
            await self.provider.send_json({})  # gemini-4-live keep-alive
            await self.keep_streaming_until_close('timeout')
            self.assertIsNotNone(await asyncio.wait_for(self.frames.get(), 2))
            while await asyncio.wait_for(self.frames.get(), 2) is not None:
                pass

    async def test_setup_and_session_timeouts(self):
        for setting in ('SETUP_SECONDS', 'SESSION_SECONDS'):
            with self.subTest(setting=setting), patch.object(duplex, setting, .12):
                await self.connect(ready=setting == 'SESSION_SECONDS')
                if setting == 'SESSION_SECONDS':
                    await self.upload()
                    await self.content(inputTranscription={'text': 'Oi'})
                    await self.expect(event='partial', heard='Oi')
                await self.closed('timeout')
                await self.upstream_closed()

    async def test_disconnect_cancels_setup_and_streaming(self):
        for ready in (False, True):
            await self.connect(ready=ready)
            if ready:
                await self.upload()
                await self.content(modelTurn={'parts': [part(FRAME)]})
                self.assertEqual(await self.ws.receive_bytes(timeout=2), FRAME)
            await asyncio.wait_for(self.ws.close(), 1)
            await self.upstream_closed()
