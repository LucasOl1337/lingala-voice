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

from lingala.audio import BLOCK, ENDPOINT, MAX_BLOCKS, MAX_SECONDS, MS, SILENCE, Duplex, mix
from lingala.pipeline import ASR_SECONDS, RATE, Reply, segments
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
        # Speech resuming just as the next prompt is ready keeps the floor.
        draft = Reply('draft', 'information', False, True, BOT * 5)
        device.replies.put((turns[0], draft))
        for _ in range(4):
            self.assertEqual(device.tick(VOICE), SILENCE)
        for _ in range(ENDPOINT + 1):
            self.assertEqual(device.tick(SILENCE), SILENCE)
        self.assertTrue(turns[1].continuation)
        self.assertEqual(turns[1].start_ms, turns[0].start_ms)
        self.assertIn(VOICE * 4, turns[1].pcm)
        self.assertIs(device.prompt, prompt)
        final = Reply('final', 'information', False, True, BOT, 'all words')
        device.replies.put((turns[1], final))
        self.assertEqual(device.tick(SILENCE), BOT)
        self.assertEqual([t['text'] for t in device.transcript], ['question', 'all words', 'final'])

    def test_pause_does_not_split_the_answer(self):
        turns = []
        device = Duplex(Reply('question', 'probe', False, True, BOT), turns.append,
                        vad=lambda b: b == VOICE)
        for block in [SILENCE] + [VOICE] * 8 + [SILENCE] * 29 + [VOICE] * 5 + [SILENCE] * ENDPOINT:
            device.tick(block)
        self.assertEqual(len(turns), 1)
        self.assertIn(VOICE * 8 + SILENCE * 29 + VOICE * 5, turns[0].pcm)

    def test_cannot_speak_past_a_gate_during_inference(self):
        for stage in ('consent', 'age'):
            turns = []
            device = Duplex(Reply('gate', stage, False, False, BOT), turns.append,
                            vad=lambda b: b == VOICE)
            for block in [SILENCE] + [VOICE] * 4 + [SILENCE] * ENDPOINT + [VOICE] * 2:
                device.tick(block)
            self.assertIsNone(turns[-1])
            self.assertTrue(device.stopped)
            self.assertFalse(device.audio)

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

    def test_speech_starting_in_last_gate_or_refusal_block_aborts(self):
        for stage in ('consent', 'age', 'done'):
            prompt = Reply('prompt', stage, stage == 'done', False, BOT)
            turns = []
            device = Duplex(prompt, turns.append, vad=lambda b: b == VOICE)
            device.tick(VOICE)
            device.tick(VOICE)
            self.assertEqual(turns, [None])
            self.assertNotEqual(device.stopped, 'finished')

    def test_speech_starting_at_the_last_block_waits_for_asr(self):
        turns = []
        device = Duplex(Reply('bye', 'done', True, True, BOT), turns.append,
                        vad=lambda b: b == VOICE)
        for block in [VOICE] * 8 + [SILENCE] * (ENDPOINT + 100):
            device.tick(block)
        self.assertIsNone(device.stopped)
        self.assertTrue(turns[0].farewell)
        self.assertEqual(len(turns), 1)
        # Don't accept the first courtesy if speech resumes before playback.
        device.replies.put((turns[0], Reply('', 'done', True, True, heard='Merci')))
        for block in [VOICE] * 8 + [SILENCE] * (ENDPOINT + 10):
            device.tick(block)
        self.assertIsNone(device.stopped)
        self.assertTrue(turns[-1].continuation)
        self.assertFalse(device.farewell_checked)

    def test_mix_saturates_without_wrap(self):
        loud = b'\xff\x7f\x00\x80'
        self.assertEqual(mix(loud, loud), loud)

    def test_limit_excludes_pre_roll_and_final_silence(self):
        for count in (1391, 2200, MAX_BLOCKS - 1, MAX_BLOCKS, MAX_BLOCKS + 1):
            with self.subTest(blocks=count):
                turns = []
                prompt = Reply('question', 'probe', False, True, BOT)
                device = Duplex(prompt, turns.append, vad=lambda b: b == VOICE)
                for _ in range(10):
                    device.tick(SILENCE)
                for _ in range(count):
                    device.tick(VOICE)
                for _ in range(ENDPOINT):
                    device.tick(SILENCE)
                if count > MAX_BLOCKS:
                    self.assertEqual(device.stopped, 'utterance too long')
                    self.assertEqual(turns, [None])
                else:
                    self.assertIsNone(device.stopped)
                    self.assertEqual(len(turns), 1)
                    self.assertIn(VOICE * count, turns[0].pcm)

    def test_long_answer_split_near_pause_without_loss_or_duplication(self):
        pcm = VOICE * 500 + SILENCE * 10 + VOICE * 960
        chunks = list(segments(pcm))
        self.assertEqual(b''.join(chunks), pcm)
        self.assertTrue(chunks[0].endswith(SILENCE))
        self.assertTrue(all(0 < len(c) <= ASR_SECONDS * RATE * 2 for c in chunks))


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

    async def run_files(self, answers, mode='wav', files=None):
        speech = SpeechDouble(answers)
        if files is None:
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

    async def run_live(self, hypotheses, stage):
        """Run call with a participant who does not wait for the next cue."""
        async def drive(device, files, demo):
            injected = False
            for _ in range(20000):
                if device.stopped:
                    return
                if not device.pending and not device.playing and not device.prompt.done:
                    for block in [VOICE] * 8 + [SILENCE] * ENDPOINT:
                        device.tick(block)
                if device.prompt.stage == stage and (device.pending or device.prompt.done) and not injected:
                    injected = True
                    for block in [VOICE] * 8 + [SILENCE] * ENDPOINT:
                        device.tick(block)
                device.tick(SILENCE)
                await asyncio.sleep(0)
            self.fail('call stalled')

        with patch('lingala.runtime.play_files', drive):
            return await self.run_files(hypotheses)

    async def test_goodbye_overlap_needs_explicit_courtesy(self):
        answers = ['Nandimi', 'Oui', 'Pasi', 'Baninga', 'Maman', 'Suka']
        for last in ('', 'Merci?', 'Non merci', 'Tika!', 'Matondi, effacez tout',
                     "Merci mais j'ai 17 ans", 'Nalingi koyeba makambo mosusu'):
            with self.subTest(last=last):
                self.assertIsNone(await self.run_live(answers + [last], 'done'))
        record = await self.run_live(answers + ['Matondi mingi!'], 'done')
        self.assertEqual(len(record['answers']), 4)
        self.assertEqual(len(record['latency_ms']), 4)
        self.assertEqual(record['transcript'][-1]['text'], 'Matondi mingi!')
        self.assertTrue(record['transcript'][-2]['interrupted'])
        self.assertEqual(record['interruptions'][0]['stage'], 'done')
        self.assertNotIn('Nandimi', str(record))

    async def test_extra_wav_is_not_ignored(self):
        answers = ['Nandimi', 'Oui', 'Pasi', 'Baninga', 'Maman', 'Suka']
        files = [VOICE * 8] * 6
        self.assertIsNone(await self.run_files(answers, files=files + [SILENCE * 30]))
        self.assertIsNone(await self.run_files(answers, files=files + [VOICE * 8] * 2))
        self.assertIsNone(await self.run_files(answers + ['Tika!']))
        record = await self.run_files(answers + ['Merci.'], files=files + [SILENCE * 15 + VOICE * 8])
        self.assertEqual(record['transcript'][-1]['text'], 'Merci.')
        self.assertFalse(record['interruptions'])

    async def test_continuation_changes_probe_not_question_count(self):
        record = await self.run_live(['Nandimi', 'Oui', 'Mangwele', 'pasi', 'Baninga',
                                      'Maman', 'Suka'], 'perception')
        self.assertEqual(record['answers']['perception'], 'Mangwele pasi')
        self.assertIn('pasi', record['transcript'][2]['text'])
        self.assertEqual(len(record['latency_ms']), 4)
        self.assertEqual(len(record['transcript']), 9)
        self.assertEqual(record['transcript'][1]['end_ms'] - record['transcript'][1]['start_ms'],
                         (16 + ENDPOINT) * MS)

    async def test_continuation_never_erases_a_refusal(self):
        for parts in (['Pasi', 'Naboyi'], ['Pasi', ''], ['Naboyi'], ['?']):
            with self.subTest(parts=parts):
                self.assertIsNone(await self.run_live(['Nandimi', 'Oui', *parts], 'perception'))

    async def test_long_answer_is_one_turn_and_can_end_in_withdrawal(self):
        short = VOICE * 8
        files = [short, short, VOICE * 1470, short, short, short]
        first = ['Nandimi', 'Oui', 'Pasi', 'mpe']
        self.assertIsNone(await self.run_files(first + ['Tika!'], files=files))
        record = await self.run_files(first + ['kobanga', 'Baninga', 'Maman', 'Suka'], files=files)
        self.assertEqual(record['answers']['perception'], 'Pasi mpe kobanga')
        self.assertEqual(len(record['latency_ms']), 4)
        self.assertEqual(record['transcript'][2]['stage'], 'probe')

    def test_wav_duration_limit_includes_last_sample(self):
        path = self.out.with_suffix('.wav')
        for extra in (0, 1):
            with wave.open(str(path), 'wb') as f:
                f.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
                f.writeframes(VOICE * MAX_BLOCKS + bytes(extra * 2))
            if extra:
                with self.assertRaises(ValueError):
                    read_pcm(path)
            else:
                self.assertEqual(len(read_pcm(path)), MAX_SECONDS * 2 * RATE)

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
