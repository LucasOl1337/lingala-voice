# Local Lingala speech

`Speech()` eagerly loads both checkpoints on CPU. Its synchronous `synthesize(text)` and `transcribe(pcm)` exchange **headerless mono 16 kHz signed 16-bit little-endian PCM**. The caller, not the recognizer, handles WAV headers and turn boundaries. Recognition works on a whole utterance after endpointing, not on each streaming audio chunk.

## Setup and offline test

The Docker setup uses `/models` as `HF_HOME`. For a standalone speech check on Linux x86-64 with Python 3.11, `uv`, `libgomp1` and `libsndfile1`:

```sh
uv venv --python 3.11
uv pip install --torch-backend cpu -r requirements-speech.txt
export HF_HOME="$PWD/models"
.venv/bin/python -m lingala.speech
HF_HUB_OFFLINE=1 LINGALA_TEST_MODELS=1 .venv/bin/python -m unittest discover -s tests -p test_speech.py -v
```

Only setup requires Internet access. The module downloads specific files from the public revisions below, without a token. The model cache takes about 3.2 GiB on disk, separate from Python packages. Keep the **whole** cache including relative symlinks. You can mount it read-only for inference. If `LocalEntryNotFoundError` appears, check that the same `HF_HOME` was used during setup and that setup finished. In a non-root container, give Numba a writable `NUMBA_CACHE_DIR` separate from the models. Plan for at least 6 GiB of RAM for a single process. A test of the speech and interview modules, including retranscription of the full introduction, peaked around 4.3 GiB RSS on one Linux host.

## Models and attribution

- **ASR:** [keystats/w2v-bert-2.0-lingala](https://huggingface.co/keystats/w2v-bert-2.0-lingala/tree/481d7dbdcc62dd0cbc238fb1641e801745879484), [Apache-2.0](https://www.apache.org/licenses/LICENSE-2.0) per model card. Lingala fine-tune of [Meta W2V-BERT 2.0](https://huggingface.co/facebook/w2v-bert-2.0) with a character-level CTC head. The checkpoint's processor settings drive a SeamlessM4T feature extractor. The decoder takes the most likely token per frame, collapses repeats and removes blanks. There is no answer list, prompt text, file identifier, or language-specific transcript repair in this path.
- **TTS:** [multilingual-tts/VITS-OpenBible-Lingala](https://huggingface.co/multilingual-tts/VITS-OpenBible-Lingala/tree/76ef440703b0b929b7fd52b8d960e9ae55c9e034), [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/) per model card. The implementation loads the generator with PyTorch's `weights_only=True`, omits the training discriminator and does not request a speaker reference. The checkpoint lacks a speaker embedding despite a training-time speaker file path. We synthesize sentence by sentence, normalize tonal marks and `ɛ/ɔ` to the model's alphabet, and resample 22,050 Hz to 16,000 Hz with libsoxr. Use spelled-out numbers. This voice is intended for Lingala prompts, not for French narration.

No model weights are in Git. The six WAVs in `demo/` are original fictional responses synthesized with the VITS model above, trimmed and resampled at 1.13 times the interviewer's rate to vary pitch and tempo. The French phrase in `05.wav` was synthesized separately with [eSpeak NG](https://github.com/espeak-ng/espeak-ng) 1.52.0 (`fr-fr`, speed 145, pitch 56) and joined to the Lingala audio before recognition. eSpeak is not needed at runtime. The project contributors provide these demo WAVs under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). No participant recordings or reference voices were used as inputs.

## What the checks establish

The model tests run on actual PCM. They check a new sentence about buying fish at the market, a refusal (`Te, nandimi te.`), and the distinct demo voice including a French phrase. The tests check selected words **after** recognition, not exact sentences. Without `LINGALA_TEST_MODELS=1` the suite still checks the demo WAV format without downloading weights.

An example mixed utterance, `Natyelaka monganga motema au centre de santé`, produced `nateyelaka monganga motema au centre de sante` with 200 ms leading and 480 ms trailing silence. Without padding it produced `nateyelaka monganga motema ocentre de santer`. In a Docker demo with live endpointing it produced `nateyelaka monganga motema ou centre de sante`. Acoustic boundaries can change spacing or spelling. Short French insertions can work with the Lingala model, but a full French response or even an isolated `te` can be misheard. There is no separate French decoder. Keep the raw hypotheses and review the audio where consent allows.

These are controlled synthetic checks, not a field accuracy study. Tempo and pitch variation are not a substitute for evaluating diverse speakers. Before any real interviews, use qualified Lingala reviewers and independently validate prompts, consent and withdrawal handling, dialects, background noise and the privacy protocol. Do not rely on ASR alone for informed consent.
