"""Local Lingala speech. Run `python -m lingala.speech` once to cache weights."""

import json
import re
import unicodedata
from pathlib import Path

import numpy as np
import soxr
import torch
from huggingface_hub import hf_hub_download
from transformers import (
    SeamlessM4TFeatureExtractor,
    Wav2Vec2BertForCTC,
    Wav2Vec2CTCTokenizer,
)
from TTS.config import load_config
from TTS.tts.models.vits import Vits

RATE = 16_000
ASR = "keystats/w2v-bert-2.0-lingala"
TTS = "multilingual-tts/VITS-OpenBible-Lingala"
MODELS = {
    ASR: (
        "481d7dbdcc62dd0cbc238fb1641e801745879484",
        ("config.json", "processor_config.json", "vocab.json", "tokenizer_config.json",
         "added_tokens.json", "model.safetensors"),
    ),
    TTS: (
        "76ef440703b0b929b7fd52b8d960e9ae55c9e034",
        ("config.json", "model_last.pth"),
    ),
}


def _snapshot(repo: str, *, download: bool = False) -> Path:
    revision, files = MODELS[repo]
    for name in files:
        path = hf_hub_download(repo, name, revision=revision, token=False,
                               local_files_only=not download)
    return Path(path).parent


def _load_vits(folder: Path) -> Vits:
    config = load_config(str(folder / "config.json"))
    # This checkpoint has no speaker embedding, despite a training-time path.
    config.model_args.speakers_file = config.speakers_file = None
    config.model_args.init_discriminator = False
    model = Vits(config)
    state = torch.load(folder / "model_last.pth", map_location="cpu", mmap=True,
                       weights_only=True)["model"]
    model.load_state_dict({k: v for k, v in state.items() if not k.startswith("disc.")})
    model.inference_noise_scale_dp = 0.4
    return model.eval()


def _spoken_text(text: str) -> str:
    # The VITS alphabet has neither tonal marks nor open e/o.
    text = text.lower().translate(str.maketrans({"ɛ": "e", "ɔ": "o", "’": "'", "œ": "oe"}))
    text = unicodedata.normalize("NFD", text)
    return " ".join("".join(c for c in text if not unicodedata.combining(c)).split())


class Speech:
    """Synchronous, offline, mono 16 kHz signed little-endian PCM in and out."""

    def __init__(self):
        # Large CPU thread pools are costly for short utterances.
        torch.set_num_threads(min(4, torch.get_num_threads()))
        folder = _snapshot(ASR)
        # The checkpoint stores feature settings in the Transformers 5 format.
        processor = json.loads((folder / "processor_config.json").read_text())
        self._features = SeamlessM4TFeatureExtractor(**processor["feature_extractor"])
        self._tokenizer = Wav2Vec2CTCTokenizer.from_pretrained(folder, local_files_only=True)
        self._asr = Wav2Vec2BertForCTC.from_pretrained(
            folder, local_files_only=True, use_safetensors=True
        ).eval()
        self._tts = _load_vits(_snapshot(TTS))

    @torch.inference_mode()
    def transcribe(self, pcm: bytes) -> str:
        samples = np.frombuffer(pcm, dtype="<i2")
        if samples.size < RATE // 10 or not samples.any():
            return ""
        audio = samples.astype(np.float32) / 32768
        features = self._features(audio, sampling_rate=RATE, return_tensors="pt")
        tokens = self._asr(**features).logits[0].argmax(dim=-1)
        return self._tokenizer.decode(tokens).strip()

    @torch.inference_mode()
    def synthesize(self, text: str) -> bytes:
        audio = []
        for sentence in re.split(r"(?<=[.!?])\s+", _spoken_text(text)):
            if not sentence:
                continue
            ids = self._tts.tokenizer.text_to_ids(sentence)
            wave = self._tts.inference(torch.tensor([ids]))["model_outputs"]
            if audio:
                audio.append(np.zeros(RATE // 8, dtype=np.float32))
            audio.append(soxr.resample(wave.flatten().numpy(), self._tts.config.audio.sample_rate, RATE))
        if not audio:
            return b""
        return (np.concatenate(audio).clip(-1, 1) * 32767).astype("<i2").tobytes()


if __name__ == "__main__":
    for repo in MODELS:
        print(f"{repo}: {_snapshot(repo, download=True)}")
