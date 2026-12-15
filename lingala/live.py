"""Live speech sessions with turn-based audio or explicitly negotiated streaming."""

from dataclasses import dataclass
from importlib import import_module
import json
import os
import re

from aiohttp import WSMsgType, web

from .dialogue import Interview

SESSION_SECONDS = 600
MAX_CLOUD_TURNS = 12
HISTORY_PAIRS = 4
NATIVE = 'gemini-live'
STREAM_BRAINS = {NATIVE: NATIVE, 'elevenlabs': 'gemini'}


class InvalidTurn(Exception):
    pass


class Unavailable(Exception):
    pass


class ProviderError(Exception):
    pass


def private_request(request, origin):
    """Never enable paid providers behind the public proxy, even with keys installed."""
    if os.environ.get('LIVE_CLOUD') != '1' or not re.fullmatch(
            r'https?://(?:127\.0\.0\.1|localhost|\[::1\])(?::[0-9]+)?', origin or ''):
        return False
    scheme, host = origin.split('://')
    headers = request.headers
    address = request.transport.get_extra_info('sockname')
    loopback = ('127.0.0.1', '::1')
    if (request.remote not in loopback or not address or address[0] not in loopback
            or headers.getall('Host', []) != [host]
            or request.scheme != scheme or request.url.port != address[1]
            or headers.getall('Origin', [origin]) != [origin]
            or any(key.lower().startswith(('forwarded', 'x-forwarded', 'via', 'x-real-ip'))
                   for key in headers)):
        raise web.HTTPForbidden()
    return True


def _object(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise InvalidTurn
    return result


def _control(message):
    if message.type == WSMsgType.TEXT and len(message.data) <= 256:
        try:
            value = json.loads(message.data, object_pairs_hook=_object)
            if isinstance(value, dict):
                return value
        except ValueError:
            pass
    raise InvalidTurn


@dataclass(frozen=True)
class Config:
    lang: str
    voice: str
    brain: str
    cloud: bool
    stream: bool = False


def configure(message, options):
    data = _control(message)
    # Old pages asked permission to send microphone audio to ElevenLabs, not Google.
    if data.get('lang') == 'ln' and data.get('voice') == 'elevenlabs':
        if data.pop('audioTo', None) != 'gemini':
            raise InvalidTurn
    if data.keys() - {'stream'} != {'lang', 'voice', 'brain', 'cloud'}:
        raise InvalidTurn
    config = Config(**data)
    lang, voice, brain = config.lang, config.voice, config.brain
    if (lang not in ('ln', 'pt', 'en') or voice not in ('local', 'elevenlabs', NATIVE)
            or brain not in ('rules', 'gemini', 'grok', NATIVE)
            or (voice == NATIVE) != (brain == NATIVE)
            or config.cloud is not (voice != 'local' or brain != 'rules')
            or (lang == 'ln' and config.cloud
                and (config.stream is not True or lang not in options.get('streamLanguages', ())))
            or ('stream' in data and (config.stream is not True or STREAM_BRAINS.get(voice) != brain))):
        raise InvalidTurn
    if (lang not in options['languages'] or voice not in options['voices']
            or brain not in options['brains']
            or (config.stream and voice not in options.get('streams', ()))
            or (voice == 'local' and lang not in options.get('localLanguages', options['languages']))):
        raise Unavailable
    return config


async def read_pcm(ws, message, limit):
    """Collect exactly one utterance. A disconnect discards the unfinished turn."""
    pcm = bytearray()
    while message.type == WSMsgType.BINARY:
        block = message.data
        if not block or len(block) % 2 or len(pcm) + len(block) > limit:
            raise InvalidTurn
        pcm.extend(block)
        if pcm.startswith(b'RIFF'):
            raise InvalidTurn
        message = await ws.receive()
    if message.type != WSMsgType.TEXT:
        return None
    if not pcm or _control(message) != {'action': 'end'}:
        raise InvalidTurn
    return bytes(pcm)


def _optional(name):
    try:
        return import_module('.' + name, __package__)
    except (ImportError, OSError):
        return None


class Bridge:
    """One app, one native inference lock, one lazily loaded PT/EN voice engine."""

    def __init__(self, engine, wav):
        self.engine = engine
        self.wav = wav
        self.dialogue = _optional('live_dialogue')
        self.cloud = _optional('live_cloud')
        self.native = _optional('native_live')
        self.relays = {NATIVE: _optional('duplex'), 'elevenlabs': _optional('eleven_live')}
        speech = _optional('live_speech')
        try:
            self.local_class = speech.LocalSpeech if speech and speech.available() else None
        except (ImportError, OSError):
            self.local_class = None
        self._local = None

    def local(self):
        # Called only inside Engine.infer. Even a cancelled request keeps that
        # lock until the constructor or model call has actually returned.
        if self._local is None:
            self._local = self.local_class()
        return self._local

    def options(self, private):
        eleven, gemini, grok = (self.cloud.enabled() if private and self.cloud
                                else (False, False, False))
        options = dict(languages=['ln'], voices=['local'], brains=['rules'])
        if self.dialogue and (self.local_class or eleven):
            if eleven:
                options['voices'].append('elevenlabs')
            if gemini:
                options['brains'].append('gemini')
            if grok:
                options['brains'].append('grok')
        if gemini and self.native:
            options['voices'].append(NATIVE)
            options['brains'].append(NATIVE)
        streams = [voice for voice, brain in STREAM_BRAINS.items()
                   if voice in options['voices'] and brain in options['brains']
                   and callable(getattr(self.relays[voice], 'run', None))]
        if streams:
            options['streams'] = streams
        if (self.dialogue and self.local_class) or len(options['voices']) > 1:
            options['languages'].extend(('pt', 'en'))
            if not (self.dialogue and self.local_class):
                options['localLanguages'] = ['ln']
        return options


_GREETING = {
    'pt': 'Olá! Vamos testar a conversa. Não compartilhe dados pessoais. Sobre o que quer falar?',
    'en': 'Hi! Let’s test the conversation. Don’t share personal information. What would you like to talk about?',
}
_REPEAT = {'pt': 'Pode repetir, por favor?', 'en': 'Could you repeat that, please?'}
_GOODBYE = {'pt': 'Tudo bem. Até logo!', 'en': 'All right. Goodbye!'}
# Match whole utterances only. Negations and discussions of stopping aren't commands.
_STOP = {
    'pt': r'(?:por favor )?(?:(?:eu )?(?:quero|preciso|gostaria de) |pode |vamos )?'
          r'(?:parar|pare|para|encerrar|encerre|terminar|termine|finalizar|finalize)'
          r'(?: (?:a conversa|o chat|o teste|de conversar))?(?: agora)?(?: por favor)?',
    'en': r'(?:please )?(?:(?:i want to|i need to|i (?:would|d) like to|can we|can you|let s) )?'
          r'(?:stop|end|quit|finish)(?: (?:the |this |our )?(?:conversation|chat|test|talking))?'
          r'(?: now)?(?: please)?',
}


async def _provider(cloud, operation):
    try:
        return await operation
    except cloud.CloudError:
        raise ProviderError from None


class Session:
    def __init__(self, bridge, config):
        self.bridge = bridge
        self.config = config
        self.turns = 0
        self.history = []
        self.interview = None
        if config.brain == 'rules':
            self.interview = (bridge.dialogue.make_interview(config.lang) if bridge.dialogue
                              else Interview())

    async def _chat(self, heard):
        lang = self.config.lang
        words = ' '.join(re.findall(r'\w+', heard.casefold()))
        if re.fullmatch(_STOP[lang], words):
            return _GOODBYE[lang], 'completed'
        if not words:
            return _REPEAT[lang], 'active'
        cloud = self.bridge.cloud
        history = self.history + [('user', heard[:1000])]
        prompt = await _provider(cloud, cloud.chat(self.config.brain, lang, history))
        self.history = (history + [('assistant', prompt)])[-2 * HISTORY_PAIRS:]
        return prompt, 'active'

    async def reply(self, source):
        bridge, config = self.bridge, self.config
        lang, cloud = config.lang, bridge.cloud
        if lang == 'ln':
            result = await bridge.engine.reply(self.interview, source)
            if not self.interview.done:
                result['status'] = 'active'
            return result

        heard = ''
        if source is not None:
            if config.cloud and self.turns >= MAX_CLOUD_TURNS:
                raise TimeoutError
            self.turns += 1
            if config.voice == 'elevenlabs':
                heard = await _provider(cloud, cloud.transcribe(lang, source))
            else:
                heard = await bridge.engine.infer(lambda pcm: bridge.local().transcribe(lang, pcm), source)

        status = 'active'
        if self.interview is not None:
            prompt = self.interview.start() if source is None else self.interview.respond(heard)
            stage = self.interview.stage
            if self.interview.done:
                status = self.interview.result()['status']
        else:
            stage = 'chat'
            if source is None:
                prompt = _GREETING[lang]
            else:
                prompt, status = await self._chat(heard)

        if config.voice == 'elevenlabs':
            pcm = await _provider(cloud, cloud.synthesize(lang, prompt))
        else:
            pcm = await bridge.engine.infer(lambda text: bridge.local().synthesize(lang, text), prompt)
        return dict(stage=stage, status=status, prompt=prompt, heard=heard, audio=bridge.wav(pcm))
