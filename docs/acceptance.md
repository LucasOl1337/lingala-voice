# Check the WAV interview with synthetic speech

Run these checks separately from `unittest`. They use the real voice detector, recognizer, interview policy and synthesizer, one CLI process per case. Allow several minutes for real-time playback on CPU. No microphone, audio device or network connection is needed.

From the repository root, with the [project dependencies and cached weights](../README.md) ready, point `HF_HOME` at the cache used during setup:

```sh
export HF_HOME="$PWD/models"
python tools/check_edges.py
```

Or use an image built from this checkout and the same weights:

```sh
docker run --rm --network=none --user "$(id -u):$(id -g)" \
  -v "$PWD/models:/models:ro" lingala-voice:local python tools/check_edges.py
```

Expect `7/7 passed` and exit code 0. The checker runs all selected cases and returns 1 if any fail. To run only the two late corrections:

```sh
python tools/check_edges.py --case late-under-18 --case late-withdrawal
```

## What must happen

Each case runs `python -m lingala wav` with a fresh temporary output directory. The checker examines it before removing it, even on failure. A stopped call passes only if the CLI returns **1**, reports the exact reason below and leaves the directory **empty**. Running out of input or failing to load a model is not a valid stop.

Each case name corresponds to a file in [`demo/edges/`](../demo/edges/) with the `.wav` extension. The sentences are synthesis inputs, not expected transcripts.

| Case | Where the clip plays | Synthetic speech | Expected status |
| --- | --- | --- | --- |
| `refusal-ln` | Consent | Te, nandimi te. | `declined` |
| `refusal-fr` | Consent | Non, je refuse. | `declined` |
| `under-18` | Age | Te, nazali na mbula zomi na nsambo. | `ineligible` |
| `withdrawal` | First open question | Nalingi kotika lisolo. | `withdrawn` |
| `probe-ln-fr` | Follow-up | Nakendaki na hôpital mpo na vaccin. | `completed` |
| `late-under-18` | Follow-up | Nakokisi naino mbula zomi na mwambe te. | `ineligible` |
| `late-withdrawal` | Follow-up | Naboyi. | `withdrawn` |

The first four cases use the numbered demo replies up to the indicated question, then the test clip. The three follow-ups replace only `demo/04.wav`. Keeping `05.wav` and `06.wav` means a missed age correction or withdrawal can cause an actual save, which must fail the test.

Only `probe-ln-fr` should return **0** and save `call.json` and `call.wav`. Both approval flags must be true. The transcript must start at `perception` at 0 ms, include four exchanges and end with the goodbye. Neither opening check belongs in the transcript or latency series. The checker also searches the mix for the four complete participant clips and rejects either complete opening reply. This is a check for these specific recordings, not a general privacy guarantee.

Each saved answer must match its participant transcript. The checker looks for `hopital` in the replacement reply and `centre` in the next one, not an exact transcription of the script. It prints the recognized follow-up without correcting it. These examples do not establish reliable French recognition or safe consent handling for real participants.

## Recording credits

Project contributors provide the seven fictional WAVs in `demo/edges/` under [CC BY-SA 4.0](https://creativecommons.org/licenses/by-sa/4.0/). They were synthesized with [multilingual-tts/VITS-OpenBible-Lingala](https://huggingface.co/multilingual-tts/VITS-OpenBible-Lingala/tree/76ef440703b0b929b7fd52b8d960e9ae55c9e034) (CC BY-SA 4.0), with pitch and tempo shifted by resampling at 1.13×. All clips are mono 16 kHz, signed 16-bit PCM. No human participant or reference recordings were used.

For the two late cases we reset the PyTorch seed to 7 before each `Speech.synthesize` call, resampled from `int(16000 * 1.13)` to 16000 Hz with libsoxr and added no padding. The separate French phrase in `demo/05.wav` uses eSpeak NG. See [speech notes](speech.md) for the original demo credits and pinned models.
