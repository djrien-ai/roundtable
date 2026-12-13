"""Modulaire neurale Text-to-Speech service op basis van Microsoft Edge TTS (`edge-tts`)."""

from __future__ import annotations

import asyncio
import re
from typing import Any

import edge_tts


class TTSUnavailableError(RuntimeError):
    """Wordt geworpen wanneer `edge-tts` geen audio kan genereren (bijv. offline)."""


DEFAULT_VOICES: dict[str, dict[str, str]] = {
    "nl": {
        "gemini": "nl-BE-ArnaudNeural",
        "claude": "nl-NL-FennaNeural",
        "custom": "nl-BE-DenaNeural",
    },
    "en": {
        "gemini": "en-US-AndrewNeural",
        "claude": "en-GB-SoniaNeural",
        "custom": "en-US-AriaNeural",
    },
}

VOICE_CATALOG: dict[str, list[dict[str, str]]] = {
    "nl": [
        {"id": "nl-BE-ArnaudNeural", "label": "Arnaud (Vlaams · Man)"},
        {"id": "nl-NL-FennaNeural", "label": "Fenna (Nederlands · Vrouw)"},
        {"id": "nl-BE-DenaNeural", "label": "Dena (Vlaams · Vrouw)"},
        {"id": "nl-NL-MaartenNeural", "label": "Maarten (Nederlands · Man)"},
        {"id": "nl-NL-ColetteNeural", "label": "Colette (Nederlands · Vrouw)"},
    ],
    "en": [
        {"id": "en-US-AndrewNeural", "label": "Andrew (US · Male)"},
        {"id": "en-GB-SoniaNeural", "label": "Sonia (UK · Female)"},
        {"id": "en-US-AriaNeural", "label": "Aria (US · Female)"},
        {"id": "en-GB-RyanNeural", "label": "Ryan (UK · Male)"},
        {"id": "en-US-GuyNeural", "label": "Guy (US · Male)"},
    ],
}


def normalize_edge_rate(rate: str | float | int | None) -> str:
    """Converteert een snelheidsfactor (bijv. 1.05) of string ('+5%') naar geldig edge-tts formaat."""
    if rate is None:
        return "+5%"
    if isinstance(rate, (int, float)):
        pct = int(round((float(rate) - 1.0) * 100))
        pct = max(-35, min(50, pct))
        return f"{pct:+d}%"
    cleaned = str(rate).strip()
    if re.fullmatch(r"[+-]\d{1,2}%", cleaned):
        return cleaned
    try:
        numeric = float(cleaned)
        pct = int(round((numeric - 1.0) * 100))
        pct = max(-35, min(50, pct))
        return f"{pct:+d}%"
    except ValueError:
        return "+5%"


class NeuralTTSService:
    """Genereert natuurlijke MP3-spraak per panellid met `edge-tts`."""

    def __init__(self, timeout_seconds: float = 20.0) -> None:
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def resolve_voice(
        speaker: str,
        language: str = "nl",
        voice_override: str | None = None,
        configured_voices: dict[str, str] | None = None,
    ) -> str:
        lang = "en" if str(language).lower().startswith("en") else "nl"
        if voice_override and voice_override.strip():
            return voice_override.strip()
        if configured_voices and configured_voices.get(speaker):
            return str(configured_voices[speaker]).strip()
        lang_defaults = DEFAULT_VOICES[lang]
        return lang_defaults.get(speaker, lang_defaults["gemini"])

    @staticmethod
    def get_catalog() -> dict[str, Any]:
        return {
            "defaults": DEFAULT_VOICES,
            "voices": VOICE_CATALOG,
        }

    async def synthesize(
        self,
        text: str,
        speaker: str = "gemini",
        language: str = "nl",
        voice_override: str | None = None,
        configured_voices: dict[str, str] | None = None,
        rate: str | float | None = "+5%",
    ) -> tuple[bytes, str]:
        cleaned = (text or "").strip()
        if not cleaned:
            raise ValueError("Tekst voor TTS mag niet leeg zijn.")

        voice = self.resolve_voice(
            speaker=speaker,
            language=language,
            voice_override=voice_override,
            configured_voices=configured_voices,
        )
        rate_str = normalize_edge_rate(rate)

        async def _generate_bytes() -> bytes:
            communicate = edge_tts.Communicate(cleaned, voice=voice, rate=rate_str)
            chunks: list[bytes] = []
            async for chunk in communicate.stream():
                if chunk.get("type") == "audio" and chunk.get("data"):
                    chunks.append(chunk["data"])
            return b"".join(chunks)

        try:
            audio_bytes = await asyncio.wait_for(_generate_bytes(), timeout=self.timeout_seconds)
        except Exception as exc:
            raise TTSUnavailableError(f"Neurale TTS (edge-tts) tijdelijk niet beschikbaar: {exc}") from exc

        if not audio_bytes:
            raise TTSUnavailableError("edge-tts gaf een lege audiostream terug.")

        return audio_bytes, voice
