"""Exercise the real Pipecat pipeline and audio cursor without a mic or model cache."""

import asyncio
import contextlib
import io
import json
import tempfile
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

from lingala.audio import BLOCK, ENDPOINT, MS, SILENCE, Duplex, mix
from lingala.pipeline import Reply
from lingala.runtime import call, check_output, overlap_start, read_pcm

VOICE = b'\x21\x05' * (BLOCK // 2)
BOT = b'\x02\x13' * (BLOCK // 2)


class DuplexTests(unittest.TestCase):
    def test_demo_cue_does_not_land_in_a_natural_pause(self):
        prompt = SILENCE * 20 + BOT * 8 + SILENCE * 32
        self.assertEqual(overlap_start(prompt), 20)

    def test_playback_stops_before_endpoint_and_mix_has_no_tail(self):
        turns = []
        prompt = Reply('question', 'probe', False, True, BOT * 50)
        device = Duplex(prompt, turns.append, vad=lambda b: b == VOICE)
        self.assertEqual(device.tick(SILENCE), BOT)
        for _ in range(2):
            self.assertEqual(device.tick(VOICE), BOT)
        self.assertEqual(device.tick(VOICE), SILENCE)
        self.assertEqual(device.audio[-BLOCK:], VOICE)
        self.assertEqual(turns, [])
        self.assertEqual(device.interruptions, [{
            'stage': 'probe', 'speech_start_ms': MS, 'cut_ms': 3 * MS,
            'discarded_ms': 47 * MS,
        }])
        for _ in range(ENDPOINT):
            self.assertEqual(device.tick(SILENCE), SILENCE)
        self.assertIn(VOICE * 3, turns[0].pcm)
        self.assertEqual(turns[0].end_ms, 4 * MS)
        # A new answer during inference cannot bypass the next question.
        device.tick(VOICE)
        device.tick(VOICE)
        self.assertTrue(device.stopped)

    def test_real_silero_silence_never_interrupts(self):
        turns = []
        device = Duplex(Reply('hello', 'consent', False, False, BOT * 6), turns.append)
        for _ in range(6):
            self.assertEqual(device.tick(SILENCE), BOT)
        for _ in range(1000):
            self.assertEqual(device.tick(SILENCE), SILENCE)
        self.assertEqual(turns, [None])
        self.assertEqual(device.stopped, 'silence timeout')
        self.assertFalse(device.interruptions)
        self.assertFalse(device.audio)

    def test_speech_starting_in_last_gate_or_farewell_block_aborts(self):
        for stage in ('consent', 'age', 'done'):
            prompt = Reply('prompt', stage, stage == 'done', stage == 'done', BOT)
            turns = []
            device = Duplex(prompt, turns.append, vad=lambda b: b == VOICE)
            device.tick(VOICE)
            device.tick(VOICE)
            self.assertEqual(turns, [None])
            self.assertNotEqual(device.stopped, 'finished')

    def test_mix_saturates_without_wrap(self):
        loud = b'\xff\x7f\x00\x80'
        self.assertEqual(mix(loud, loud), loud)


class SpeechDouble:
    def __init__(self, hypotheses):
        self.hypotheses = iter(hypotheses)
        self.received = []

    def transcribe(self, pcm):
        self.received.append(pcm)
        return next(self.hypotheses)

    def synthesize(self, text):
        return BOT * 20


class CallTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.out = Path(folder.name) / 'results'

    async def run_files(self, answers, mode='wav'):
        speech = SpeechDouble(answers)
        files = [VOICE * 8] * len(answers)
        log = io.StringIO()
        sleep = asyncio.sleep

        # Accelerate the virtual WAV clock, not the pipeline or audio path.
        async def yield_only(delay):
            await sleep(0)

        with (patch('lingala.audio.SileroVADAnalyzer') as vad,
              patch('lingala.runtime.asyncio.sleep', yield_only),
              contextlib.redirect_stdout(log)):
            vad.return_value.voice_confidence.side_effect = lambda b: float(b == VOICE)
            saved = await call(speech, mode, files, self.out)
        self.assertEqual(len(speech.received), len(answers))
        for pcm in speech.received:
            self.assertIn(VOICE * 8, pcm)
            self.assertNotIn(BOT, pcm)
        if mode != 'demo':
            self.assertNotIn(answers[0], log.getvalue())
        self.assertEqual(saved, self.out.exists())
        if saved:
            return json.loads((self.out / 'call.json').read_text())

    async def test_no_trace_on_refusal_ineligibility_withdrawal_or_exhaustion(self):
        for answers in (['Naboyi'], ['Nandimi', 'Te'], ['Nandimi', 'Oui', 'Pasi', 'Tika!'],
                        ['Nandimi', 'Oui', 'Pasi']):
            with self.subTest(answers=answers):
                self.assertIsNone(await self.run_files(answers))

    async def test_only_approved_segment_is_saved(self):
        record = await self.run_files(['Nandimi', 'Oui', 'Pasi', 'Baninga', 'Maman', 'Suka'])
        self.assertEqual(record['status'], 'completed')
        self.assertEqual(len(record['latency_ms']), 4)
        transcript = record['transcript']
        self.assertEqual((transcript[0]['stage'], transcript[0]['start_ms']), ('perception', 0))
        self.assertEqual(transcript[-1]['stage'], 'done')
        self.assertNotIn('Nandimi', str(record))
        audio = read_pcm(self.out / 'call.wav')
        self.assertEqual(audio.count(VOICE * 8), 4)
        with self.assertRaises(FileExistsError):
            check_output(self.out)

    async def test_demo_has_a_real_cut_and_full_latency_series(self):
        r = await self.run_files(['Nandimi', 'Oui', 'Pasi', 'Baninga', 'Maman', 'Suka'], 'demo')
        self.assertEqual(len(r['transcript']), 13)
        self.assertEqual(len(r['latency_ms']), 6)
        self.assertEqual(len(r['interruptions']), 1)
        event = r['interruptions'][0]
        self.assertGreater(event['discarded_ms'], 0)
        self.assertEqual(r['transcript'][6]['end_ms'], event['cut_ms'])
        audio = read_pcm(self.out / 'call.wav')
        offset = event['cut_ms'] * BLOCK // MS
        self.assertEqual(audio[offset:offset + BLOCK], VOICE)

    def test_reject_wrong_rate_or_channels(self):
        path = self.out.with_suffix('.wav')
        for params in ((1, 2, 44100), (2, 2, 16000), (1, 1, 16000)):
            with wave.open(str(path), 'wb') as f:
                f.setparams((*params, 0, 'NONE', 'not compressed'))
                f.writeframes(VOICE)
            with self.assertRaises(ValueError):
                read_pcm(path)
