"""Optional offline PT-BR and EN-US speech for /live. No model downloads here."""

import json
import os
from pathlib import Path

RATE = 16_000
THREADS = 4
ASR_THREADS = 2
ASR = 'faster-whisper-small'
VOICES = {'pt': 'pt_BR-cadu-medium', 'en': 'en_US-ljspeech-medium'}


def _models() -> Path:
    root = Path(os.environ.get('LIVE_MODELS', ''))
    if not root.is_absolute():
        raise FileNotFoundError('LIVE_MODELS must be an absolute path')
    # Without tokenizer.json faster-whisper can try a separate Hub lookup.
    files = [root / ASR / name for name in ('config.json', 'model.bin',
                                            'tokenizer.json', 'vocabulary.txt')]
    for name in VOICES.values():
        files.extend((root / f'{name}.onnx', root / f'{name}.onnx.json'))
    for path in files:
        if not path.is_file() or not path.stat().st_size or not os.access(path, os.R_OK):
            raise FileNotFoundError(path)
    return root


def available() -> bool:
    """Check both languages without constructing any inference sessions."""
    try:
        _models()
        from faster_whisper import WhisperModel
        from piper_tts import PiperConfig, PiperVoice, espeakbridge
        import soxr
    except (ImportError, OSError, RuntimeError):
        return False
    return True


def _load_voice(root: Path, name: str):
    import onnxruntime as ort
    from piper_tts import PiperConfig, PiperVoice

    # PiperVoice.load defaults to a pool per voice spanning the entire host.
    options = ort.SessionOptions()
    options.intra_op_num_threads = THREADS
    options.add_session_config_entry('session.intra_op.allow_spinning', '0')
    config = json.loads((root / f'{name}.onnx.json').read_text(encoding='utf-8'))
    return PiperVoice(
        config=PiperConfig.from_dict(config),
        session=ort.InferenceSession(str(root / f'{name}.onnx'), sess_options=options,
                                     providers=['CPUExecutionProvider']),
    )


class LocalSpeech:
    """One set of CPU models, serialized by Engine.infer. No turn history."""

    def __init__(self):
        root = _models()
        from faster_whisper import WhisperModel

        class TurnWhisper(WhisperModel):
            def encode(self, features):
                # faster-whisper pads even one-word turns to 30 s (100 frames/s).
                # Keep 20 s of context: shorter windows changed PT withdrawal
                # and EN refusal wording. Never trim a nonzero feature or a batch.
                if (features.ndim == 2 and features.shape[1] == 3000
                        and not features[:, 500:].any()):
                    features = features[:, :2000].copy()
                return super().encode(features)

        self._asr = TurnWhisper(str(root / ASR), device='cpu', compute_type='int8',
                                cpu_threads=ASR_THREADS, local_files_only=True)
        self._voices = {lang: _load_voice(root, name) for lang, name in VOICES.items()}

    def transcribe(self, lang: str, pcm: bytes) -> str:
        import numpy as np

        if lang not in VOICES:
            raise ValueError('unsupported language')
        samples = np.frombuffer(pcm, dtype='<i2')
        if samples.size < RATE // 10 or not samples.any():
            return ''
        segments, _ = self._asr.transcribe(
            samples.astype(np.float32) / 32768, language=lang, beam_size=3,
            temperature=0.0, without_timestamps=True, condition_on_previous_text=False,
        )
        return ' '.join(segment.text.strip() for segment in segments).strip()

    def synthesize(self, lang: str, prompt: str) -> bytes:
        import soxr

        if lang not in VOICES:
            raise ValueError('unsupported language')
        if not prompt.strip():
            return b''
        parts = []
        for chunk in self._voices[lang].synthesize(prompt):
            audio = soxr.resample(chunk.audio_float_array, chunk.sample_rate, RATE)
            parts.append((audio.clip(-1, 1) * 32767).astype('<i2').tobytes())
        return bytes(2 * (RATE // 8)).join(parts)  # 125 ms between sentences
