from __future__ import annotations

import io
import os
import re
import tempfile
import threading
import wave
import winsound
from pathlib import Path
from typing import List, Optional

import espeakng_loader
import numpy as np
import sherpa_onnx
from phonemizer import phonemize
from phonemizer.backend.espeak.wrapper import EspeakWrapper

from openjarvis.core.registry import TTSRegistry
from openjarvis.speech.tts import TTSBackend, TTSResult

EspeakWrapper.set_library(espeakng_loader.get_library_path())
EspeakWrapper.set_data_path(espeakng_loader.get_data_path())

DEFAULT_MODEL_DIR = Path("C:/OpenJarvis/workspace/jarvis_voice/tts_model_ruslan")


def _clean_for_speech(raw: str) -> str:
    txt = re.sub(r"```[\s\S]*?```", " Код записан в файл. ", raw)
    txt = re.sub(r"`([^`]+)`", r"\1", txt)
    txt = re.sub(r"[#*_~>|{}\[\]]+", " ", txt)
    txt = re.sub(r"https?://\S+", "ссылка", txt)
    return re.sub(r"\s+", " ", txt).strip()


def _to_phoneme_text(value: object) -> str:
    if isinstance(value, str):
        return value
    if isinstance(value, (list, tuple)):
        return " ".join(p for p in (_to_phoneme_text(i) for i in value) if p)
    return str(value) if value is not None else ""


@TTSRegistry.register("ruslan")
class RuslanTTSBackend(TTSBackend):
    backend_id = "ruslan"
    _tts_engine: Optional[sherpa_onnx.OfflineTts] = None
    _lock = threading.Lock()

    @classmethod
    def _get_engine(cls) -> sherpa_onnx.OfflineTts:
        with cls._lock:
            if cls._tts_engine is None:
                model_path = (DEFAULT_MODEL_DIR / "ru_RU-ruslan-medium.onnx").resolve()
                tokens_path = (DEFAULT_MODEL_DIR / "tokens.txt").resolve()
                if not model_path.is_file() or not tokens_path.is_file():
                    raise FileNotFoundError(
                        f"Модель Руслана не найдена в {DEFAULT_MODEL_DIR}"
                    )
                cfg = sherpa_onnx.OfflineTtsConfig(
                    model=sherpa_onnx.OfflineTtsModelConfig(
                        vits=sherpa_onnx.OfflineTtsVitsModelConfig(
                            model=str(model_path),
                            tokens=str(tokens_path),
                        ),
                        provider="cpu",
                        num_threads=4,
                    )
                )
                cls._tts_engine = sherpa_onnx.OfflineTts(cfg)
            return cls._tts_engine

    def synthesize(
        self,
        text: str,
        *,
        voice_id: str = "ruslan",
        speed: float = 1.02,
        output_format: str = "wav",
    ) -> TTSResult:
        spoken = _clean_for_speech(text)
        if not spoken:
            return TTSResult(
                audio=b"", format="wav", voice_id="ruslan", sample_rate=22050
            )

        ipa_raw = phonemize(
            spoken,
            language="ru",
            backend="espeak",
            strip=True,
            preserve_punctuation=True,
            with_stress=True,
        )
        ipa_text = _to_phoneme_text(ipa_raw)
        if not ipa_text:
            return TTSResult(
                audio=b"", format="wav", voice_id="ruslan", sample_rate=22050
            )

        gen_cfg = sherpa_onnx.GenerationConfig()
        gen_cfg.sid = 0
        gen_cfg.speed = float(speed) if speed else 1.02
        gen_cfg.phoneme_codepoints = [[ord(ch) for ch in ipa_text]]

        engine = self._get_engine()
        audio = engine.generate("ok", config=gen_cfg)
        if not audio.samples or audio.sample_rate <= 0:
            return TTSResult(
                audio=b"", format="wav", voice_id="ruslan", sample_rate=22050
            )

        samples = np.clip(np.array(audio.samples, dtype=np.float32), -1.0, 1.0)
        lead_pad = np.zeros(int(audio.sample_rate * 0.30), dtype=np.float32)
        tail_pad = np.zeros(int(audio.sample_rate * 0.45), dtype=np.float32)
        samples = np.concatenate([lead_pad, samples, tail_pad])
        pcm16 = (samples * 32767).astype(np.int16)

        buf = io.BytesIO()
        with wave.open(buf, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(audio.sample_rate)
            wf.writeframes(pcm16.tobytes())
        wav_bytes = buf.getvalue()

        if os.getenv("JARVIS_TTS_AUTOPLAY", "1") == "1" and os.name == "nt":
            with tempfile.NamedTemporaryFile(suffix=".wav", delete=False) as tmp:
                tmp_path = Path(tmp.name)
            try:
                tmp_path.write_bytes(wav_bytes)
                winsound.PlaySound(str(tmp_path.resolve()), winsound.SND_FILENAME)
            finally:
                tmp_path.unlink(missing_ok=True)

        return TTSResult(
            audio=wav_bytes,
            format="wav",
            voice_id=voice_id or "ruslan",
            sample_rate=audio.sample_rate,
        )

    def available_voices(self) -> List[str]:
        return ["ruslan"]

    def health(self) -> bool:
        return (DEFAULT_MODEL_DIR / "ru_RU-ruslan-medium.onnx").is_file()


__all__ = ["RuslanTTSBackend"]
