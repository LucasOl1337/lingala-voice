"""Server-only PT/EN adapters. The live bridge must also require per-session opt-in."""

import json
import os
import re

import aiohttp


ELEVEN = 'https://api.elevenlabs.io/v1'
GEMINI = 'https://generativelanguage.googleapis.com/v1beta/models'
GROK = 'https://api.x.ai/v1/responses'
LANGUAGES = ('pt', 'en')
PCM_SECOND = 16_000 * 2
TIMEOUT = aiohttp.ClientTimeout(total=18, sock_connect=5)


class CloudError(Exception):
    """Unavailable provider, invalid input or failed request. Never expose provider details."""


def _setting(name, default):
    value = os.getenv(name, '').strip() or default
    return value if re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}', value) else None


def _voice():
    if os.getenv('LIVE_CLOUD') != '1':
        return None
    shared = os.getenv('ELEVENLABS_API_KEY', '').strip()
    stt = os.getenv('ELEVENLABS_STT_API_KEY', '').strip() or shared
    tts = os.getenv('ELEVENLABS_TTS_API_KEY', '').strip() or shared
    voice = _setting('ELEVENLABS_VOICE_ID', 'JBFqnCBsd6RMkjVDRZzb')
    return (stt, tts, voice) if stt and tts and voice else None


def _brain(brain):
    if os.getenv('LIVE_CLOUD') != '1':
        return None
    if brain == 'gemini':
        key = os.getenv('GEMINI_API_KEY', '').strip()
        model = _setting('GEMINI_MODEL', 'gemini-3.1-flash-lite')
    elif brain == 'grok':
        key = os.getenv('XAI_API_KEY', '').strip()
        model = _setting('GROK_MODEL', 'grok-4.3')
    else:
        return None
    return (key, model) if key and model else None


def enabled() -> tuple[bool, bool, bool]:
    """Local configuration only: ElevenLabs (both directions), Gemini, Grok."""
    return bool(_voice()), bool(_brain('gemini')), bool(_brain('grok'))


def _text(value, limit):
    return isinstance(value, str) and len(value) <= limit and bool(value.strip())


async def _post(url, headers, *, audio=False, **kwargs):
    # One paid operation, no redirects or retries, bounded even without Content-Length.
    limit = 60 * PCM_SECOND if audio else 256 * 1024
    try:
        async with aiohttp.ClientSession(timeout=TIMEOUT) as session:
            async with session.post(url, headers=headers, allow_redirects=False, **kwargs) as response:
                if response.status != 200:
                    raise CloudError
                if audio and not (response.content_type.startswith('audio/') or
                                  response.content_type == 'application/octet-stream'):
                    raise CloudError
                body = bytearray()
                async for chunk in response.content.iter_chunked(64 * 1024):
                    if len(body) + len(chunk) > limit:
                        raise CloudError
                    body.extend(chunk)
                if audio:
                    if not body or len(body) % 2 or body.startswith((b'RIFF', b'ID3', b'OggS', b'fLaC')):
                        raise CloudError
                    return bytes(body)
                return json.loads(body)
    except (aiohttp.ClientError, OSError, ValueError, RecursionError):
        raise CloudError from None


async def transcribe(lang: str, pcm: bytes) -> str:
    config = _voice()
    if not config or lang not in LANGUAGES or not isinstance(pcm, (bytes, bytearray)):
        raise CloudError
    if not 0 < len(pcm) <= 20 * PCM_SECOND or len(pcm) % 2 or pcm.startswith(b'RIFF'):
        raise CloudError
    if len(pcm) < PCM_SECOND // 10:  # Scribe requires at least 100 ms.
        return ''
    stt, _, _ = config
    form = aiohttp.FormData()
    form.add_field('model_id', 'scribe_v2')
    form.add_field('language_code', lang)
    form.add_field('file_format', 'pcm_s16le_16')
    form.add_field('tag_audio_events', 'false')
    form.add_field('timestamps_granularity', 'none')
    form.add_field('file', bytes(pcm), filename='turn.pcm', content_type='application/octet-stream')
    result = await _post(f'{ELEVEN}/speech-to-text', {'xi-api-key': stt}, data=form)
    text = result.get('text') if isinstance(result, dict) else None
    if not isinstance(text, str) or len(text) > 1000:
        raise CloudError
    return text.strip()


async def synthesize(lang: str, prompt: str) -> bytes:
    config = _voice()
    if not config or lang not in LANGUAGES or not _text(prompt, 500):
        raise CloudError
    _, tts, voice = config
    return await _post(f'{ELEVEN}/text-to-speech/{voice}', {'xi-api-key': tts},
                       params={'output_format': 'pcm_16000'}, audio=True,
                       json={'model_id': 'eleven_flash_v2_5', 'language_code': lang, 'text': prompt})


async def _gemini(key, model, instruction, history):
    contents = [{'role': 'model' if role == 'assistant' else 'user', 'parts': [{'text': text}]}
                for role, text in history]
    payload = {'systemInstruction': {'parts': [{'text': instruction}]}, 'contents': contents,
               'generationConfig': {'maxOutputTokens': 256}}
    result = await _post(f'{GEMINI}/{model}:generateContent', {'x-goog-api-key': key}, json=payload)
    candidate = result['candidates'][0]
    if candidate['finishReason'] != 'STOP':
        raise CloudError
    return ''.join(part['text'] for part in candidate['content']['parts']
                   if not part.get('thought') and 'text' in part)


async def _grok(key, model, instruction, history):
    messages = [{'role': 'system', 'content': instruction}]
    messages.extend({'role': role, 'content': text} for role, text in history)
    payload = {'model': model, 'input': messages, 'store': False, 'max_output_tokens': 256}
    if model == 'grok-4.3':
        payload['reasoning'] = {'effort': 'none'}
    result = await _post(GROK, {'Authorization': f'Bearer {key}'}, json=payload)
    if result['status'] != 'completed':
        raise CloudError
    return ''.join(part['text'] for item in result['output']
                   if item['type'] == 'message' and item['role'] == 'assistant'
                   for part in item['content'] if part['type'] == 'output_text')


async def chat(brain: str, lang: str, history: list[tuple[str, str]]) -> str:
    config = _brain(brain)
    if not config or lang not in LANGUAGES:
        raise CloudError
    if not isinstance(history, list) or not 1 <= len(history) <= 9:
        raise CloudError
    for entry in history:
        if not isinstance(entry, tuple) or len(entry) != 2:
            raise CloudError
        role, text = entry
        if role not in ('user', 'assistant') or not _text(text, 1000):
            raise CloudError
    if history[-1][0] != 'user':
        raise CloudError
    language = 'Brazilian Portuguese' if lang == 'pt' else 'English'
    instruction = (
        f'This is a voice chat test. Reply only in {language}, in one or two short spoken '
        'sentences, under 40 words, without formatting. Do not conduct an interview, ask for or '
        'repeat personal data, or assess age or consent.'
    )
    generate = _gemini if brain == 'gemini' else _grok
    try:
        reply = await generate(*config, instruction, history)
    except (KeyError, IndexError, TypeError, AttributeError):
        raise CloudError from None
    reply = ' '.join(reply.split())
    if not reply:
        raise CloudError
    return reply[:300].rstrip()
