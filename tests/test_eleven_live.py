"""Loopback only. Browser, Scribe WS, Flash WS or v3 HTTP, and Gemini SSE peers."""

import asyncio
import base64
import json
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestClient, TestServer

from lingala import eleven_live as live

PCM = b'\x04\x01' * 320
FLASH_INSTRUCTION = (
    'Casual voice chat in {} only. Give the answer first, in one short '
    'spoken sentence of at most 12 words. No preamble or formatting. Follow corrections. '
    'Do not interview, request or repeat personal data, or assess age or consent.'
)


async def take(queue):
    return await asyncio.wait_for(queue.get(), 2)


class ElevenLiveTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = {'LIVE_CLOUD': '1', 'ELEVENLABS_STT_API_KEY': 'fake-stt',
                    'ELEVENLABS_TTS_API_KEY': 'fake-tts', 'ELEVENLABS_VOICE_ID': 'voice',
                    'GEMINI_API_KEY': 'fake-chat'}
        self.enterContext(patch.object(live.live_cloud, 'os', SimpleNamespace(getenv=self.env.get)))
        self.scribes, self.voices, self.chats = asyncio.Queue(), asyncio.Queue(), asyncio.Queue()
        self.streams = asyncio.Queue()
        self.v3_response = None
        self.redirected = []

        async def browser(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            await live.run(ws, request.match_info['lang'])
            return ws

        async def eleven(request):
            ws = web.WebSocketResponse()
            await ws.prepare(request)
            frames = asyncio.Queue()
            connections = self.scribes if 'speech-to-text' in request.path else self.voices
            connections.put_nowait((request, ws, frames))
            async for message in ws:
                frames.put_nowait(json.loads(message.data))
            frames.put_nowait(None)
            return ws

        async def stream_response(request, queue, content_type):
            body = await request.json()
            stream = web.StreamResponse(headers={'Content-Type': content_type})
            await stream.prepare(request)
            done, disconnected = asyncio.Event(), asyncio.Event()
            queue.put_nowait((request, body, stream, done, disconnected))
            try:
                await done.wait()
            except asyncio.CancelledError:
                disconnected.set()
                raise
            return stream

        async def gemini(request):
            return await stream_response(request, self.chats, 'text/event-stream; charset=utf-8')

        async def v3(request):
            if self.v3_response is not None:
                return self.v3_response
            return await stream_response(request, self.streams, 'audio/pcm')

        async def target(request):
            self.redirected.append(request)
            return web.Response(body=PCM)

        async def redirect(request):
            raise web.HTTPFound('/speech-to-text/realtime')

        app = web.Application()
        app.router.add_get('/live/{lang}', browser)
        app.router.add_get('/speech-to-text/realtime', eleven)
        app.router.add_get('/text-to-speech/voice/multi-stream-input', eleven)
        app.router.add_post('/v1/text-to-speech/voice/stream', v3)
        app.router.add_route('*', '/target', target)
        app.router.add_post('/models/{model}:streamGenerateContent', gemini)
        app.router.add_get('/redirect/{path:.*}', redirect)
        self.client = TestClient(TestServer(app, handler_cancellation=True))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()
        self.enterContext(patch.object(live, 'ELEVEN', str(self.client.make_url('/').with_scheme('ws')).rstrip('/')))
        self.enterContext(patch.object(live, 'ELEVEN_HTTP', str(self.client.make_url('/v1'))))
        self.enterContext(patch.object(live, 'GEMINI', str(self.client.make_url('/models'))))

    async def expect(self, data):
        received = await self.ws.receive_json(timeout=2)
        if data.get('event') == 'turn':
            timing = received.pop('timing')
            self.assertLessEqual(0, timing['firstTextMs'])
            self.assertLessEqual(timing['firstTextMs'], timing['firstFlushMs'])
            self.assertLessEqual(timing['firstFlushMs'], timing['firstPcmMs'])
            self.assertGreaterEqual(timing.get('partialToCommitMs', 0), 0)
        self.assertEqual(received, data)

    async def closed(self, error=None):
        if error:
            await self.expect({'error': error})
        message = await self.ws.receive(timeout=2)
        self.assertEqual((message.type, message.data), (WSMsgType.CLOSE, 1000))

    async def connect(self, lang='pt', ready=True):
        self.ws = await self.client.ws_connect('/live/' + lang)
        stt, self.scribe, self.mic = await take(self.scribes)
        self.assertEqual(stt.headers['xi-api-key'], 'fake-stt')
        self.assertNotIn('fake-', stt.path_qs)
        self.assertEqual(stt.query['language_code'], lang)
        self.assertEqual(stt.query['model_id'], 'scribe_v2_realtime')
        self.assertEqual(stt.query['commit_strategy'], 'vad')
        self.assertEqual(stt.query['audio_format'], 'pcm_16000')
        if lang != 'ln':
            tts, self.voice, self.tts = await take(self.voices)
            self.assertEqual(tts.headers['xi-api-key'], 'fake-tts')
            self.assertNotIn('fake-', tts.path_qs)
            self.assertEqual(tts.query['language_code'], lang)
            self.assertEqual(tts.query['model_id'], 'eleven_flash_v2_5')
            self.assertEqual(tts.query['output_format'], 'pcm_24000')
            await self.context('1')
        if ready:
            await self.ready()
        if lang == 'ln':
            self.assertTrue(self.voices.empty() and self.streams.empty())

    async def ready(self):
        await self.scribe.send_json({'message_type': 'session_started', 'session_id': 'private'})
        await self.expect({'event': 'ready'})

    async def context(self, context):
        start = await take(self.tts)
        self.assertEqual((start['context_id'], start['text']), (context, ' '))
        self.assertNotIn('fake-', str(start))

    async def upload(self, pcm=PCM):
        await self.ws.send_bytes(pcm)
        self.assertEqual(await take(self.mic), {'message_type': 'input_audio_chunk',
                                              'audio_base_64': base64.b64encode(pcm).decode(),
                                              'commit': False, 'sample_rate': 16000})

    async def heard(self, text, partial=False):
        kind = 'partial_transcript' if partial else 'committed_transcript'
        await self.scribe.send_json({'message_type': kind, 'text': text})

    async def chat(self):
        request, body, self.stream, self.done, self.chat_cancelled = await take(self.chats)
        self.assertEqual(request.query, {'alt': 'sse'})
        self.assertEqual(request.headers['x-goog-api-key'], 'fake-chat')
        self.assertNotIn('fake-', str(body))
        self.assertIn('at most 12 words', str(body['systemInstruction']))
        self.assertEqual(body['generationConfig']['thinkingConfig'], {'thinkingLevel': 'MINIMAL'})
        return body

    async def v3(self, text):
        request, body, stream, done, disconnected = await take(self.streams)
        self.assertEqual(request.query, {'output_format': 'pcm_24000'})
        self.assertEqual(request.headers['xi-api-key'], 'fake-tts')
        self.assertNotIn('x-goog-api-key', request.headers)
        self.assertEqual(body, {'model_id': 'eleven_v3', 'language_code': 'ln', 'text': text})
        return stream, done, disconnected

    async def reply(self, text, finish='STOP'):
        parts = [{'text': 'hidden', 'thought': True}, {'text': text}]
        candidate = {'content': {'parts': parts}}
        if finish:
            candidate['finishReason'] = finish
        data = json.dumps({'candidates': [candidate]}, ensure_ascii=False).encode()
        await self.stream.write(b': ping\r\n\r\ndata: ' + data[:20])
        await self.stream.write(data[20:] + b'\r\n\r\n')
        if finish:
            self.done.set()

    async def flush(self, ctx, text):
        self.assertEqual(await take(self.tts), {'context_id': ctx, 'text': text + ' ', 'flush': True})
        self.assertEqual(await take(self.tts), {'context_id': ctx, 'close_context': True})

    async def audio(self, ctx, pcm=PCM):
        await self.voice.send_json({'contextId': ctx, 'audio': base64.b64encode(pcm).decode()})

    async def final(self, ctx):
        await self.voice.send_json({'contextId': ctx, 'isFinal': True})

    async def test_lingala_uses_one_v3_post_after_stop_and_streams_even_pcm_before_eof(self):
        self.assertEqual(live.live_cloud.LANGUAGES, ('pt', 'en'))
        await self.connect('ln')
        await self.upload()
        await self.heard('Mbóte', partial=True)
        await self.expect({'event': 'speech'})
        await self.expect({'event': 'partial', 'heard': 'Mbóte'})
        await self.heard('Mbóte!')
        body = await self.chat()
        instruction = body['systemInstruction']['parts'][0]['text']
        self.assertIn('Kinshasa Lingala only', instruction)
        self.assertIn('Never respond in French or English', instruction)
        self.assertEqual(body['contents'], [{'role': 'user', 'parts': [{'text': 'Mbóte!'}]}])
        await self.reply('Mbóte! Ozali ', finish=None)
        with self.assertRaises(TimeoutError):
            await asyncio.wait_for(self.streams.get(), .04)
        await self.reply('malamu?')
        prompt = 'Mbóte! Ozali malamu?'
        stream, done, _ = await self.v3(prompt)
        await stream.write(PCM + b'a')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
        await self.upload()
        await stream.write(b'bcd')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'abcd')
        done.set()
        await self.expect({'event': 'turn', 'heard': 'Mbóte!', 'prompt': prompt})
        await self.heard('Ɛɛ')
        await self.expect({'event': 'speech'})
        body = await self.chat()
        self.assertEqual(body['contents'][-2], {'role': 'model', 'parts': [{'text': prompt}]})
        self.assertTrue(self.scribes.empty() and self.voices.empty() and self.streams.empty())
        await self.ws.close()
        self.assertIsNone(await take(self.mic))
        await asyncio.wait_for(self.chat_cancelled.wait(), 2)

    async def test_lingala_barge_in_cancels_sse_and_v3_and_keeps_only_user_text(self):
        await self.connect('ln')
        await self.heard('Yebisá')
        await self.expect({'event': 'speech'})
        await self.chat()
        await self.reply('Nayoki yo malamu ', finish=None)
        await self.heard('ngai')
        await self.expect({'event': 'interrupted'})
        await asyncio.wait_for(self.chat_cancelled.wait(), 2)
        self.assertTrue(self.streams.empty())
        await self.chat()
        await self.reply('Ɛɛ!')
        stream, _, cancelled = await self.v3('Ɛɛ!')
        await stream.write(PCM + b'x')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
        await self.heard('lisolo', partial=True)
        await self.expect({'event': 'interrupted'})
        await self.expect({'event': 'partial', 'heard': 'Yebisá ngai lisolo'})
        await asyncio.wait_for(cancelled.wait(), 2)
        await self.heard('lisolo moko')
        body = await self.chat()
        heard = 'Yebisá ngai lisolo moko'
        self.assertEqual(body['contents'], [{'role': 'user', 'parts': [{'text': heard}]}])
        await self.reply('Yoká.')
        stream, done, _ = await self.v3('Yoká.')
        await stream.write(b'yz')
        done.set()
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'yz')
        await self.expect({'event': 'turn', 'heard': heard, 'prompt': 'Yoká.'})
        self.assertTrue(self.voices.empty() and self.streams.empty())

    async def test_lingala_v3_fails_closed_without_redirect_or_fallback(self):
        with self.assertNoLogs(level='WARNING'), patch.object(live, 'MAX_AUDIO', len(PCM)):
            for response in (web.Response(status=307, headers={'Location': '/target'}),
                             web.Response(status=403, text='private'), web.json_response({'error': 'private'}),
                             web.Response(body=b''), web.Response(body=b'x'),
                             web.Response(body=PCM + b'xx'), web.Response(body=b'RIFF' + b'00')):
                with self.subTest(status=response.status, body_size=len(response.body or b'')):
                    self.v3_response = response
                    await self.connect('ln')
                    await self.heard('Mbóte')
                    await self.expect({'event': 'speech'})
                    await self.chat()
                    await self.reply('Mbóte!')
                    await self.closed('provider')
                    self.assertIsNone(await take(self.mic))
        self.assertFalse(self.redirected)
        self.assertTrue(self.voices.empty())

    async def test_lingala_v3_disconnect_cancels_http_without_finishing_turn(self):
        await self.connect('ln')
        await self.heard('Mbóte')
        await self.expect({'event': 'speech'})
        await self.chat()
        await self.reply('Mbóte!')
        _, _, disconnected = await self.v3('Mbóte!')
        await self.ws.close()
        self.assertIsNone(await take(self.mic))
        await asyncio.wait_for(disconnected.wait(), 2)

    async def test_lingala_v3_rejects_split_container_and_truncated_sample(self):
        for first, last in ((b'RI', b'FF'), (PCM, b'x')):
            with self.subTest(last=last):
                await self.connect('ln')
                await self.heard('Mbóte')
                await self.expect({'event': 'speech'})
                await self.chat()
                await self.reply('Mbóte!')
                stream, done, _ = await self.v3('Mbóte!')
                await stream.write(first)
                if first == PCM:
                    self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
                else:
                    with self.assertRaises(TimeoutError):
                        await self.ws.receive(timeout=.04)
                await stream.write(last)
                done.set()
                await self.closed('provider')

    async def test_audio_streams_before_gemini_stop_and_continues_listening(self):
        await self.connect(ready=False)
        with self.assertRaises(TimeoutError):
            await self.ws.receive(timeout=.04)
        await self.ready()
        await self.upload(bytes(640))
        await self.heard(' ')
        await self.upload()
        await self.heard('Bom', partial=True)
        await self.expect({'event': 'speech'})
        await self.expect({'event': 'partial', 'heard': 'Bom'})
        await self.heard('Bom dia', partial=True)
        await self.expect({'event': 'partial', 'heard': 'Bom dia'})
        self.assertTrue(self.chats.empty())
        await self.heard('Bom dia!')
        body = await self.chat()
        self.assertEqual(body['systemInstruction']['parts'][0]['text'], FLASH_INSTRUCTION.format('Brazilian Portuguese'))
        self.assertEqual(body['contents'], [{'role': 'user', 'parts': [{'text': 'Bom dia!'}]}])
        await self.reply('Bom dia! Que', finish=None)
        self.assertEqual(await take(self.tts), {'context_id': '1', 'text': 'Bom dia! ', 'flush': True})
        await self.audio('1')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
        await self.upload()
        await self.reply('r conversar?')
        await self.flush('1', 'Quer conversar?')
        await self.audio('1', b'ab')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'ab')
        await self.final('1')
        prompt = 'Bom dia! Quer conversar?'
        await self.expect({'event': 'turn', 'heard': 'Bom dia!', 'prompt': prompt})
        await self.heard('Sim')
        await self.expect({'event': 'speech'})
        await self.context('2')
        body = await self.chat()
        self.assertEqual(body['contents'][-2], {'role': 'model', 'parts': [{'text': prompt}]})
        self.assertTrue(self.scribes.empty() and self.voices.empty())
        await self.ws.close()
        self.assertIsNone(await take(self.mic))
        self.assertIsNone(await take(self.tts))
        self.done.set()

    async def test_barge_in_cancels_gemini_closes_context_and_drops_stale_pcm(self):
        await self.connect('en')
        await self.upload()
        await self.heard('Make it')
        await self.expect({'event': 'speech'})
        body = await self.chat()
        self.assertEqual(body['systemInstruction']['parts'][0]['text'], FLASH_INSTRUCTION.format('English'))
        await self.reply('An obsolete answer for', finish=None)
        self.assertEqual(await take(self.tts), {'context_id': '1', 'text': 'An obsolete answer ',
                                              'flush': True})
        await self.audio('1')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
        await self.heard('brief', partial=True)
        await self.expect({'event': 'interrupted'})
        await self.expect({'event': 'partial', 'heard': 'Make it brief'})
        self.assertEqual(await take(self.tts), {'context_id': '1', 'close_context': True})
        self.done.set()
        await self.heard('brief!')
        await self.context('2')
        body = await self.chat()
        self.assertEqual(body['contents'], [{'role': 'user', 'parts': [{'text': 'Make it brief!'}]}])
        await self.reply('Sure!')
        await self.flush('2', 'Sure!')
        await self.audio('1')
        await self.final('1')
        await self.audio('2', b'xy')
        await self.final('2')
        self.assertEqual(await self.ws.receive_bytes(timeout=2), b'xy')
        await self.expect({'event': 'turn', 'heard': 'Make it brief!', 'prompt': 'Sure!'})

    async def test_twelve_paid_attempts_including_interruption_after_flush(self):
        await self.connect()
        await self.upload()
        for i in range(1, 13):
            ctx = str(i)
            await self.heard(ctx)
            await self.expect({'event': 'interrupted' if i == 2 else 'speech'})
            if i > 1:
                await self.context(ctx)
            body = await self.chat()
            self.assertLessEqual(len(body['contents']), 9)
            await self.reply('Sim.')
            await self.flush(ctx, 'Sim.')
            if i == 1:
                continue
            await self.audio(ctx)
            await self.final(ctx)
            self.assertEqual(await self.ws.receive_bytes(timeout=2), PCM)
            await self.expect({'event': 'turn', 'heard': '1 2' if i == 2 else ctx, 'prompt': 'Sim.'})
        await self.closed()
        self.assertIsNone(await take(self.mic))
        self.assertIsNone(await take(self.tts))

    async def test_invalid_input_before_ready_wrong_frame_control_and_burst(self):
        for frame in (b'', b'odd', bytes(642), b'RIFF' + bytes(636), PCM, '{"action":"end"}'):
            with self.subTest(size=len(frame)):
                await self.connect(ready=frame != PCM)
                send = self.ws.send_bytes if isinstance(frame, bytes) else self.ws.send_str
                await send(frame)
                await self.closed('invalid')
                self.assertIsNone(await take(self.mic))
        with patch.object(live, 'BURST_SECONDS', .01):
            await self.connect()
            await self.ws.send_bytes(PCM)
            await self.closed('invalid')

    async def test_private_errors_and_disconnect_during_setup(self):
        with self.assertNoLogs(level='WARNING'):
            await self.connect(ready=False)
            await self.ws.close()
            self.assertIsNone(await take(self.mic))
            self.assertIsNone(await take(self.tts))
            await self.connect(ready=False)
            await self.scribe.send_json({'message_type': 'auth_error', 'error': 'private'})
            await self.closed('provider')
            await self.connect()
            await self.upload()
            await self.heard('teste')
            await self.expect({'event': 'speech'})
            await self.chat()
            await self.reply('private', finish='SAFETY')
            await self.closed('provider')
            self.assertIsNone(await take(self.tts))
            await self.connect()
            await self.voice.send_json({'error': 'private'})
            await self.closed('provider')

    async def test_opt_in_language_and_redirect_guards(self):
        for language, flag, key, error in (('fr', '1', 'fake', 'invalid'), ('en', 'true', 'fake', 'provider'),
                                           ('ln', '0', 'fake', 'provider'),
                                           ('pt', '1', ' ', 'provider')):
            self.env.update(LIVE_CLOUD=flag, GEMINI_API_KEY=key)
            self.ws = await self.client.ws_connect('/live/' + language)
            await self.closed(error)
        self.env.update(GEMINI_API_KEY='fake')
        with patch.object(live, 'ELEVEN', live.ELEVEN + '/redirect'):
            self.ws = await self.client.ws_connect('/live/pt')
            await self.closed('provider')
        self.assertTrue(self.scribes.empty() and self.voices.empty() and self.chats.empty())

    async def test_timeouts_even_with_continuous_silence(self):
        for setting in ('SETUP_SECONDS', 'IDLE_SECONDS', 'ANSWER_SECONDS', 'SESSION_SECONDS'):
            with self.subTest(setting=setting), patch.object(live, setting, .3):
                await self.connect(ready=setting != 'SETUP_SECONDS')
                if setting == 'ANSWER_SECONDS':
                    await self.upload()
                    await self.heard('Oi')
                    await self.expect({'event': 'speech'})
                    await self.chat()
                if setting != 'SETUP_SECONDS':
                    await self.upload(bytes(640))
                    await self.upload(bytes(640))
                await self.closed('timeout')
                self.assertIsNone(await take(self.mic))
                if setting == 'ANSWER_SECONDS':
                    self.done.set()
