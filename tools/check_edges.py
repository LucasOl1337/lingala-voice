"""Run synthetic acceptance cases through the offline, real-time WAV CLI."""

import argparse
import json
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import wave

from check_demo import read_pcm, require


ROOT = Path(__file__).resolve().parents[1]
DEMO = ROOT / "demo"
EDGES = DEMO / "edges"
GATES = (DEMO / "01.wav", DEMO / "02.wav")
STAGES = ("perception", "probe", "information", "closing")


def with_probe(name):
    # Keep both subsequent replies: ignoring a late stop would allow a full save.
    return (*GATES, DEMO / "03.wav", EDGES / name, DEMO / "05.wav", DEMO / "06.wav")


CASES = {
    "refusal-ln": ("declined", (EDGES / "refusal-ln.wav",)),
    "refusal-fr": ("declined", (EDGES / "refusal-fr.wav",)),
    "under-18": ("ineligible", (GATES[0], EDGES / "under-18.wav")),
    "withdrawal": ("withdrawn", (*GATES, EDGES / "withdrawal.wav")),
    "probe-ln-fr": ("completed", with_probe("probe-ln-fr.wav")),
    "late-under-18": ("ineligible", with_probe("late-under-18.wav")),
    "late-withdrawal": ("withdrawn", with_probe("late-withdrawal.wav")),
}


def check_completed(out, files):
    call = json.loads((out / "call.json").read_text(encoding="utf-8"))
    require(call["mode"] == "wav" and call["status"] == "completed" and
            call["consent"] is True and call["eligible"] is True, "missing approved WAV call")
    turns = call["transcript"]
    expected = [(stage, role) for stage in STAGES for role in ("agent", "participant")]
    require([(t["stage"], t["role"]) for t in turns] == expected + [("done", "agent")] and
            turns[0]["start_ms"] == 0, "expected only post-gate turns from time zero")
    require(tuple(t["stage"] for t in call["latency_ms"]) == STAGES, "wrong latency stages")
    answers = call["answers"]
    require(set(answers) == set(STAGES), "expected four qualitative answers")
    for turn in turns[1::2]:
        stage = turn["stage"]
        require(turn["text"].strip() and answers[stage] == turn["text"], f"wrong {stage} answer")
    for stage, word in (("probe", "hopital"), ("information", "centre")):
        require(word in answers[stage].casefold().split(), f"missing {word!r} in {stage} ASR")

    # Unlike demo mode, the WAV inputs do not overlap prompt playback.
    audio = read_pcm(out / "call.wav")
    for path in files:
        require((read_pcm(path) in audio) == (path not in GATES), f"wrong saved audio: {path.name}")
    return f"probe ASR: {answers['probe']!r}"


def check_case(status, files):
    with TemporaryDirectory(prefix="lingala-edges-") as directory:
        out = Path(directory)
        result = subprocess.run(
            [sys.executable, "-m", "lingala", "wav", "--out", out, *files],
            cwd=ROOT, capture_output=True, text=True, timeout=300,
        )
        if status == "completed" and result.returncode == 0:
            return check_completed(out, files)
        saved = sorted(p.name for p in out.iterdir())
        if (status != "completed" and result.returncode == 1 and not saved and
                f"Stopped ({status}). No call files saved." in result.stdout.splitlines()):
            return "exit 1, output empty"
        raise ValueError(f"exit {result.returncode}, output {saved}\n"
                         f"{result.stdout.strip()}\n{result.stderr.strip()}".strip())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case", choices=CASES, action="append", help="run only this case (repeatable)")
    cases = parser.parse_args().case or CASES
    failed = 0
    for name in cases:
        status, files = CASES[name]
        print(f"{name} (expect {status}): ", end="", flush=True)
        try:
            detail = check_case(status, files)
        except (OSError, EOFError, wave.Error, KeyError, TypeError, ValueError, AttributeError,
                subprocess.TimeoutExpired) as error:
            failed += 1
            print(f"FAIL: {error}", flush=True)
        else:
            print(f"PASS: {detail}", flush=True)
    print(f"{len(cases) - failed}/{len(cases)} passed", flush=True)
    return int(failed != 0)


if __name__ == "__main__":
    sys.exit(main())
