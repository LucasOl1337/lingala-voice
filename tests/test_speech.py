"""The model tests use the public CPU checkpoints, never a mock or a device."""

import os
import unittest
import wave
from pathlib import Path

DEMO = Path(__file__).resolve().parents[1] / "demo"


class DemoAudioTest(unittest.TestCase):
    def test_demo_files_are_nonempty_pcm(self):
        clips = sorted(DEMO.glob("*.wav"))
        self.assertEqual([clip.name for clip in clips], [f"{i:02}.wav" for i in range(1, 7)])
        edges = sorted((DEMO / "edges").glob("*.wav"))
        self.assertEqual(len(edges), 7)
        for path in clips + edges:
            with self.subTest(path=path), wave.open(str(path)) as clip:
                self.assertEqual(clip.getparams()[:3], (1, 2, 16_000))
                self.assertEqual(clip.getcomptype(), "NONE")
                pcm = clip.readframes(clip.getnframes())
                self.assertEqual(len(pcm), 2 * clip.getnframes())
                self.assertTrue(any(pcm))


@unittest.skipUnless(os.environ.get("LINGALA_TEST_MODELS") == "1", "requires cached speech models")
class OfflineSpeechTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from lingala.speech import Speech

        cls.speech = Speech()

    def test_empty_and_silent_inputs(self):
        self.assertEqual(self.speech.synthesize(" \n"), b"")
        for pcm in (b"", bytes(10), bytes(32_000)):
            self.assertEqual(self.speech.transcribe(pcm), "")
        with self.assertRaises(ValueError):
            self.speech.transcribe(b"\x00")  # incomplete int16

    def test_new_speech_and_refusal(self):
        import torch

        for text, words in (
            ("Lobi tokokende na zando kosomba mbisi.", ("kosomba", "mbisi")),
            ("Te, nandimi te.", ("te",)),
        ):
            with self.subTest(text=text), torch.random.fork_rng(devices=[]):
                torch.manual_seed(7)
                pcm = self.speech.synthesize(text)
                self.assertFalse(pcm.startswith(b"RIFF"))
                self.assertEqual(len(pcm) % 2, 0)
                self.assertGreater(len(pcm), 16_000)
                result = self.speech.transcribe(pcm).casefold().split()
                for word in words:
                    self.assertIn(word, result)

    def test_fictional_participant_including_french(self):
        # A different pitch and speed from the interviewer's, with a French
        # synthesizer for the last part of clip 05. Simulate endpoint padding.
        for number, words in ((1, ("nandimi",)), (3, ("pasi",)), (5, ("monganga", "centre"))):
            with self.subTest(number=number), wave.open(str(DEMO / f"{number:02}.wav")) as clip:
                pcm = bytes(6_400) + clip.readframes(clip.getnframes()) + bytes(15_360)
                result = self.speech.transcribe(pcm).casefold().split()
                for word in words:
                    self.assertIn(word, result)
