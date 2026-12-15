"""Command line interface for local voice interviews."""

import argparse
import asyncio
import os
import sys
import wave
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest='mode', required=True)
    for name, description in (
        ('demo', 'Real-time synthetic WAV conversation with a barge-in'),
        ('wav', 'One mono 16 kHz 16-bit PCM WAV per participant response'),
        ('mic', 'Live duplex microphone (wear headphones, Ctrl+C to discard)'),
    ):
        mode = modes.add_parser(name, help=description)
        mode.add_argument('--out', type=Path, default=Path('out'), help='New call directory')
        if name == 'wav':
            mode.add_argument('files', type=Path, nargs='+')
    args = parser.parse_args()
    os.umask(0o077)
    os.environ['HF_HUB_OFFLINE'] = '1'
    os.environ['ORT_DISABLE_TELEMETRY'] = '1'
    from loguru import logger
    # Pipecat debug traces may contain transcriptions.
    logger.remove()
    from .runtime import call, check_output, read_pcm

    try:
        check_output(args.out)
        paths = None
        if args.mode == 'demo':
            root = Path(__file__).resolve().parents[1] / 'demo'
            paths = [root / f'{i:02}.wav' for i in range(1, 7)]
        elif args.mode == 'wav':
            paths = args.files
        files = [read_pcm(path) for path in paths] if paths else None
    except (OSError, EOFError, wave.Error, ValueError) as exc:
        parser.error(f'Invalid WAV or output: {exc}')

    print('Loading offline speech models (CPU)...', flush=True)
    from .speech import Speech
    try:
        speech = Speech()
    except OSError:
        parser.error('Model files unavailable. Run python -m lingala.speech first.')
    try:
        return 0 if asyncio.run(call(speech, args.mode, files, args.out)) else 1
    except KeyboardInterrupt:
        print('Interrupted.')
        return 130


if __name__ == '__main__':
    sys.exit(main())
