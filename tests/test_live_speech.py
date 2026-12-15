"""Local speech remains optional. LIVE_TEST_MODELS=1 exercises real CPU models."""

import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from lingala import live_speech


class OptionalSpeechTest(unittest.TestCase):
    def test_never_resolve_model_names_or_relative_paths(self):
        for root in ('', 'small', 'models'):
            with self.subTest(root=root), patch.dict(os.environ, LIVE_MODELS=root):
                self.assertFalse(live_speech.available())
                with self.assertRaises(FileNotFoundError):
                    live_speech.LocalSpeech()

    def test_incomplete_installation(self):
        with tempfile.TemporaryDirectory() as folder, patch.dict(os.environ, LIVE_MODELS=folder):
            root = Path(folder)
            whisper = root / 'faster-whisper-small'
            whisper.mkdir()
            for name in ('model.bin', 'config.json', 'tokenizer.json', 'vocabulary.txt'):
                (whisper / name).write_bytes(b'x')
            for name in ('pt_BR-cadu-medium', 'en_US-ljspeech-medium'):
                (root / f'{name}.onnx').write_bytes(b'x')
                (root / f'{name}.onnx.json').write_bytes(b'x')
            for module in ('faster_whisper', 'piper_tts'):
                with self.subTest(module=module), patch.dict(sys.modules, {module: None}):
                    self.assertFalse(live_speech.available())
            for path in (root / 'en_US-ljspeech-medium.onnx', whisper / 'tokenizer.json'):
                with self.subTest(path=path):
                    path.unlink()
                    self.assertFalse(live_speech.available())
                    with self.assertRaises(FileNotFoundError):
                        live_speech.LocalSpeech()
                    path.write_bytes(b'x')


@unittest.skipUnless(os.environ.get('LIVE_TEST_MODELS') == '1', 'requires LIVE_MODELS and extras')
class LiveSpeechTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.speech = live_speech.LocalSpeech()

    def test_real_cpu_round_trip(self):
        self.assertTrue(live_speech.available())
        for lang, text, word in (
            ('pt', 'Sim, eu aceito participar.', 'participar'),
            ('en', 'Yes, I agree to participate.', 'participate'),
        ):
            with self.subTest(lang=lang):
                pcm = self.speech.synthesize(lang, text)
                self.assertIsInstance(pcm, bytes)
                self.assertFalse(pcm.startswith(b'RIFF'))
                self.assertGreater(len(pcm), 16_000)
                self.assertEqual(len(pcm) % 2, 0)
                self.assertIn(word, self.speech.transcribe(lang, pcm).casefold())

    def test_silence_and_invalid_inputs(self):
        self.assertEqual(self.speech.synthesize('pt', ' \n'), b'')
        for pcm in (b'', bytes(32_000), b'\x01\x02'):
            self.assertEqual(self.speech.transcribe('en', pcm), '')
        with self.assertRaises(ValueError):
            self.speech.transcribe('pt', b'\x01')
        with self.assertRaises(ValueError):
            self.speech.transcribe('ln', bytes(32_000))
        with self.assertRaises(ValueError):
            self.speech.synthesize('fr', 'Bonjour')
