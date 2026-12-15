"""Check a synthetic demo capture against its audio, without loading the bot."""

import argparse
import json
import math
from pathlib import Path
import re
import struct
import wave


STAGES = ("consent", "age", "perception", "probe", "information", "closing")
BYTES_PER_MS = 32  # 16 kHz mono, 16-bit PCM


def require(condition, message):
    if not condition:
        raise ValueError(message)


def read_pcm(path):
    with wave.open(str(path), "rb") as wav:
        require(wav.getparams()[:3] == (1, 2, 16000), f"unexpected WAV format: {path}")
        pcm = wav.readframes(wav.getnframes())
        require(len(pcm) == 2 * wav.getnframes(), f"truncated WAV: {path}")
        return pcm


def check_cut(pcm, reference, start, cut, resume):
    # Find the participant by audio, not the scheduled playback time. From
    # the cut to the next prompt we expect ONLY their PCM, then silence.
    after = pcm[cut * BYTES_PER_MS:resume * BYTES_PER_MS]
    anchor = after[:500 * BYTES_PER_MS]
    offset = reference.find(anchor)
    require(any(anchor) and 64 * BYTES_PER_MS <= offset < (cut - start) * BYTES_PER_MS
            and offset % (32 * BYTES_PER_MS) == 0,
            "cannot align participant audio at the cut")
    require(after == reference[offset:].ljust(len(after), b"\0"),
            "unexpected audio after the cut (agent tail or truncated participant)")
    # A long TTS pause can also be 'interrupted'. Require both the participant
    # and the residual (mix minus participant) in the 64 ms VAD onset window.
    size = 64 * BYTES_PER_MS
    mixed = struct.unpack("<1024h", pcm[cut * BYTES_PER_MS - size:cut * BYTES_PER_MS])
    voice = struct.unpack("<1024h", reference[offset - size:offset])
    floor = len(voice) * 100**2  # RMS > 100 in signed 16-bit samples
    require(sum(v * v for v in voice) > floor, "silent participant at onset")
    require(sum((m - v)**2 for m, v in zip(mixed, voice)) > floor,
            "silent agent during the claimed overlap")


def check(directory):
    call = json.loads((directory / "call.json").read_text(encoding="utf-8"))
    require(call["status"] == "completed" and call["consent"] is True and call["eligible"] is True,
            "missing completed interview, consent or 18+ confirmation")
    pcm = read_pcm(directory / "call.wav")
    duration = len(pcm) / BYTES_PER_MS
    require(call["mode"] == "demo" and call["duration_ms"] == duration, "wrong mode or WAV duration")
    turns, latencies = call["transcript"], call["latency_ms"]
    require(len(turns) == 13 and len(latencies) == 6, "expected six demo exchanges and a goodbye")
    require(turns[0]["start_ms"] == 0 and 0 <= duration - turns[-1]["end_ms"] < 1000,
            "transcript does not span the WAV")
    require(set(call["answers"]) == set(STAGES[2:]), "expected four qualitative answers")
    require(len(call["interruptions"]) == 1, "expected one interruption")
    event = call["interruptions"][0]
    cut, discarded = event["cut_ms"], event["discarded_ms"]
    require(event["stage"] == "probe" and discarded > 0, "expected one discarded probe tail")

    for i, turn in enumerate(turns):
        role = ("agent", "participant")[i % 2]
        stage = (STAGES + ("done",))[i // 2]
        start, end = turn["start_ms"], turn["end_ms"]
        require(turn["role"] == role and turn["stage"] == stage and turn["text"].strip(),
                f"missing {role} turn for {stage}")
        require(0 <= start < end <= duration and (i in (0, 7) or start >= turns[i - 1]["end_ms"]),
                f"invalid timestamps at {stage}/{role}")
        require(any(pcm[start * BYTES_PER_MS:end * BYTES_PER_MS]), f"silent {stage}/{role}")
        require(turn["interrupted"] is (i == 6), f"wrong interruption flag at {stage}/{role}")
        if role == "agent":
            tail = discarded if i == 6 else 0
            require(abs(turn["planned_ms"] - (end - start + tail)) <= 1, f"wrong tail at {stage}")
            continue

        timing = latencies[i // 2]
        values = [timing[k] for k in ("asr", "dialogue", "tts", "response")]
        valid = all(type(v) in (float, int) and math.isfinite(v) and v >= 0 for v in values)
        require(timing["stage"] == stage and valid, f"invalid latency at {stage}")
        # Monotonic-clock measurements may differ slightly from the WAV clock.
        gap = turns[i + 1]["start_ms"] - end
        require(0 < sum(values[:3]) <= timing["response"] + 1 and abs(gap - timing["response"]) < 500,
                f"response latency inconsistent with audio at {stage}")
        if stage in STAGES[2:]:
            require(call["answers"][stage].split() == turn["text"].split(), f"unmatched {stage} answer")

    probe, reply = turns[6:8]
    require(all(re.search(r"\bpasi\b", t["text"], re.I) for t in turns[5:7]) and "?" in probe["text"],
            "no evidence of the pain follow-up in the preceding answer and probe")
    require(probe["start_ms"] < event["speech_start_ms"] == reply["start_ms"] and
            reply["start_ms"] + 64 == cut == probe["end_ms"] < reply["end_ms"],
            "probe was not cut two 32 ms blocks into the participant's turn")
    reference = read_pcm(Path(__file__).resolve().parents[1] / "demo" / "04.wav")
    check_cut(pcm, reference, probe["start_ms"], cut, turns[8]["start_ms"])
    print(f"PASS: {duration / 1000:.2f}s, 4 answers, 6 latencies. Probe cut at {cut} ms, "
          f"{discarded} ms discarded. Post-cut audio matches participant only.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path, help="directory containing call.json and call.wav")
    try:
        check(parser.parse_args().directory)
    except (OSError, EOFError, wave.Error, KeyError, TypeError, ValueError, AttributeError) as error:
        raise SystemExit(f"Invalid demo: {error}") from None
