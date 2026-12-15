"""Local audio transports and session lifetime. Only save completed calls."""

import asyncio
import json
import re
import wave
from contextlib import asynccontextmanager
from copy import deepcopy
from pathlib import Path
from time import monotonic

import numpy as np

from .audio import BLOCK, ENDPOINT, MAX_SECONDS, MS, SAMPLES, SILENCE, Duplex
from .dialogue import Interview
from .pipeline import RATE, Reply, approved, voice_pipeline


def courtesy(text):
    # Positive, whole-utterance check only. A question, a correction, an
    # empty hypothesis or extra words after a thank-you are not clearance.
    words = ' '.join(text.casefold().split())
    return re.fullmatch(r'(?:matondi(?: mingi)?|merci(?: beaucoup)?|tikala malamu|au revoir)[.!]?',
                        words) is not None


def read_pcm(path: Path) -> bytes:
    with wave.open(str(path), 'rb') as f:
        if (f.getnchannels(), f.getsampwidth(), f.getframerate()) != (1, 2, RATE):
            raise ValueError(f"Expected mono 16-bit PCM at {RATE} Hz: {path}")
        if not 0 < f.getnframes() <= MAX_SECONDS * RATE:
            raise ValueError(f"Expected nonempty WAV up to {MAX_SECONDS}s: {path}")
        data = f.readframes(f.getnframes())
        if len(data) != 2 * f.getnframes():
            raise ValueError(f"Truncated WAV: {path}")
        return data


def overlap_start(prompt: bytes) -> int:
    """Choose a voiced stretch near mid-prompt for the synthetic speaker's cue."""
    blocks = len(prompt) // BLOCK
    samples = np.frombuffer(prompt[:blocks * BLOCK], '<i2').reshape(blocks, SAMPLES)
    energy = np.mean(samples.astype(float) ** 2, axis=1)
    # Prefer sustained audio over a peak just before a pause. Only the demo
    # source uses this cue. VAD on the input stream alone stops playback.
    return max(range(blocks // 3, 2 * blocks // 3),
               key=lambda i: energy[i:i + 8].min(), default=0)


async def play_files(device, files, demo):
    """Clock the virtual duplex device in real time, including inference gaps."""
    start = monotonic()
    n = number = 0
    while not device.stopped:
        incoming = SILENCE
        more = False
        extra = (device.prompt.done and device.prompt.approved and not device.farewell_checked
                 and device.number <= len(files))
        if extra and device.number < len(files):
            device.finish('unexpected extra input')
            return
        if (not device.prompt.done or extra) and not device.pending:
            if device.number != number:
                number = device.number
                if number > len(files):
                    device.finish("out of input")
                    return
                data = files[number - 1]
                prompt_blocks = (len(device.prompt.pcm) + BLOCK - 1) // BLOCK
                # The demo participant talks early. No signal to stop the agent.
                begin = overlap_start(device.prompt.pcm) if demo and number == 4 else prompt_blocks + 10
                offset = -begin
            i = offset * BLOCK
            if 0 <= i < len(data):
                incoming = data[i:i + BLOCK].ljust(BLOCK, b'\0')
                more = i + BLOCK < len(data)
            elif i > len(data) + ENDPOINT * BLOCK and not device.utterance:
                device.finish("no speech detected")
                return
            if extra and not device.utterance:
                # Do not finish before the last supplied file has been heard,
                # even if it starts with silence or contains no speech at all.
                more = True
            offset += 1
        device.tick(incoming, more_input=more)
        n += 1
        await asyncio.sleep(max(0, start + n * MS / 1000 - monotonic()))


@asynccontextmanager
async def transport(device, files, demo):
    if files is not None:
        async with asyncio.TaskGroup() as group:
            group.create_task(play_files(device, files, demo))
            yield
    else:
        import sounddevice as sd

        def callback(indata, outdata, frames, timing, status):
            try:
                if status:
                    device.stream_warnings += 1
                outdata[:] = device.tick(bytes(indata))
            except Exception as exc:
                device.finish("audio callback failed")
                raise sd.CallbackAbort from exc

        with sd.RawStream(samplerate=RATE, channels=1, dtype='int16', blocksize=SAMPLES,
                          latency='low', callback=callback):
            yield


def check_output(out: Path):
    if any((out / name).exists() for name in ("call.json", "call.wav")):
        raise FileExistsError("Choose a new --out directory, call files already exist")


def save(out, device, result, mode):
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    record = dict(result, mode=mode, duration_ms=device.now,
                  stream_warnings=device.stream_warnings,
                  transcript=device.transcript, latency_ms=device.latencies,
                  interruptions=device.interruptions)
    with (out / 'call.wav').open('xb') as raw, wave.open(raw, 'wb') as f:
        f.setparams((1, 2, RATE, 0, 'NONE', 'not compressed'))
        f.writeframes(device.audio)
    with (out / 'call.json').open('x', encoding='utf-8') as f:
        json.dump(record, f, ensure_ascii=False, indent=2)
        f.write('\n')
    print(f"Saved {out}/call.wav and {out}/call.json ({device.now / 1000:.2f}s)")


async def call(speech, mode: str, files: list[bytes] | None, out: Path) -> bool:
    interview = Interview()
    demo = mode == 'demo'
    loop = asyncio.get_running_loop()
    turns = asyncio.Queue()

    def send(turn):
        loop.call_soon_threadsafe(turns.put_nowait, turn)

    async with voice_pipeline(speech) as ask:
        greeting = await ask(interview)
        device = Duplex(greeting, send, demo=demo)
        print('Starting local duplex audio at 16 kHz.', flush=True)
        if demo:
            print('Agent:', greeting.text, flush=True)
        async with transport(device, files, demo):
            while True:
                # Allow up to 30 s of prompt, 30 s of silence and endpointing
                # without shortening the longest permitted response.
                async with asyncio.timeout(MAX_SECONDS + 65):
                    turn = await turns.get()
                if turn is None:
                    break
                if turn.farewell:
                    # No new dialogue decision or TTS after the goodbye. Do
                    # not treat a long or fragmented statement as a courtesy.
                    if turn.continuation or len(turn.pcm) > 6 * RATE * 2:
                        device.finish('unconfirmed farewell')
                        break
                    async with asyncio.timeout(90):
                        text = await asyncio.to_thread(speech.transcribe, turn.pcm)
                    if not courtesy(text):
                        device.finish('unconfirmed farewell')
                        break
                    device.replies.put((turn, Reply('', 'done', True, True, heard=text)))
                    continue
                if demo and not turn.continuation and device.transcript[-1]['interrupted']:
                    event = device.interruptions[-1]
                    print(f"Barge-in at {event['cut_ms']} ms: discarded {event['discarded_ms']} ms of playback.", flush=True)
                # Only a new prompt means the previous draft actually played.
                # Re-evaluate continuations from the same question, transcribing
                # only new audio. Never undo a refusal or lose an unknown part.
                if turn.continuation:
                    if (reply.done and not reply.approved) or not any(c.isalnum() for c in reply.heard):
                        device.finish('unconfirmed continuation')
                        break
                    prefix = reply.heard
                else:
                    question = interview
                    prefix = None
                interview = deepcopy(question)
                reply = await ask(interview, turn.pcm, prefix=prefix)
                if reply.unsafe:
                    device.finish('unconfirmed fragment')
                    break
                if demo:
                    print('Participant (ASR):', reply.heard, flush=True)
                    print('Agent:', reply.text, flush=True)
                device.replies.put((turn, reply))

    result = interview.result()
    if device.stopped != 'finished' or result['status'] != 'completed' or not approved(result):
        reason = result['status'] if device.stopped == 'finished' else device.stopped
        print(f"Stopped ({reason}). No call files saved.")
        return False
    save(out, device, result, mode)
    return True
