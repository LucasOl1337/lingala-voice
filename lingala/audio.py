"""The duplex audio clock. Only this thread owns the playback cursor."""

from collections import deque
from dataclasses import dataclass
from queue import SimpleQueue
from time import monotonic

import numpy as np
from pipecat.audio.vad.silero import SileroVADAnalyzer

from .pipeline import RATE, Reply, elapsed_ms

SAMPLES = 512  # one Silero window
BLOCK = SAMPLES * 2
MS = SAMPLES * 1000 // RATE
SILENCE = bytes(BLOCK)
ONSET = 2
ENDPOINT = 34  # 1,088 ms: allow a 900 ms thinking pause plus onset jitter
# Allow a full minute plus another thought. 2,500 windows (2.44 MiB)
# of mono PCM per answer, with pre-roll and trailing silence billed separately.
MAX_SECONDS = 80
MAX_BLOCKS = MAX_SECONDS * 1000 // MS


def duration(pcm: bytes) -> int:
    return round(len(pcm) * 500 / RATE)


def mix(left: bytes, right: bytes) -> bytes:
    samples = np.add(np.frombuffer(left, '<i2'), np.frombuffer(right, '<i2'), dtype=np.int32)
    return samples.clip(-32768, 32767).astype('<i2').tobytes()


@dataclass
class Turn:
    pcm: bytes
    start_ms: int
    end_ms: int
    last_active: float
    continuation: bool = False
    farewell: bool = False


class Duplex:
    def __init__(self, greeting: Reply, send, *, demo=False, vad=None):
        if vad is None:
            silero = SileroVADAnalyzer()
            silero.set_sample_rate(RATE)
            vad = silero.voice_confidence
        self.vad = vad
        self.send = send
        self.replies = SimpleQueue()
        self.audio = bytearray()
        self.recording = demo
        self.transcript = []
        self.latencies = []
        self.interruptions = []
        self.stopped = None
        self.pending = None
        self.farewell_checked = False
        self.pre_roll = deque(maxlen=ONSET + 7)
        self.utterance = bytearray()
        self.active = self.quiet = self.idle = 0
        self.span = 0
        self.number = 0
        self.stream_warnings = 0
        self.play(greeting)

    @property
    def now(self):
        return duration(self.audio)

    @property
    def playing(self):
        return self.cursor < len(self.prompt.pcm)

    def play(self, reply):
        if self.pending and self.recording:
            self.transcript.append({
                "role": "participant", "stage": self.prompt.stage, "text": reply.heard,
                "start_ms": self.pending.start_ms, "end_ms": self.pending.end_ms,
                "interrupted": False,
            })
            if self.pending.farewell:
                # A courtesy is not a new interview answer or a new prompt.
                self.farewell_checked = True
                self.pending = None
                self.idle = 0
                return
            self.latencies.append(dict(
                stage=self.prompt.stage, response=elapsed_ms(self.pending.last_active),
                **reply.timings,
            ))
        self.pending = None
        self.recording |= reply.approved
        self.prompt = reply
        self.number += 1
        self.cursor = 0
        self.pre_roll.clear()
        if self.recording:
            planned = duration(reply.pcm)
            self.transcript.append({
                "role": "agent", "stage": reply.stage, "text": reply.text,
                "start_ms": self.now, "end_ms": self.now + planned,
                "planned_ms": planned, "interrupted": False,
            })

    def finish(self, reason):
        if not self.stopped:
            self.stopped = reason
            self.send(None)

    def interrupt(self):
        discarded = round((len(self.prompt.pcm) - self.cursor) * 500 / RATE)
        self.cursor = len(self.prompt.pcm)  # never enqueue/resume the tail
        self.transcript[-1].update(interrupted=True, end_ms=self.now)
        self.interruptions.append({
            "stage": self.prompt.stage, "speech_start_ms": self.start_ms,
            "cut_ms": self.now, "discarded_ms": discarded,
        })

    def tick(self, incoming: bytes, *, more_input=False) -> bytes:
        """Consume one simultaneous input/output window, committing no future audio."""
        if self.stopped:
            return SILENCE
        voiced = self.vad(incoming) >= 0.45
        # Only playback commits a reply. An onset wins even the first block
        # it could have played. Ignore drafts for superseded endpoints.
        if self.pending and not self.utterance and not voiced and not self.replies.empty():
            turn, reply = self.replies.get_nowait()
            if turn is self.pending:
                self.play(reply)

        during_gate = not self.prompt.approved and (self.playing or self.pending is not None)
        outgoing = self.prompt.pcm[self.cursor:self.cursor + BLOCK].ljust(BLOCK, b'\0')
        self.cursor += BLOCK
        if self.recording:
            self.audio.extend(mix(outgoing, incoming))

        if voiced:
            if not self.active:
                self.early = during_gate or (self.prompt.done and not self.prompt.approved)
            self.active += 1
            self.quiet = self.idle = 0
            self.last_active = monotonic()
            self.end_ms = self.now
        else:
            self.active = 0
            self.quiet += 1
            if not self.playing and not self.pending:
                self.idle += 1

        if self.pending or self.utterance:
            self.span += 1
        if self.utterance:
            self.utterance.extend(incoming)
            # Charge pauses inside the answer, not pre-roll or final silence.
            if self.span - self.quiet > MAX_BLOCKS or self.span > MAX_BLOCKS + ENDPOINT:
                self.finish("utterance too long")
            elif self.quiet >= ENDPOINT and not more_input:
                # Retain a short tail for word endings, not the endpoint delay.
                pcm = bytes(self.utterance[:-(self.quiet - 5) * BLOCK])
                self.pending = Turn(pcm, self.start_ms, self.end_ms, self.last_active,
                                    continuation=self.pending is not None, farewell=self.prompt.done)
                self.utterance.clear()
                self.pre_roll.clear()
                self.idle = 0
                self.send(self.pending)
        else:
            self.pre_roll.append(incoming)
            if self.active == ONSET:
                if not self.pending:
                    self.span = ONSET
                    self.start_ms = self.now - ONSET * MS
                if self.early:
                    self.finish("overlap during disclosure or refusal")
                elif self.farewell_checked:
                    self.finish("unconfirmed farewell")
                elif self.span > MAX_BLOCKS:
                    self.finish("utterance too long")
                elif self.playing:
                    self.interrupt()
                self.utterance.extend(b''.join(self.pre_roll))
            elif self.idle * MS > 30000:
                self.finish("silence timeout")
            elif self.prompt.done and self.idle >= 8 and not more_input and not self.pending:
                self.finish("finished")
        return outgoing
