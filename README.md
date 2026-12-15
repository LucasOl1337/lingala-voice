# Lingala voice interview

A local Python and Pipecat interviewer asks how people think about vaccines. The participant can answer in their own words, skip a question, speak over the interviewer or stop. The interview stays in Lingala, with limited support for French in the answers.

[Watch the walkthrough](https://github.com/LucasOl1337/lingala-voice/releases/tag/v1.0.0) · [Listen to the sample](sample/call.wav) · [Read the sample record](sample/call.json)

[![Watch the English walkthrough with the Lingala interview and interruption replay](docs/walkthrough.jpg)](https://github.com/LucasOl1337/lingala-voice/releases/tag/v1.0.0)

## Run the demo

Use Linux x86-64 with Docker and at least 6 GiB of available RAM. Allow space for the image and about 3.2 GiB for cached model weights. The demo needs no audio device, GPU or API key. The build and initial download need internet access. The interview itself runs with networking disabled.

```sh
git clone https://github.com/LucasOl1337/lingala-voice.git
cd lingala-voice
mkdir -p models out
docker build -t lingala-voice:local .
docker run --rm --user "$(id -u):$(id -g)" \
  -v "$PWD/models:/models" lingala-voice:local python -m lingala.speech
```

Run a real-time conversation with a synthetic participant. The demo feeds **audio**, not answer text, into the recognizer. The fourth reply starts before the interviewer has finished the follow-up. That overlap is scheduled, but the microphone path's voice detector must actually stop playback.

```sh
docker run --rm --network=none --user "$(id -u):$(id -g)" \
  -v "$PWD/models:/models:ro" -v "$PWD/out:/out" \
  lingala-voice:local python -m lingala demo --out /out
```

Play `out/call.wav` locally and inspect `out/call.json`. Use a fresh output directory for the next run. The program will not overwrite an existing call.

**Just want to check the included recording?** Run `python3 tools/check_demo.py sample` from the repo root with Python 3.11. No model download or Docker setup is required.

## What to listen for

The interviewer explains participation and local recording, asks for verbal consent, then asks **“Osili kokokisa mbula zomi na mwambe?”** (Have you turned 18?). It asks about vaccines only after two separate affirmative answers. Age is self-reported, not verified against an identity document.

The first open question is **“Soki oyoki liloba mangwele, okanisaka nini?”** (What comes to mind when you hear the word vaccines?). Listen for the follow-up. If the participant mentions *pasi* (pain), the interviewer asks what brought that to mind. After the follow-up it asks about trusted information sources, invites a final thought and thanks the participant.

## Verify the run

The unit suite works without speech weights. The second command uses the Python standard library to compare the mixed recording with the fourth participant WAV. It checks that both voices were audible before the cut and that only the participant remained immediately afterwards.

```sh
docker run --rm --network=none lingala-voice:local python -m unittest discover -s tests
python3 tools/check_demo.py out
```

To include the model tests, mount the prepared weights and enable them explicitly:

```sh
docker run --rm --network=none --user "$(id -u):$(id -g)" \
  -e LINGALA_TEST_MODELS=1 -v "$PWD/models:/models:ro" \
  lingala-voice:local python -m unittest discover -s tests -v
```

## Try your own audio

**Live microphone.** Use host Python so you do not need to grant a container access to your sound hardware. Install [uv](https://docs.astral.sh/uv/), PortAudio, libsndfile and libgomp (Debian packages `libportaudio2`, `libsndfile1` and `libgomp1`). Then reuse the weights from the Docker setup:

```sh
uv venv --python 3.11
uv pip install --torch-backend cpu -r requirements.lock
HF_HOME="$PWD/models" .venv/bin/python -m lingala mic --out out-mic
```

Use a quiet room and a headset. The default input and output devices must support 16 kHz mono. There is no acoustic echo cancellation. Let the interviewer finish both opening checks. Try interrupting partway through a follow-up. Press Ctrl+C to abort without saving.

**WAV input.** Prepare one answer per file, in order (16 kHz mono, signed 16-bit PCM). For instance, to test a refusal, put a spoken refusal in `inputs/no.wav` and run:

```sh
mkdir -p out-refusal
docker run --rm --network=none --user "$(id -u):$(id -g)" \
  -v "$PWD/models:/models:ro" -v "$PWD/inputs:/inputs:ro" -v "$PWD/out-refusal:/out" \
  lingala-voice:local python -m lingala wav --out /out /inputs/no.wav
```

For a recognized refusal, expect `Stopped (declined)`, exit status 1 and no call files. Only completed calls return 0. To supply a whole conversation, replace the last argument with the ordered paths to the answers, starting with consent and age.

## Spoken controls

The agent continues in Lingala. The recognizer handles some short French phrases, but it does not translate French. In the demo, the participant says *au centre de santé* (at the health center) in a Lingala answer. These are examples the dialogue understands **if transcribed correctly**:

| Intent | Lingala | French |
| --- | --- | --- |
| Agree to participate | Nandimi | Oui, j’accepte |
| Repeat the question | Zongela | Répétez |
| Skip a qualitative question | Toleka | Je passe |
| End the interview | Nalingi kotika lisolo | Arrêtez |

An ambiguous answer to either opening check gets one clarification. An unresolved check ends the interview rather than assuming agreement. Use Ctrl+C if speech recognition misses a stop request.

## Reading the output

Open `call.wav` and `call.json` together. The WAV mixes both voices, including pauses and any overlap. The JSON uses milliseconds relative to the recording for turn boundaries. The transcript shows the recognizer's hypothesis for the participant and the **planned** text for the interviewer. An `interrupted: true` prompt was not played in full.

| Field | Interpretation |
| --- | --- |
| `status`, `consent`, `eligible` | Outcome and explicit verbal checks. |
| `answers`, `themes` | Recognized answers by question and the topics mentioned. |
| `latency_ms` | Per reply, time spent in `asr`, `dialogue` and `tts`. `response` measures from the last speech-active block to the first output block, including end-of-turn silence and scheduling. |
| `interruptions` | Subtract `speech_start_ms` from `cut_ms` to measure how long the interviewer continued after detected speech began. `discarded_ms` is the unplayed tail. |

These are application timings, not microphone-to-ear measurements. Detection uses 32 ms audio blocks. The timing excludes hardware buffers and cannot tell how long the detector took to recognize the onset of speech.

In the [sample](sample/call.json), the participant starts speaking during the pain follow-up at 60.672 s. Output stops at 60.736 s, **64 ms** later. The remaining 6.601 s of the planned prompt never play. The six measured replies take 1.76 to 2.34 s on this run. These timings are examples, not latency guarantees.

## Why this design

[Pipecat](lingala/pipeline.py) connects the voice recognizer, interview policy and speech synthesizer. The [audio loop](lingala/audio.py) processes 16 kHz mono PCM, using Silero voice activity detection to distinguish speech from silence.

- **Local audio instead of a phone or browser service.** The same interview can run against WAV input on a machine without a sound card. No phone number, web app or hosted speech API is needed.
- **Separate listening from playback.** Waiting for a full transcription before stopping a prompt would talk over the participant. Voice activity can cut playback first. A transcript is needed only to decide what to say next.
- **A small, explicit dialogue policy.** A finite set of prompts makes the consent and eligibility rules testable. Answers are open-ended. The policy selects a probe based on what it heard instead of generating medical explanations or advice. [Read the prompts and branching rules](lingala/dialogue.py).
- **Keep the evidence.** The record keeps the recognizer's words, even when imperfect. A theme is a topic mention, not a judgment about vaccine acceptance. Check it against the transcript and audio before drawing conclusions.

## Speech models

- Recognition: [Lingala w2v-BERT 2.0](https://huggingface.co/keystats/w2v-bert-2.0-lingala) by keystats (Apache 2.0).
- Synthesis: [VITS OpenBible Lingala](https://huggingface.co/multilingual-tts/VITS-OpenBible-Lingala) by multilingual-tts (CC BY-SA 4.0).

See [speech model notes](docs/speech.md) for pinned revisions, recording credits, setup troubleshooting and examples of recognition errors. In particular, the sample transcript contains *ou centre de sante* for the spoken *au centre de santé*.

## Scope and data handling

This is an engineering demonstration with synthetic speech. It does not establish accuracy for native speakers, regional varieties, noisy rooms or sustained French conversation. Recognition errors can affect even a yes/no decision. Before a study, have fluent Lingala speakers review the prompts and recordings, measure false accepts and refusals on representative audio, and arrange ethics review, secure storage and a deletion policy.

The fictional demo retains the opening so you can inspect both consent and age checks. In `mic` and `wav` mode, the saved audio and transcript exclude those checks. The app buffers the call in memory and writes the two files only after a completed, consenting, eligible interview. Refusing, withdrawing or aborting leaves no new call files. The app does not delete WAVs that you supplied.

Use fictional answers. A voice recording can identify a person. Local files are not anonymized or encrypted by the application. Do not commit recordings or transcripts from real people.
