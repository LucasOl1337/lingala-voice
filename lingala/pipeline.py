"""One in-flight turn per call. The audio clock never waits for inference."""

import asyncio
from contextlib import asynccontextmanager
from copy import deepcopy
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

def unsafe_fragment(interview, text):
    """A refusal or undecoded fragment must not disappear when joining text."""
    if not any(c.isalnum() for c in text):
        return True
    check = deepcopy(interview)
    check.respond(text)
    return check.done and not approved(check.result())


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
    unsafe: bool = False


def approved(result: dict) -> bool:
    return result["consent"] is True and result["eligible"] is True


def elapsed_ms(start: float) -> float:
    return round((monotonic() - start) * 1000, 2)


class Recognize(FrameProcessor):
    def __init__(self, speech):
        super().__init__()
        self.speech = speech

    def transcribe(self, pcm):
        return [self.speech.transcribe(chunk) for chunk in segments(pcm)]

    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, InputAudioRawFrame):
            start = monotonic()
            parts = await asyncio.to_thread(self.transcribe, frame.audio)
            metadata = frame.metadata
            frame = TranscriptionFrame(" ".join(parts), "participant", "", finalized=True)
            frame.metadata.update(metadata, asr=elapsed_ms(start), parts=parts)
        await self.push_frame(frame, direction)


class Interviewer(FrameProcessor):
    async def process_frame(self, frame, direction):
        await super().process_frame(frame, direction)
        if isinstance(frame, (TranscriptionFrame, OpenInterview)):
            start = monotonic()
            interview = frame.metadata['interview']
            unsafe = False
            if isinstance(frame, TranscriptionFrame):
                prefix = frame.metadata['prefix']
                parts = frame.metadata['parts']
                if prefix is not None or len(parts) > 1:
                    unsafe = any(unsafe_fragment(interview, part) for part in parts)
                heard = frame.text if prefix is None else f'{prefix} {frame.text}'
                text = interview.respond(heard)
                timings = {"asr": frame.metadata["asr"], "dialogue": elapsed_ms(start)}
            else:
                text = interview.start()
                heard, timings = "", {}
            frame = TextFrame(text)
            frame.metadata["reply"] = Reply(
                text, interview.stage, interview.done, approved(interview.result()),
                heard=heard, timings=timings, unsafe=unsafe,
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
async def voice_pipeline(speech):
    output = asyncio.Queue()
    pipeline = Pipeline([
        Recognize(speech), Interviewer(), Synthesize(speech), Playback(output),
    ])
    worker = PipelineWorker(
        pipeline, params=PipelineParams(audio_in_sample_rate=RATE, audio_out_sample_rate=RATE),
        enable_rtvi=False, enable_turn_tracking=False, idle_timeout_secs=None,
    )

    @worker.event_handler("on_pipeline_error")
    async def on_error(worker, frame):
        output.put_nowait(None)

    async def ask(interview, pcm: bytes | None = None, *, prefix=None) -> Reply:
        frame = OpenInterview() if pcm is None else InputAudioRawFrame(pcm, RATE, 1)
        frame.metadata.update(interview=interview, prefix=prefix)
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
