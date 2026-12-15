"""Populate LIVE_MODELS from public, pinned revisions or check it offline."""

import argparse
import hashlib
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
from urllib.request import urlopen

WHISPER = 'https://huggingface.co/Systran/faster-whisper-small/resolve/536b0662742c02347bc0e980a01041f333bce120'
PIPER = 'https://huggingface.co/rhasspy/piper-voices/resolve/58a8b9408e89ae616f72cdef2df05ebce43aa58d'
FILES = {
    'faster-whisper-small/config.json':
        'b55496ac7940a7ae47d2c01eab40edfd8701feec1229d9cce3b40014383fb828',
    'faster-whisper-small/model.bin':
        '3e305921506d8872816023e4c273e75d2419fb89b24da97b4fe7bce14170d671',
    'faster-whisper-small/tokenizer.json':
        'fb7b63191e9bb045082c79fd742a3106a12c99513ab30df4a0d47fa6cb6fd0ab',
    'faster-whisper-small/vocabulary.txt':
        '34ce3fe1c5041027b3f8d42912270993f986dbc4bb34cf27f951e34a1e453913',
    'pt_BR-cadu-medium.onnx':
        'd5a662e3f606d5a49dd29ba9ce90c304ae45dd9543f8b0c773bcb0de282499de',
    'pt_BR-cadu-medium.onnx.json':
        '28c27ae86debf5e304176c5be533bbb3a483e456f42272eeb7dbfede48dae741',
    'en_US-ljspeech-medium.onnx':
        '6f52a751e2349abe7a76735eb09dc1875298c77ea2342ffd2fef79ff81b87f22',
    'en_US-ljspeech-medium.onnx.json':
        '141d612cc0a95ed7efc1ca936b845c2364967f2e9217c5dbfcf69fc4d6c65860',
}


def source(name):
    if '/' in name:
        return f'{WHISPER}/{Path(name).name}'
    locale, speaker, quality = name.split('.')[0].split('-')
    return f'{PIPER}/{locale[:2]}/{locale}/{speaker}/{quality}/{name}'


def sha256(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f, 'sha256').hexdigest()


def prepare(root, check):
    for name, digest in FILES.items():
        path = root / name
        if path.is_file() and sha256(path) == digest:
            print('OK', name)
            continue
        if check:
            raise SystemExit(f'Missing or invalid SHA256: {path}')
        print('Downloading', name, flush=True)
        path.parent.mkdir(parents=True, exist_ok=True)
        with TemporaryDirectory(dir=path.parent) as staging:
            tmp = Path(staging) / path.name
            with urlopen(source(name), timeout=120) as response, tmp.open('wb') as output:
                shutil.copyfileobj(response, output)
            if sha256(tmp) != digest:
                raise SystemExit(f'Unexpected SHA256 for {name}')
            tmp.replace(path)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('models', type=Path, help='directory to use as LIVE_MODELS')
    parser.add_argument('--check', action='store_true', help='verify only, never download')
    args = parser.parse_args()
    prepare(args.models, args.check)
