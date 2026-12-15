"""Exercise the preview over a loopback socket, without a microphone."""

import asyncio
import base64
import io
import os
from pathlib import Path
import threading
import unittest
from unittest.mock import Mock, patch
import wave

from aiohttp import WSServerHandshakeError, WSMsgType
from aiohttp.test_utils import TestClient, TestServer

from lingala import dialogue, web

ORIGIN = 'https://preview.example'
OPENING = (
    'Mbote! Tozali komeka lisolo na ntina na mangwele. Kosangana ezali na bolingi na yo. '
    'Tokobomba mongongo mpe biyano na yo te. Okoki koleka motuna to kotika lisolo ntango nyonso. '
    'Ondimi kosangana?'
)
PCM = b'\x12\x34' * 3200
EXAMPLE = {'action': 'example'}
DEMO = Path(__file__).resolve().parents[1] / 'demo'


def read_pcm(name):
    with wave.open(str(DEMO / name)) as clip:
        return clip.readframes(clip.getnframes())


class PreviewTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.speech = Mock()
        self.speech.synthesize.return_value = PCM
        with patch.object(web, '_load_speech', return_value=self.speech):
            app = await web.create_app(ORIGIN)
        self.client = TestClient(TestServer(app))
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()

    async def connect(self):
        ws = await self.client.ws_connect('/ws', origin=ORIGIN)
        msg = await ws.receive_json(timeout=2)
        with wave.open(io.BytesIO(base64.b64decode(msg.pop('audio'), validate=True))) as clip:
            self.assertEqual(clip.getparams()[:3], (1, 2, 16000))
            self.assertEqual(clip.readframes(clip.getnframes()), PCM)
        self.assertEqual(msg, dict(stage='consent', prompt=OPENING, heard='', status='in_progress'))
        return ws

    async def assert_error(self, ws, error):
        self.assertEqual(await ws.receive_json(timeout=2), {'error': error})
        self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)

    async def test_exact_origin_and_public_routes(self):
        self.assertEqual((await self.client.get('/healthz')).status, 200)
        for path in ('/README.md', '/demo/01.wav', '/lingala/dialogue.py'):
            self.assertEqual((await self.client.get(path)).status, 404)
        for origin in (None, 'http://preview.example', ORIGIN + ':443', ORIGIN + '/'):
            with self.subTest(origin=origin), self.assertRaises(WSServerHandshakeError) as ctx:
                await self.client.ws_connect('/ws', origin=origin)
            self.assertEqual(ctx.exception.status, 403)
        await self.connect()

    async def test_clarification_and_repeat_use_only_web_disclosure(self):
        self.speech.transcribe.side_effect = ('Zongela', 'mbote', '')
        for prefix in ('', 'Limbisa, nasosoli malamu te. ', ''):
            ws = await self.connect()
            await ws.send_bytes(PCM)
            msg = await ws.receive_json()
            self.assertEqual(msg['prompt'], prefix + OPENING)
            self.assertEqual(msg['stage'], 'consent')
            await ws.close()
        self.assertEqual(dialogue.Interview().start(), dialogue.OPENING)
        self.assertEqual([c.args[0] for c in self.speech.synthesize.call_args_list],
                         [OPENING, 'Limbisa, nasosoli malamu te. ' + OPENING])

    async def test_example_is_stage_specific_pcm_after_a_skip(self):
        self.speech.transcribe.side_effect = ('ee', 'oui', 'leka', 'monganga')
        ws = await self.connect()
        for stage in ('age', 'perception', 'information'):
            await ws.send_bytes(PCM)
            self.assertEqual((await ws.receive_json())['stage'], stage)
        await ws.send_json(EXAMPLE)
        self.assertEqual((await ws.receive_json())['stage'], 'closing')
        self.assertIn(read_pcm('05.wav'), self.speech.transcribe.call_args.args[0])

    async def test_final_turn_decides_the_result(self):
        for words, status in ((['matondi'], 'completed'), (['na boyi'], 'withdrawn'),
                              (['j’ai 17 ans'], 'ineligible'), (['', ''], 'incomplete')):
            with self.subTest(status=status):
                hypotheses = ['nandimi', 'ee', 'pasi', 'likambo', 'monganga', *words]
                self.speech.transcribe.side_effect = hypotheses
                ws = await self.connect()
                for utterance in hypotheses:
                    await ws.send_bytes(PCM)
                    msg = await ws.receive_json()
                    self.assertEqual(msg['heard'], utterance)
                self.assertEqual((msg['stage'], msg['status']), ('done', status))
                self.assertEqual(msg['themes'], ['pain', 'health workers'] if status == 'completed' else [])
                self.assertEqual(msg['prompt'], dialogue.GOODBYE if status == 'completed' else dialogue.STOPPED)
                self.assertNotIn('answers', msg)
                close = await ws.receive(timeout=2)
                self.assertEqual((close.type, close.data), (WSMsgType.CLOSE, 1000))

    async def test_invalid_inputs_and_exact_duration_limit(self):
        for data in (b'', b'x', b'RIFF....WAVE', bytes(640002), 'not JSON', '{"action":"yes"}',
                     '{"action":"example","stage":"age"}'):
            ws = await self.connect()
            await (ws.send_bytes(data) if isinstance(data, bytes) else ws.send_str(data))
            await self.assert_error(ws, 'invalid')
        self.speech.transcribe.assert_not_called()
        self.speech.transcribe.return_value = 'ee'
        ws = await self.connect()
        await ws.send_bytes(bytes(640000))
        self.assertEqual((await ws.receive_json())['stage'], 'age')

    async def test_session_limit_and_release(self):
        sessions = [await self.connect() for _ in range(web.MAX_SESSIONS)]
        await self.assert_error(await self.client.ws_connect('/ws', origin=ORIGIN), 'busy')
        await sessions[0].close()
        await self.connect()

    async def test_idle_and_inference_failure(self):
        with patch.object(web, 'IDLE_SECONDS', .05):
            await self.assert_error(await self.connect(), 'timeout')
        self.speech.transcribe.side_effect = RuntimeError('not public')
        ws = await self.connect()
        await ws.send_bytes(PCM)
        await self.assert_error(ws, 'internal')

    async def test_disconnect_and_turn_timeout_during_native_work(self):
        entered, release = threading.Event(), threading.Event()

        def blocked(pcm):
            entered.set()
            release.wait(5)
            return 'ee'

        self.speech.transcribe.side_effect = blocked
        first, second = await self.connect(), await self.connect()
        try:
            await first.send_bytes(PCM)
            self.assertTrue(await asyncio.to_thread(entered.wait, 1))
            await asyncio.wait_for(first.close(), 1)
            self.assertFalse(release.is_set())
            self.assertEqual((await self.client.get('/healthz')).status, 200)
            with patch.object(web, 'TURN_SECONDS', .05):
                await second.send_bytes(PCM)
                await self.assert_error(second, 'timeout')
            self.assertEqual(self.speech.transcribe.call_count, 1)
        finally:
            release.set()
        third = await self.connect()
        await third.send_bytes(PCM)
        self.assertEqual((await third.receive_json())['stage'], 'age')
        self.assertEqual(self.speech.transcribe.call_count, 2)


@unittest.skipUnless(os.environ.get('LINGALA_TEST_MODELS') == '1', 'requires cached speech models')
class OfflinePreviewTest(unittest.IsolatedAsyncioTestCase):
    async def test_real_examples_and_late_withdrawal(self):
        app = await web.create_app(ORIGIN)
        async with TestClient(TestServer(app)) as client:
            for status in ('completed', 'withdrawn'):
                ws = await client.ws_connect('/ws', origin=ORIGIN)
                self.assertEqual((await ws.receive_json())['prompt'], OPENING)
                for stage in ('age', 'perception', 'probe', 'information', 'closing', 'done'):
                    if stage == 'done' and status == 'withdrawn':
                        await ws.send_bytes(read_pcm('edges/late-withdrawal.wav'))
                    else:
                        await ws.send_json(EXAMPLE)
                    msg = await ws.receive_json()
                    self.assertEqual(msg['stage'], stage)
                    self.assertTrue(msg['heard'])
                    with wave.open(io.BytesIO(base64.b64decode(msg['audio']))) as clip:
                        self.assertEqual(clip.getparams()[:3], (1, 2, 16000))
                        self.assertTrue(any(clip.readframes(clip.getnframes())))
                self.assertEqual(msg['status'], status)
                themes = ['pain', 'fear', 'trust', 'health workers'] if status == 'completed' else []
                self.assertEqual(msg['themes'], themes)
                self.assertEqual((await ws.receive(timeout=2)).data, 1000)
