"""Exercise the actual HTTP encodings against fixtures on loopback, never provider APIs."""

import asyncio
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import aiohttp
from aiohttp import web
from aiohttp.test_utils import TestServer

from lingala import live_cloud as cloud


PCM = b'\x12\x34' * 1600
HISTORY = [('user', 'Hello'), ('assistant', 'Hello!'), ('user', 'Two plus two?')]


class LiveCloudTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.env = dict(LIVE_CLOUD='1', ELEVENLABS_STT_API_KEY='listen', ELEVENLABS_TTS_API_KEY='say',
                        GEMINI_API_KEY='google', XAI_API_KEY='xai')
        self.enterContext(patch.object(cloud, 'os', SimpleNamespace(getenv=self.env.get)))
        self.requests = []
        self.response = None
        app = web.Application()
        app.router.add_post('/', self.fixture)
        server = TestServer(app, host='127.0.0.1')
        self.addAsyncCleanup(server.close)
        await server.start_server()

        # Intercept before connecting, while retaining aiohttp's real multipart and JSON writers.
        post = aiohttp.ClientSession.post

        def local(session, url, **kwargs):
            self.assertIs(kwargs['allow_redirects'], False)
            self.assertLessEqual(session.timeout.total, 18)
            self.url = url
            return post(session, server.make_url('/'), **kwargs)

        self.enterContext(patch.object(aiohttp.ClientSession, 'post', local))

    async def fixture(self, request):
        if request.content_type == 'multipart/form-data':
            body = dict(await request.post())
            body['file'] = body['file'].file.read()
        else:
            body = await request.json()
        self.requests.append((self.url, request.headers, dict(request.query), body))
        return self.response

    async def test_requires_exact_server_opt_in_at_call_time(self):
        self.assertEqual(cloud.enabled(), (True, True, True))
        for flag in (None, 'true', '0', '1 '):
            self.env['LIVE_CLOUD'] = flag
            self.assertEqual(cloud.enabled(), (False, False, False))
            with self.assertRaises(cloud.CloudError):
                await cloud.transcribe('pt', PCM)
            with self.assertRaises(cloud.CloudError):
                await cloud.synthesize('en', 'Hello')
            for brain in ('gemini', 'grok'):
                with self.assertRaises(cloud.CloudError):
                    await cloud.chat(brain, 'pt', HISTORY)
        self.assertFalse(self.requests)

    async def test_voices_and_brains_are_independent(self):
        self.env.clear()
        self.env['LIVE_CLOUD'] = '1'
        self.assertEqual(cloud.enabled(), (False, False, False))
        self.env.update(GEMINI_API_KEY=' ', ELEVENLABS_STT_API_KEY='listen', XAI_API_KEY='xai')
        self.assertEqual(cloud.enabled(), (False, False, True))
        with self.assertRaises(cloud.CloudError):
            await cloud.transcribe('en', PCM)
        with self.assertRaises(cloud.CloudError):
            await cloud.chat('gemini', 'en', HISTORY)
        self.env.update(ELEVENLABS_API_KEY='shared', XAI_API_KEY='', GEMINI_API_KEY='google')
        self.assertEqual(cloud.enabled(), (True, True, False))
        self.env.update(ELEVENLABS_VOICE_ID='../test', GEMINI_MODEL='bad?name')
        self.assertEqual(cloud.enabled(), (False, False, False))
        self.assertFalse(self.requests)

    async def test_elevenlabs_pcm_roundtrip_and_key_selection(self):
        self.env['ELEVENLABS_API_KEY'] = 'shared'
        for lang, stt, tts in [('pt', 'listen', 'say'), ('en', 'listen', 'shared'), ('pt', 'shared', 'shared')]:
            self.response = web.json_response({'text': '  Olá! ', 'words': []})
            self.assertEqual(await cloud.transcribe(lang, PCM), 'Olá!')
            url, headers, params, body = self.requests.pop()
            self.assertEqual(url, 'https://api.elevenlabs.io/v1/speech-to-text')
            self.assertEqual(headers['xi-api-key'], stt)
            self.assertFalse(params)
            self.assertEqual(body, dict(model_id='scribe_v2', language_code=lang, file=PCM,
                                        file_format='pcm_s16le_16', tag_audio_events='false',
                                        timestamps_granularity='none'))
            self.response = web.Response(body=PCM, content_type='audio/pcm')
            self.assertEqual(await cloud.synthesize(lang, 'Olá!'), PCM)
            url, headers, params, body = self.requests.pop()
            voice = self.env.get('ELEVENLABS_VOICE_ID', 'JBFqnCBsd6RMkjVDRZzb')
            self.assertEqual(url, f'https://api.elevenlabs.io/v1/text-to-speech/{voice}')
            self.assertEqual(headers['xi-api-key'], tts)
            self.assertEqual(params, {'output_format': 'pcm_16000'})
            self.assertEqual(body, dict(language_code=lang, text='Olá!', model_id='eleven_flash_v2_5'))
            self.env['ELEVENLABS_VOICE_ID'] = 'OtherVoice'
            self.env.pop('ELEVENLABS_TTS_API_KEY' if tts == 'say' else 'ELEVENLABS_STT_API_KEY', None)

    async def test_scribe_silence_and_audio_too_short(self):
        self.assertEqual(await cloud.transcribe('en', PCM[:-2]), '')
        self.assertFalse(self.requests)
        self.response = web.json_response({'text': ''})
        self.assertEqual(await cloud.transcribe('pt', PCM * 200), '')

    async def test_gemini_multiturn_skips_thoughts(self):
        parts = [{'thought': True, 'text': 'internal'}, {'text': 'São '}, {'text': 'quatro.'}]
        self.response = web.json_response({'candidates': [{'finishReason': 'STOP', 'content': {'parts': parts}}]})
        self.assertEqual(await cloud.chat('gemini', 'pt', HISTORY), 'São quatro.')
        url, headers, params, body = self.requests.pop()
        self.assertEqual(url, 'https://generativelanguage.googleapis.com/v1beta/models/'
                              'gemini-3.1-flash-lite:generateContent')
        self.assertEqual(headers['x-goog-api-key'], 'google')
        self.assertFalse(params)
        self.assertIn('Brazilian Portuguese', body['systemInstruction']['parts'][0]['text'])
        self.assertEqual(body['contents'], [{'role': role, 'parts': [{'text': text}]}
                                            for role, (_, text) in zip(['user', 'model', 'user'], HISTORY)])
        self.assertEqual(body['generationConfig']['maxOutputTokens'], 256)

    async def test_grok_stateless_multiturn_only_reads_assistant_output(self):
        output = [{'type': 'reasoning', 'summary': [{'text': 'internal'}]},
                  {'type': 'message', 'role': 'assistant', 'content': [{'type': 'output_text', 'text': 'Four.'}]}]
        self.response = web.json_response({'status': 'completed', 'output': output})
        self.assertEqual(await cloud.chat('grok', 'en', HISTORY), 'Four.')
        url, headers, params, body = self.requests.pop()
        self.assertEqual(url, 'https://api.x.ai/v1/responses')
        self.assertEqual(headers['Authorization'], 'Bearer xai')
        self.assertFalse(params)
        self.assertEqual(body['model'], 'grok-4.3')
        self.assertIs(body['store'], False)
        self.assertEqual(body['reasoning'], {'effort': 'none'})
        self.assertEqual(body['max_output_tokens'], 256)
        self.assertEqual(body['input'][0]['role'], 'system')
        self.assertIn('English', body['input'][0]['content'])
        self.assertEqual(body['input'][1:], [dict(role=role, content=text) for role, text in HISTORY])

    async def test_model_overrides_and_spoken_reply_limit(self):
        self.env.update(GEMINI_MODEL='gemini-test', GROK_MODEL='grok-test')
        reply = 'a' * 400
        candidate = {'finishReason': 'STOP', 'content': {'parts': [{'text': reply}]}}
        self.response = web.json_response({'candidates': [candidate]})
        self.assertEqual(await cloud.chat('gemini', 'en', HISTORY), reply[:300])
        self.assertTrue(self.url.endswith('/gemini-test:generateContent'))
        output = [{'type': 'message', 'role': 'assistant',
                   'content': [{'type': 'output_text', 'text': reply}]}]
        self.response = web.json_response({'status': 'completed', 'output': output})
        self.assertEqual(await cloud.chat('grok', 'pt', HISTORY), reply[:300])
        body = self.requests.pop()[3]
        self.assertEqual(body['model'], 'grok-test')
        self.assertNotIn('reasoning', body)

    async def test_no_calls_for_invalid_inputs(self):
        for pcm in (b'', b'RIFF' + PCM, b'0', PCM * 201):
            with self.assertRaises(cloud.CloudError):
                await cloud.transcribe('pt', pcm)
        with self.assertRaises(cloud.CloudError):
            await cloud.transcribe('ln', PCM)
        for lang, prompt in [('fr', 'test'), ('ln', 'test'), ('en', ' '), ('pt', 'a' * 501)]:
            with self.assertRaises(cloud.CloudError):
                await cloud.synthesize(lang, prompt)
        for history in ([], HISTORY * 4, [('system', 'test'), *HISTORY], [('assistant', 'test')],
                        [('user', '')], [('user', 'a' * 1001)]):
            with self.assertRaises(cloud.CloudError):
                await cloud.chat('grok', 'en', history)
        for brain, lang in [('rules', 'pt'), ('gemini', 'ln'), ('grok', 'fr')]:
            with self.assertRaises(cloud.CloudError):
                await cloud.chat(brain, lang, HISTORY)
        self.assertFalse(self.requests)

    async def test_failures_never_forward_provider_messages_or_retry(self):
        for status in (302, 401, 429, 503):
            self.response = web.Response(status=status, text='private message')
            with self.assertRaises(cloud.CloudError) as ctx:
                await cloud.chat('grok', 'pt', HISTORY)
            self.assertNotIn('private', str(ctx.exception))
        self.assertEqual(len(self.requests), 4)
        for error in (TimeoutError, aiohttp.ClientConnectionError):
            with patch.object(aiohttp.ClientSession, 'post', side_effect=error('private')):
                with self.assertRaises(cloud.CloudError) as ctx:
                    await cloud.transcribe('pt', PCM)
                self.assertNotIn('private', str(ctx.exception))
        with patch.object(aiohttp.ClientSession, 'post', side_effect=asyncio.CancelledError):
            with self.assertRaises(asyncio.CancelledError):
                await cloud.synthesize('pt', 'Olá')

    async def test_reject_invalid_and_oversized_provider_responses(self):
        for audio in (b'', b'0', b'RIFF' + PCM, PCM * 601):
            self.response = web.Response(body=audio)
            with self.assertRaises(cloud.CloudError):
                await cloud.synthesize('en', 'Hello')
        self.response = web.json_response({'detail': 'error'})
        with self.assertRaises(cloud.CloudError):
            await cloud.synthesize('pt', 'Olá')
        for raw in (b'not JSON', b'{}', b'{"text":42}', b'x' * 300000):
            self.response = web.Response(body=raw)
            with self.assertRaises(cloud.CloudError):
                await cloud.transcribe('en', PCM)
        for brain, data in [('gemini', {'candidates': []}), ('gemini', {'candidates': [{'finishReason': 'SAFETY'}]}),
                            ('grok', {'status': 'incomplete'}), ('grok', {'status': 'completed', 'output': []})]:
            self.response = web.json_response(data)
            with self.assertRaises(cloud.CloudError):
                await cloud.chat(brain, 'pt', HISTORY)
