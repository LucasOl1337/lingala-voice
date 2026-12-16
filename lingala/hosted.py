"""Socket-activated cloud voice service. Run separately from lingala.web."""

import asyncio
from contextlib import suppress
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import secrets
import socket
import time

from aiohttp import web

from . import duplex, eleven_live, live

HOST = 'lingala.symbiose.si'
ORIGIN = 'https://' + HOST
COOKIE = '__Secure-lingala'
MAX_AGE = 7 * 24 * 60 * 60
MAX_SESSIONS = 64
MAX_STREAMS = 2
CONFIG_SECONDS = 10
RELAYS = {live.NATIVE: duplex, 'elevenlabs': eleven_live}
STREAM_LANGUAGES = ('pt', 'en', 'ln')
OPTIONS = dict(languages=STREAM_LANGUAGES, voices=tuple(RELAYS), brains=(live.NATIVE, 'gemini'),
               streams=tuple(RELAYS), streamLanguages=STREAM_LANGUAGES)


def _check(request, *, require_origin=True):
    headers = request.headers
    if headers.getall('Host', []) != [HOST] or request.query_string:
        raise web.HTTPForbidden()
    origins = headers.getall('Origin', [])
    if (require_origin or origins) and origins != [ORIGIN]:
        raise web.HTTPForbidden()


def _guests(raw):
    """Guest codes: {sha256: {daily, until}}. Each one has its own daily cap and expiry."""
    guests = {}
    for entry in raw or ():
        digest, daily, until = entry['sha256'], entry['daily'], entry['until']
        if (not isinstance(digest, str) or not re.fullmatch('[a-fA-F0-9]{64}', digest)
                or type(daily) is not int or not 0 < daily <= 500
                or type(until) not in (int, float) or until <= 0):
            raise ValueError('Invalid guest access')
        guests[digest.lower()] = dict(daily=daily, until=float(until))
    return guests


async def _authorized(request, digests):
    """Return the digest of the matching code, or None."""
    if request.content_type != 'application/json' or 'Content-Encoding' in request.headers:
        return None
    try:
        data = json.loads((await request.read()).decode('utf-8'), object_pairs_hook=live._object)
    except (ValueError, live.InvalidTurn, web.HTTPRequestEntityTooLarge):
        return None
    if not isinstance(data, dict) or data.keys() != {'code'}:
        return None
    code = data['code']
    if not isinstance(code, str) or re.fullmatch('[A-Za-z0-9]{24}', code) is None:
        return None
    given = sha256(code.encode('utf-8')).hexdigest()
    found = None
    for digest in digests:  # compare against every code, no early exit
        if secrets.compare_digest(given, digest):
            found = digest
    return found


def create_app(access_sha256, guest_access=None):
    if not re.fullmatch('[a-fA-F0-9]{64}', access_sha256):
        raise ValueError('Invalid access digest')
    digest = access_sha256.lower()
    guests = _guests(guest_access)
    if digest in guests:
        raise ValueError('Owner and guest codes must differ')
    sessions = {}  # opaque cookie -> absolute expiry timer, never refreshed by use
    owners = {}  # opaque cookie -> digest of the code that opened it
    usage = {}  # guest digest -> [UTC day, conversations started that day]
    active = {}  # conversation task -> cookie, including sockets awaiting consent

    def expired(code):
        guest = guests.get(code)
        return guest is not None and time.time() >= guest['until']

    def valid(token):
        expiry = sessions.get(token)
        return (expiry is not None and expiry.when() > asyncio.get_running_loop().time()
                and not expired(owners.get(token)))

    def spend(token):
        """Count one conversation against a guest code. False once its daily cap is reached."""
        guest = guests.get(owners.get(token))
        if guest is None:
            return True
        day = time.strftime('%Y-%m-%d', time.gmtime(time.time()))
        entry = usage.setdefault(owners[token], [day, 0])
        if entry[0] != day:
            entry[:] = [day, 0]
        if entry[1] >= guest['daily']:
            return False
        entry[1] += 1
        return True

    def revoke(token):
        expiry = sessions.pop(token, None)
        owners.pop(token, None)
        if expiry is not None:
            expiry.cancel()
            for task, owner in active.items():
                if owner == token:
                    task.cancel()

    async def access(request):
        _check(request, require_origin=request.method != 'GET')
        token = request.cookies.get(COOKIE)
        if request.method == 'POST':
            code = await _authorized(request, (digest, *guests))
            if code is None or expired(code):
                raise web.HTTPForbidden()
            revoke(token)
            if len(sessions) >= MAX_SESSIONS:
                raise web.HTTPTooManyRequests()
            token = secrets.token_urlsafe(32)
            sessions[token] = asyncio.get_running_loop().call_later(MAX_AGE, revoke, token)
            owners[token] = code
        elif request.method == 'DELETE':
            revoke(token)
            token = ''

        response = web.json_response(dict(streams=OPTIONS['streams'], streamLanguages=STREAM_LANGUAGES,
                                          lingalaInput='gemini', authorized=valid(token)),
                                     headers={'Cache-Control': 'no-store'})
        if request.method != 'GET':
            # The trailing slash excludes the legacy /live and /ws sockets.
            response.set_cookie(COOKIE, token, path='/live/', max_age=MAX_AGE if token else 0,
                                secure=True, httponly=True, samesite='Strict')
        return response

    async def cloud(request):
        _check(request)
        token = request.cookies.get(COOKIE)
        if not valid(token):
            raise web.HTTPForbidden()
        ws = web.WebSocketResponse(max_msg_size=1024, compress=False, heartbeat=25, timeout=2)
        await ws.prepare(request)
        task = asyncio.current_task()
        try:
            if not valid(token):
                error = 'unavailable'
            elif len(active) >= MAX_STREAMS:
                error = 'busy'
            else:
                active[task] = token
                try:
                    async with asyncio.timeout(CONFIG_SECONDS):
                        config = live.configure(await ws.receive(), OPTIONS)
                    # The shared parser also supports older non-streaming clients.
                    # Here each socket needs a fresh, explicit opt-in to streaming.
                    if not config.stream:
                        raise live.InvalidTurn
                    if not valid(token):
                        raise live.Unavailable
                    if not spend(token):
                        # Guest daily cap: the page shows its time/turn limit message.
                        raise TimeoutError
                    await RELAYS[config.voice].run(ws, config.lang)
                    return ws
                except live.InvalidTurn:
                    error = 'invalid'
                except live.Unavailable:
                    error = 'unavailable'
                except TimeoutError:
                    error = 'timeout'
                except Exception:
                    error = 'internal'
            if not ws.closed:
                with suppress(ConnectionError):
                    await ws.send_json({'error': error})
        finally:
            active.pop(task, None)
            await ws.close()
        return ws

    async def shutdown(app):
        for token in list(sessions):
            revoke(token)
        await asyncio.gather(*active, return_exceptions=True)

    app = web.Application(client_max_size=512, handler_args={'auto_decompress': False})
    app.on_shutdown.append(shutdown)
    app.router.add_get('/live/access', access, allow_head=False)
    app.router.add_post('/live/access', access)
    app.router.add_delete('/live/access', access)
    app.router.add_get('/live/cloud', cloud, allow_head=False)
    return app


def main():
    logging.disable(logging.CRITICAL)
    if os.environ.get('LISTEN_FDS') != '1' or os.environ.get('LISTEN_PID') != str(os.getpid()):
        raise SystemExit(1)
    try:
        credentials = json.loads((Path(os.environ['CREDENTIALS_DIRECTORY']) / 'voice').read_text())
        app = create_app(credentials['ACCESS_SHA256'], credentials.get('GUEST_ACCESS'))
        keys = {name: credentials[name].strip() for name in (
            'GEMINI_API_KEY', 'ELEVENLABS_STT_API_KEY', 'ELEVENLABS_TTS_API_KEY')}
        if not all(keys.values()):
            raise SystemExit(1)
        with socket.socket(fileno=3) as listener:
            if listener.family != socket.AF_UNIX or listener.type != socket.SOCK_STREAM:
                raise SystemExit(1)
            os.environ.update(keys, LIVE_CLOUD='1')
            web.run_app(app, sock=listener, access_log=None, print=None)
    except Exception:
        # Never put credential or provider details in the journal.
        raise SystemExit(1) from None


if __name__ == '__main__':
    main()
