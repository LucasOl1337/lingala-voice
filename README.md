# Lingala voice interview

A local Python and Pipecat interviewer asks how people think about vaccines. Participants can answer in their own words, skip a question, interrupt a follow-up or stop. The interview stays in Lingala, with limited support for French in the answers.

[Watch the walkthrough](https://github.com/LucasOl1337/lingala-voice/releases/tag/v1.1.0) · [Listen to the sample](sample/call.wav) · [Read the sample record](sample/call.json)

[![Watch the English walkthrough with the Lingala interview and interruption replay](docs/walkthrough.jpg)](https://github.com/LucasOl1337/lingala-voice/releases/tag/v1.1.0)

**Use fictional data only.** This prototype is not a substitute for consent checks by a human. Do not use v1.0.0 to interview people: it could retain an interview after a later age correction or a request to stop. See [what the adversarial tests found](docs/quality.md).

## Browser voice lab

On the [public voice lab](https://lingala.symbiose.si/live.html), **Teste automático** runs a synthetic Lingala interview without a microphone. Neither this test nor **Local** with **Entrevista com regras** requires a code. On the site, **Local** means the app server processes the audio, not your device. For offline use after setup, run the [server on your own computer](docs/live.md#execução-local-sem-nuvem) or use the CLI demo below.

For live AI chat on the site in Lingala, Brazilian Portuguese or English, you can select **Gemini Live** or **ElevenLabs** with **Livre com Gemini** before unlocking access. Starting a conversation requires private access and your permission to send data to third parties each time. Gemini Live in Lingala is experimental: Google does not list Lingala for native live audio, so the continuous mode uses Gemini 4 Live with a Lingala guide (numbers, question words, common misrecognitions) and `ln` voice conditioning. On 20 synthetic Lingala questions it answered 19–20 correctly with about 1.05 s to first audio, versus 16–18 and 1.2 s in v1.2.0. For Lingala with ElevenLabs, Gemini Live receives the microphone audio and Eleven v3 reads only the generated answer. The Portuguese guide at `/` sends known Lingala recordings, not translations of arbitrary speech. See the [browser guide and provider matrix](docs/live.md).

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

The [audio acceptance suite](docs/acceptance.md) runs seven additional cases, including a late age correction and a withdrawal. Its negative cases must not produce call files.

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

The agent continues in Lingala. The recognizer handles some short French phrases, but it does not translate French. In the demo, the participant says *au centre de santé* (at the health center) in a Lingala answer. For voice input, use the longer Lingala phrases below. The right column gives their meaning, not alternative commands.

| Intent | Example in Lingala | Meaning |
| --- | --- | --- |
| Agree to participate | Nandimi kosangana | I agree to take part. |
| Repeat the question | Zongela motuna | Repeat the question. |
| Skip a qualitative question | Toleka motuna oyo | Let’s skip this question. |
| End the interview | Nalingi kokoba te | I don’t want to continue. |

The dialogue can handle some French text, but the Lingala recognizer often mishears short French commands. For example, in a synthetic test it transcribed *Arrêtez* as *amente*. **Use Ctrl+C to stop immediately without relying on recognition.**

An ambiguous answer to either opening check gets one clarification. An unresolved check ends the interview rather than assuming agreement. Interrupting a disclosure also stops the interview without saving.

## Pauses and interruptions

The detector allows a 1.088 s pause before submitting a turn. If you resume a qualitative answer while the next reply is still being prepared, the program drops that draft and combines the continuation with your answer. Once playback starts, speaking cuts it off. This is not full echo cancellation.

Keep each response within 80 seconds, including pauses. Longer answers are recognized in chunks of up to 20 seconds, which can split words. Exceeding the limit stops the interview without saving. If speech overlaps the final goodbye, only a short, clearly recognized courtesy such as *Matondi mingi* allows a completed call to be saved. A withdrawal or an unclear interruption discards it.

## Reading the output

Open `call.wav` and `call.json` together. The WAV mixes both voices, including pauses and any overlap. The JSON uses milliseconds relative to the recording for turn boundaries. The transcript shows the recognizer's hypothesis for the participant and the **planned** text for the interviewer. An `interrupted: true` prompt was not played in full.

| Field | Interpretation |
| --- | --- |
| `status`, `consent`, `eligible` | Outcome and explicit verbal checks. |
| `answers`, `themes` | Recognized answers by question and the topics mentioned. |
| `latency_ms` | Per reply, time spent in `asr`, `dialogue` and `tts`. `response` measures from the last speech-active block to the first output block, including end-of-turn silence and scheduling. |
| `interruptions` | Subtract `speech_start_ms` from `cut_ms` to measure how long the interviewer continued after detected speech began. `discarded_ms` is the unplayed tail. |

These are application timings, not microphone-to-ear measurements. Detection uses 32 ms audio blocks. The timing excludes hardware buffers and cannot tell how long the detector took to recognize the onset of speech.

In the [sample](sample/call.json), the participant starts speaking during the pain follow-up at 62.816 s. Output stops at 62.880 s, **64 ms** later. The remaining 6.468 s of the planned prompt never play. The six measured replies take 1.92 to 2.69 s on this run. These timings are examples, not latency guarantees.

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

The fictional demo retains the opening so you can inspect both consent and age checks. In `mic` and `wav` mode, the saved audio and transcript exclude those checks. The app buffers the call in memory and writes the two files only after a completed, consenting, eligible interview. Refusing, withdrawing or aborting leaves no new call files. The app does not delete WAVs that you supplied. Free speech after the age check may still include a person’s age or other identifying details.

Use fictional answers. A voice recording can identify a person. Local files are not anonymized or encrypted by the application. Do not commit recordings or transcripts from real people.
