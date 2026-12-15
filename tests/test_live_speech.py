"""Local speech remains optional. LIVE_TEST_MODELS=1 exercises real CPU models."""

import os
from pathlib import Path
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from lingala import live_speech


class OptionalSpeechTest(unittest.TestCase):
    def test_encoder_only_shortens_padding_on_short_turns(self):
        import numpy as np

        class Encoder:
            def __init__(self, path, **options):
                self.options = options

            def encode(self, features):
                return features

        with patch.dict(sys.modules, faster_whisper=SimpleNamespace(WhisperModel=Encoder)), \
                patch.object(live_speech, '_models', return_value=Path('/models')), \
                patch.object(live_speech, '_load_voice'):
            model = live_speech.LocalSpeech()._asr
        self.assertEqual(model.options['device'], 'cpu')
        self.assertEqual(model.options['cpu_threads'], 2)
        mel = np.zeros((80, 3000), dtype=np.float32)
        mel[:, 499] = 1
        short = model.encode(mel)
        np.testing.assert_array_equal(short, mel[:, :2000])
        self.assertTrue(short.flags.c_contiguous)
        for frame in (500, 2000, 2999):
            with self.subTest(frame=frame):
                late = mel.copy()
                late[0, frame] = 1e-9
                self.assertIs(model.encode(late), late)
        for other in (mel[None], mel[:, :2500]):
            self.assertIs(model.encode(other), other)

    def test_no_inferred_or_rewritten_answers(self):
        speech = live_speech.LocalSpeech.__new__(live_speech.LocalSpeech)
        pcm = b'\x01\x00' * 3200
        for lang, answer in (('pt', 'Não quero participar.'), ('en', 'I am 17 years old.'),
                             ('pt', 'Quero encerrar a entrevista.'), ('en', '')):
            with self.subTest(answer=answer):
                def transcribe(audio, **options):
                    self.assertEqual(options['language'], lang)
                    self.assertEqual(options['beam_size'], 3)
                    self.assertFalse(options['condition_on_previous_text'])
                    return ([SimpleNamespace(text=answer)] if answer else []), None

                speech._asr = SimpleNamespace(transcribe=transcribe)
                self.assertEqual(speech.transcribe(lang, pcm), answer)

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
