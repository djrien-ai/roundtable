"""Lokale Kokoro-82M stemmen (onnxruntime, gratis, geen limieten, geen internet nodig).

Draait op de CPU van de Mac (~4x sneller dan realtime). Modelbestanden staan in
`models/kokoro/` (git-ignored) en worden door `Start Roundtable.command` gedownload.
Altijd Amerikaans Engels (`en-us`).
"""

from __future__ import annotations

import asyncio
from pathlib import Path
import threading

import numpy as np

BASE_DIR = Path(__file__).resolve().parent.parent
MODEL_DIR = BASE_DIR / "models" / "kokoro"
MODEL_PATH = MODEL_DIR / "kokoro-v1.0.onnx"
VOICES_PATH = MODEL_DIR / "voices-v1.0.bin"
KOKORO_SAMPLE_RATE = 24000

KOKORO_DEFAULTS: dict[str, dict[str, float | str]] = {
    "gemini": {"voice": "am_onyx", "speed": 0.88},  # Jason: diep, traag, droog
    "claude": {"voice": "af_bella", "speed": 1.03},  # Lucia: warm, vlot, fel
    "custom": {"voice": "am_michael", "speed": 1.0},
}

KOKORO_VOICE_CATALOG: dict[str, list[str]] = {
    "male": ["am_onyx", "am_fenrir", "am_michael", "am_adam", "am_echo", "am_eric", "am_liam", "am_puck"],
    "female": ["af_bella", "af_nova", "af_heart", "af_jessica", "af_kore", "af_nicole", "af_river", "af_sarah", "af_sky", "af_aoede", "af_alloy"],
}


class KokoroUnavailable(RuntimeError):
    """Kokoro is niet geïnstalleerd of de modelbestanden ontbreken."""


class KokoroTTSService:
    def __init__(self) -> None:
        self._model = None
        self._lock = threading.Lock()

    @staticmethod
    def is_installed() -> bool:
        try:
            import kokoro_onnx  # noqa: F401
        except ImportError:
            return False
        return MODEL_PATH.exists() and VOICES_PATH.exists()

    def _load(self):
        if self._model is None:
            if not self.is_installed():
                raise KokoroUnavailable(
                    "Kokoro ontbreekt: start de app via 'Start Roundtable.command' om het model te downloaden."
                )
            from kokoro_onnx import Kokoro

            self._model = Kokoro(str(MODEL_PATH), str(VOICES_PATH))
        return self._model

    @staticmethod
    def resolve(speaker: str, overrides: dict[str, str] | None = None) -> tuple[str, float]:
        base = KOKORO_DEFAULTS.get(speaker, KOKORO_DEFAULTS["gemini"])
        voice = str(base["voice"])
        speed = float(base["speed"])
        if overrides:
            voice = str(overrides.get(f"{speaker}_voice") or voice)
            try:
                speed = float(overrides.get(f"{speaker}_speed") or speed)
            except (TypeError, ValueError):
                pass
        return voice, max(0.5, min(2.0, speed))

    def _synth_sync(self, text: str, voice: str, speed: float) -> bytes:
        with self._lock:  # onnxruntime-sessie niet parallel delen
            model = self._load()
            samples, _sr = model.create(text, voice=voice, speed=speed, lang="en-us")
        pcm = (np.clip(samples, -1.0, 1.0) * 32767).astype(np.int16)
        return pcm.tobytes()

    async def synthesize_pcm(self, text: str, voice: str, speed: float) -> bytes:
        """PCM 16-bit mono 24 kHz, zonder de event-loop te blokkeren."""
        return await asyncio.to_thread(self._synth_sync, text, voice, speed)
