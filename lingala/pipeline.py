"""One in-flight turn per call. The audio clock never waits for inference."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from time import monotonic

import numpy as np
from pipecat.frames.frames import (
    DataFrame,
    InputAudioRawFrame,
    TextFrame,
    TranscriptionFrame,
    TTSAudioRawFrame,
)
from pipecat.pipeline.pipeline import Pipeline
from pipecat.pipeline.worker import PipelineParams, PipelineWorker
from pipecat.processors.frame_processor import FrameProcessor
from pipecat.workers.runner import WorkerRunner

RATE = 16000
ASR_SECONDS = 20  # bound the quadratic attention cost of a single forward pass

def segments(pcm: bytes):
    """Split only long answers. Prefer a pause over a cut through a word."""
    limit = ASR_SECONDS * RATE * 2
    while len(pcm) > limit:
        # Cut near the quietest 100 ms in the last quarter. This leaves
        # at least 15 s per full chunk. Never discard or repeat samples.
        window = RATE // 10
        begin = limit * 3 // 4
        samples = np.frombuffer(pcm[begin:limit], '<i2').reshape(-1, window)
        energy = np.mean(samples.astype(float) ** 2, axis=1)
        cut = begin + (2 * int(energy.argmin()) + 1) * window
        yield pcm[:cut]
        pcm = pcm[cut:]
    yield pcm

def recognize(speech, pcm):
    parts = [speech.transcribe(chunk) for chunk in segments(pcm)]
    # Never interpret a partial gate or answer as a complete statement.
    if any(not any(c.isalnum() for c in part) for part in parts):
        return ""
    return " ".join(parts)


class OpenInterview(DataFrame):
    """Request the greeting without inventing a participant turn."""


@dataclass
class Reply:
    text: str
    stage: str
    done: bool
    approved: bool
    pcm: bytes = b""
    heard: str = ""
    timings: dict = field(default_factory=dict)


def approved(result: dict) -> bool:
    return result["consent"] is True and result["eligible"] is True


def elapsed_ms(start: float) -> float:
    return round((monotonic() - start) * 1000, 2)


class Recognize(FrameProcessor):
    def __init__(self, speech):
        super().__init__()
        self.speech = speech

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            start = monotonic()
            text = await asyncio.to_thread(recognize, self.speech, frame.audio)
            frame = TranscriptionFrame(text, "participant", "", finalized=True)
            frame.metadata["asr"] = elapsed_ms(start)
        await self.push_frame(frame, direction)


class Interviewer(FrameProcessor):
    def __init__(self, interview):
        super().__init__()
        self.interview = interview

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, (TranscriptionFrame, OpenInterview)):
            start = monotonic()
            if isinstance(frame, TranscriptionFrame):
                text = self.interview.respond(frame.text)
                heard = frame.text
                timings = {"asr": frame.metadata["asr"], "dialogue": elapsed_ms(start)}
            else:
                text = self.interview.start()
                heard, timings = "", {}
            frame = TextFrame(text)
            frame.metadata["reply"] = Reply(
                text, self.interview.stage, self.interview.done,
                approved(self.interview.result()), heard=heard, timings=timings,
            )
        await self.push_frame(frame, direction)


class Synthesize(FrameProcessor):
    def __init__(self, speech):
        super().__init__()
        self.speech = speech

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TextFrame):
            reply = frame.metadata["reply"]
            start = monotonic()
            pcm = await asyncio.to_thread(self.speech.synthesize, frame.text)
            reply.timings["tts"] = elapsed_ms(start)
            if not pcm or len(pcm) % 2:
                raise ValueError("TTS returned invalid PCM")
            frame = TTSAudioRawFrame(pcm, RATE, 1)
            frame.metadata["reply"] = reply
        await self.push_frame(frame, direction)


class Playback(FrameProcessor):
    def __init__(self, output):
        super().__init__()
        self.output = output

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, TTSAudioRawFrame):
            reply = frame.metadata["reply"]
            reply.pcm = frame.audio
            self.output.put_nowait(reply)
        else:
            await self.push_frame(frame, direction)


@asynccontextmanager
async def voice_pipeline(speech, interview):
    output = asyncio.Queue()
    pipeline = Pipeline([
        Recognize(speech), Interviewer(interview), Synthesize(speech), Playback(output),
    ])
    worker = PipelineWorker(
        pipeline, params=PipelineParams(audio_in_sample_rate=RATE, audio_out_sample_rate=RATE),
        enable_rtvi=False, enable_turn_tracking=False, idle_timeout_secs=None,
    )

    @worker.event_handler("on_pipeline_error")
    async def on_error(worker, frame):
        output.put_nowait(None)

    async def ask(pcm: bytes | None = None) -> Reply:
        frame = OpenInterview() if pcm is None else InputAudioRawFrame(pcm, RATE, 1)
        await worker.queue_frame(frame)
        async with asyncio.timeout(90):
            reply = await output.get()
        if reply is None:
            raise RuntimeError("Local speech pipeline failed")
        return reply

    runner = WorkerRunner(handle_sigint=False)
    await runner.add_workers(worker)
    task = asyncio.create_task(runner.run())
    try:
        yield ask
    finally:
        await worker.stop_when_done()
        await task
