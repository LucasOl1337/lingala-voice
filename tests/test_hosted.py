"""Hosted voice over loopback. No live credentials, browser or provider calls."""

from hashlib import sha256
import json
import os
from pathlib import Path
import secrets
import socket
import unittest
from unittest.mock import patch

from aiohttp import DummyCookieJar, WSMsgType, WSServerHandshakeError
from aiohttp.test_utils import TestClient, TestServer

from lingala import hosted

HOST = 'lingala.symbiose.si'
HEADERS = {'Host': HOST, 'Origin': 'https://' + HOST}
ACCESS = '/live/access'
CLOUD = '/live/cloud'
CODE = secrets.token_hex(12)
DIGEST = sha256(CODE.encode()).hexdigest()
STREAMS = ['gemini-live', 'elevenlabs']
GEMINI = dict(lang='pt', voice='gemini-live', brain='gemini-live', cloud=True, stream=True)
ELEVEN = dict(GEMINI, lang='en', voice='elevenlabs', brain='gemini')


async def relay(ws, lang):
    await ws.send_json({'event': 'ready'})
    await ws.receive()


class HostedTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.gemini = self.enterContext(patch.object(hosted.duplex, 'run', side_effect=relay))
        self.eleven = self.enterContext(patch.object(hosted.eleven_live, 'run', side_effect=relay))
        self.client = TestClient(TestServer(hosted.create_app(DIGEST)), cookie_jar=DummyCookieJar())
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()

    async def check_access(self, response, authorized):
        self.assertEqual(response.status, 200)
        self.assertEqual(response.headers['Cache-Control'], 'no-store')
        self.assertEqual(await response.json(), dict(streams=STREAMS, streamLanguages=['pt', 'en', 'ln'],
                                                     lingalaInput='gemini', authorized=authorized))

    async def login(self, headers=HEADERS):
        response = await self.client.post(ACCESS, headers=headers, json={'code': CODE})
        await self.check_access(response, True)
        cookie = response.cookies[hosted.COOKIE]
        self.assertTrue(cookie['secure'] and cookie['httponly'])
        self.assertEqual(cookie['samesite'], 'Strict')
        self.assertEqual(cookie['path'], '/live/')
        self.assertFalse(cookie['domain'])
        self.assertEqual(int(cookie['max-age']), 7 * 86400)
        self.assertNotIn(CODE, cookie.value)
        self.assertNotIn(DIGEST, cookie.value)
        return dict(HEADERS, Cookie=f'{cookie.key}={cookie.value}')

    async def denied(self, headers):
        with self.assertRaises(WSServerHandshakeError) as caught:
            await self.client.ws_connect(CLOUD, headers=headers)
        self.assertEqual(caught.exception.status, 403)

    async def connect(self, headers, config):
        ws = await self.client.ws_connect(CLOUD, headers=headers)
        await ws.send_json(config)
        self.assertEqual(await ws.receive_json(timeout=2), {'event': 'ready'})
        return ws

    async def test_public_options_and_access_lifecycle(self):
        await self.check_access(await self.client.get(ACCESS, headers={'Host': HOST}), False)
        await self.denied(HEADERS)
        for path in ('/live/options', '/live', '/ws'):
            self.assertEqual((await self.client.get(path, headers=HEADERS)).status, 404)
        headers = await self.login()
        response = await self.client.get(ACCESS, headers=headers)
        await self.check_access(response, True)
        self.assertFalse(response.cookies)
        response = await self.client.delete(ACCESS, headers=headers)
        await self.check_access(response, False)
        cookie = response.cookies[hosted.COOKIE]
        self.assertEqual((cookie['path'], cookie['max-age']), ('/live/', '0'))
        await self.check_access(await self.client.get(ACCESS, headers=headers), False)
        await self.denied(headers)
        self.gemini.assert_not_called()
        self.eleven.assert_not_called()

    async def test_exact_host_and_origin_required(self):
        headers = await self.login()
        for field, value in [('Host', HOST + ':443'), ('Origin', None), ('Origin', 'http://' + HOST),
                             ('Origin', HEADERS['Origin'] + '/'), ('Origin', HEADERS['Origin'] + '.test')]:
            other = headers.copy()
            if value is None:
                del other[field]
            else:
                other[field] = value
            if value is not None:
                self.assertEqual((await self.client.get(ACCESS, headers=other)).status, 403)
            response = await self.client.post(ACCESS, headers=other, json={'code': CODE})
            self.assertEqual(response.status, 403)
            self.assertEqual((await self.client.delete(ACCESS, headers=other)).status, 403)
            await self.denied(other)
        await self.check_access(await self.client.get(ACCESS, headers=headers), True)

    async def test_only_exact_json_code_is_accepted(self):
        for kwargs in ({'json': {'code': 'x' * 24}}, {'json': {'code': 1}}, {'json': [CODE]},
                       {'json': {'code': CODE, 'extra': True}}, {'data': json.dumps({'code': CODE})},
                       {'json': {'code': 'x' * 512}}, {'data': '{', 'content_type': 'application/json'},
                       {'data': '{"code":"","code":"' + CODE + '"}', 'content_type': 'application/json'}):
            headers = HEADERS.copy()
            if 'content_type' in kwargs:
                headers['Content-Type'] = kwargs.pop('content_type')
            response = await self.client.post(ACCESS, headers=headers, **kwargs)
            self.assertEqual(response.status, 403)
            self.assertFalse(response.cookies)
            self.assertNotIn(CODE, await response.text())

    async def test_login_rotates_token_without_exceeding_capacity(self):
        with patch.object(hosted, 'MAX_SESSIONS', 1):
            first = await self.login()
            response = await self.client.post(ACCESS, headers=HEADERS, json={'code': CODE})
            self.assertEqual(response.status, 429)
            second = await self.login(first)
            self.assertNotEqual(first, second)
            await self.denied(first)
            await self.check_access(await self.client.get(ACCESS, headers=second), True)

    async def test_stream_consent_each_time_and_exact_pairs(self):
        headers = await self.login()
        for config, runner in ((GEMINI, self.gemini), (ELEVEN, self.eleven)):
            for lang in ('pt', 'en', 'ln'):
                opts = dict(config, lang=lang)
                if lang == 'ln' and config == ELEVEN:
                    opts['audioTo'] = 'gemini'
                ws = await self.connect(headers, opts)
                self.assertEqual(runner.await_args.args[1], lang)
                await ws.close()
        self.assertEqual((self.gemini.await_count, self.eleven.await_count), (3, 3))

    async def test_never_relay_other_modes_or_implicit_consent(self):
        headers = await self.login()
        legacy = GEMINI.copy()
        del legacy['stream']
        for config in (legacy, dict(legacy, lang='ln'), dict(ELEVEN, lang='ln'),
                       dict(ELEVEN, lang='ln', audioTo='elevenlabs'), dict(ELEVEN, audioTo='gemini'),
                       dict(ELEVEN, lang='ln', audioTo='gemini', cloud=False),
                       dict(GEMINI, lang='fr'), dict(ELEVEN, lang='lin'),
                       dict(GEMINI, cloud=False), dict(ELEVEN, cloud=1), dict(GEMINI, stream=1),
                       dict(ELEVEN, stream=False), dict(ELEVEN, brain='grok'), dict(GEMINI, brain='gemini'),
                       dict(lang='pt', voice='local', brain='rules', cloud=False), dict(ELEVEN, extra=1)):
            ws = await self.client.ws_connect(CLOUD, headers=headers)
            await ws.send_json(config)
            self.assertIn(await ws.receive_json(timeout=2), ({'error': 'invalid'}, {'error': 'unavailable'}))
            self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)
        self.gemini.assert_not_called()
        self.eleven.assert_not_called()

    async def test_two_slots_include_pending_config_and_release_on_logout(self):
        first, second = await self.login(), await self.login()
        waiting = await self.client.ws_connect(CLOUD, headers=first)
        running = await self.connect(second, ELEVEN)
        busy = await self.client.ws_connect(CLOUD, headers=second)
        self.assertEqual(await busy.receive_json(timeout=2), {'error': 'busy'})
        await busy.close()
        await self.check_access(await self.client.delete(ACCESS, headers=first), False)
        self.assertEqual((await waiting.receive(timeout=2)).type, WSMsgType.CLOSE)
        other = await self.connect(second, GEMINI)
        await self.check_access(await self.client.delete(ACCESS, headers=second), False)
        for ws in (running, other):
            self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)

    async def test_expiry_closes_active_call_and_forgets_cookie(self):
        with patch.object(hosted, 'MAX_AGE', 0.25):
            response = await self.client.post(ACCESS, headers=HEADERS, json={'code': CODE})
        cookie = response.cookies[hosted.COOKIE]
        headers = dict(HEADERS, Cookie=f'{cookie.key}={cookie.value}')
        ws = await self.connect(headers, GEMINI)
        self.assertEqual((await ws.receive(timeout=2)).type, WSMsgType.CLOSE)
        await self.denied(headers)

    async def test_config_timeout_and_sanitized_errors(self):
        headers = await self.login()
        with patch.object(hosted, 'CONFIG_SECONDS', 0.01):
            ws = await self.client.ws_connect(CLOUD, headers=headers)
            self.assertEqual(await ws.receive_json(timeout=2), {'error': 'timeout'})
            self.gemini.assert_not_called()
            await ws.close()
        self.gemini.side_effect = RuntimeError('not for clients')
        ws = await self.client.ws_connect(CLOUD, headers=headers)
        await ws.send_json(GEMINI)
        self.assertEqual(await ws.receive_json(timeout=2), {'error': 'internal'})
        await ws.close()


class ActivationTest(unittest.TestCase):
    def setUp(self):
        self.enterContext(patch.dict(os.environ, {'LISTEN_FDS': '1', 'LISTEN_PID': str(os.getpid()),
                                                 'CREDENTIALS_DIRECTORY': '/synthetic'}, clear=True))
        self.enterContext(patch.object(hosted.logging, 'disable'))
        self.run_app = self.enterContext(patch.object(hosted.web, 'run_app'))
        self.read = self.enterContext(patch.object(Path, 'read_text', autospec=True))

    def test_only_systemd_unix_socket_and_credential_keys(self):
        keys = {name: secrets.token_hex(8) for name in (
            'GEMINI_API_KEY', 'ELEVENLABS_STT_API_KEY', 'ELEVENLABS_TTS_API_KEY')}
        self.read.return_value = json.dumps(dict(keys, ACCESS_SHA256=DIGEST, UNUSED='unused',
                                                   GUEST_ACCESS=[dict(sha256='b' * 64, daily=3, until=2e9)]))
        with socket.socket(socket.AF_UNIX) as listener, patch.object(socket, 'socket', return_value=listener) as fd:
            hosted.main()
        fd.assert_called_once_with(fileno=3)
        self.read.assert_called_once_with(Path('/synthetic/voice'))
        self.assertEqual(self.run_app.call_args.kwargs, dict(sock=listener, access_log=None, print=None))
        self.assertEqual(os.environ['LIVE_CLOUD'], '1')
        for name, value in keys.items():
            self.assertEqual(os.environ[name], value)
        self.assertNotIn('ACCESS_SHA256', os.environ)
        self.assertNotIn('UNUSED', os.environ)

    def test_missing_activation_or_invalid_credentials_fail_closed(self):
        for name, value in (('LISTEN_PID', '0'), ('LISTEN_FDS', '0'), ('LISTEN_FDS', '2')):
            with patch.dict(os.environ, {name: value}), self.assertRaises(SystemExit):
                hosted.main()
        self.read.assert_not_called()
        for data in ('{', '{}', '{"ACCESS_SHA256":"bad"}', json.dumps({'ACCESS_SHA256': DIGEST})):
            self.read.return_value = data
            with self.assertRaises(SystemExit):
                hosted.main()
        self.assertNotIn('LIVE_CLOUD', os.environ)
        self.run_app.assert_not_called()


class GuestAccessTest(unittest.IsolatedAsyncioTestCase):
    """Guest code: own daily cap and expiry, owner code untouched."""

    async def asyncSetUp(self):
        self.gemini = self.enterContext(patch.object(hosted.duplex, 'run', side_effect=relay))
        self.enterContext(patch.object(hosted.eleven_live, 'run', side_effect=relay))
        self.guest = secrets.token_hex(12)
        self.clock = [1_000_000.0]
        self.enterContext(patch.object(hosted.time, 'time', side_effect=lambda: self.clock[0]))
        guests = [dict(sha256=sha256(self.guest.encode()).hexdigest(), daily=2, until=1_000_000.0 + 86400 * 3)]
        self.client = TestClient(TestServer(hosted.create_app(DIGEST, guests)), cookie_jar=DummyCookieJar())
        self.addAsyncCleanup(self.client.close)
        await self.client.start_server()

    async def login(self, code):
        response = await self.client.post(ACCESS, headers=HEADERS, json={'code': code})
        self.assertEqual(response.status, 200)
        cookie = response.cookies[hosted.COOKIE]
        return dict(HEADERS, Cookie=f'{cookie.key}={cookie.value}')

    async def start(self, headers):
        ws = await self.client.ws_connect(CLOUD, headers=headers)
        await ws.send_json(GEMINI)
        message = await ws.receive_json(timeout=2)
        await ws.close()
        return message

    async def test_daily_cap_resets_next_day_and_owner_is_unlimited(self):
        guest, owner = await self.login(self.guest), await self.login(CODE)
        self.assertEqual(await self.start(guest), {'event': 'ready'})
        self.assertEqual(await self.start(guest), {'event': 'ready'})
        self.assertEqual(await self.start(guest), {'error': 'timeout'})
        for _ in range(3):
            self.assertEqual(await self.start(owner), {'event': 'ready'})
        self.clock[0] += 86400
        self.assertEqual(await self.start(guest), {'event': 'ready'})
        self.assertEqual(self.gemini.await_count, 6)

    async def test_cap_is_per_code_not_per_login(self):
        first = await self.login(self.guest)
        self.assertEqual(await self.start(first), {'event': 'ready'})
        second = await self.login(self.guest)
        self.assertEqual(await self.start(second), {'event': 'ready'})
        self.assertEqual(await self.start(second), {'error': 'timeout'})

    async def test_expired_guest_cannot_login_and_open_session_dies(self):
        headers = await self.login(self.guest)
        self.clock[0] += 86400 * 3
        response = await self.client.get(ACCESS, headers=headers)
        self.assertFalse((await response.json())['authorized'])
        await HostedTest.denied(self, headers)
        response = await self.client.post(ACCESS, headers=HEADERS, json={'code': self.guest})
        self.assertEqual(response.status, 403)
        self.assertEqual((await self.client.post(ACCESS, headers=HEADERS, json={'code': CODE})).status, 200)

    def test_invalid_guest_config_fails_closed(self):
        good = dict(sha256='a' * 64, daily=5, until=2e9)
        for bad in ([dict(good, sha256='x')], [dict(good, daily=0)], [dict(good, daily=True)],
                    [dict(good, until=-1)], [dict(good, sha256=DIGEST)], [{'sha256': 'a' * 64}]):
            with self.assertRaises((ValueError, KeyError)):
                hosted.create_app(DIGEST, bad)
        hosted.create_app(DIGEST, [good])
        hosted.create_app(DIGEST, None)
