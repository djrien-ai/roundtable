"""Streaming karakterstemmen via de Gemini TTS API (gratis tier met een AI Studio-key).

- Streamt ruwe PCM (16-bit little-endian, mono, 24 kHz) via `streamGenerateContent?alt=sse`,
  zodat de browser al na ~0,5s kan beginnen afspelen.
- Stijl wordt meegegeven als "director's notes" boven het transcript; in die vorm leest het
  model de regie-instructies niet hardop voor (getest met een transcriptie-check).
- Bij een quota-/limietfout (HTTP 429) gaat de service in een korte cooldown zodat de
  orchestrator meteen terugvalt op edge-tts. Er wordt nooit iets betaald: zonder gekoppelde
  facturering kan een AI Studio-key alleen de gratis tier gebruiken.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import base64
import json
import os
import time

import httpx

PCM_SAMPLE_RATE = 24000

DEFAULT_GEMINI_TTS_MODEL = "gemini-3.8-flash-lite-tts"
FALLBACK_GEMINI_TTS_MODEL = "gemini-3.8-flash-tts"

# Prebuilt Gemini-stemmen + regie per panellid (GTA VI-scenario).
GTA_VI_GEMINI_VOICES: dict[str, str] = {
    "gemini": "Algenib",  # Jason — gruizig, laag
    "claude": "Kore",  # Lucia — stevig, zelfverzekerd
    "custom": "Orus",
}
GTA_VI_GEMINI_STYLES: dict[str, str] = {
    "gemini": (
        "Man in his late twenties from small-town Florida: deep, slightly rough and gravelly voice "
        "with a relaxed, light Southern drawl. Speak at a calm, steady pace (slightly slower than normal), "
        "fluent and dry, no hesitations or stutters, no long pauses mid-sentence. Laid-back and understated, "
        "never a smooth newsreader or narrator."
    ),
    "claude": (
        "Woman in her late twenties from Miami: warm, expressive and confident American voice with a "
        "light Latina accent and real attitude. Speak slightly faster than normal, punchy and fiery, "
        "with lively emotional emphasis on every counterpoint. Never a smooth newsreader or narrator."
    ),
    "custom": "Calm, street-smart Miami fixer. Low, unhurried, conversational.",
}

# AI Advisory Board: Daniel (CFO) en Maya (Head of Growth). Eigen, verzonnen personages.
BOARDROOM_GEMINI_VOICES: dict[str, str] = {
    "gemini": "Charon",  # Daniel — rustig, informatief
    "claude": "Zephyr",  # Maya — helder, energiek
    "custom": "Iapetus",
}
BOARDROOM_GEMINI_STYLES: dict[str, str] = {
    "gemini": (
        "American man in his late forties, a CFO: calm, warm-baritone and measured, with dry understated humor. "
        "Speak at a steady, natural pace, fluent and confident, no hesitations or long pauses. "
        "Sounds like a trusted senior advisor on a video call, never a newsreader."
    ),
    "claude": (
        "American woman in her early thirties, a Head of Growth: bright, energetic and quick-witted, with real "
        "conviction and a smile in her voice. Speak slightly faster than normal, punchy and fluent, "
        "no hesitations. Sounds like a startup founder on a video call, never a newsreader."
    ),
    "custom": "Pragmatic American COO: clear, friendly, efficient, natural video-call delivery.",
}

STANDARD_GEMINI_VOICES: dict[str, str] = {
    "gemini": "Charon",
    "claude": "Aoede",
    "custom": "Puck",
}
STANDARD_GEMINI_STYLES: dict[str, str] = {
    "gemini": "Calm, analytical and natural, like a real video call.",
    "claude": "Warm, sharp and natural, like a real video call.",
    "custom": "Friendly, pragmatic and natural, like a real video call.",
}


# Prebuilt Gemini-stemmen (gelden voor TTS én de Live API), met korte karakterisering.
GEMINI_VOICE_CATALOG: dict[str, list[dict[str, str]]] = {
    "male": [
        {"id": "Algenib", "label": "Algenib — gruizig"},
        {"id": "Fenrir", "label": "Fenrir — opgewonden, energiek"},
        {"id": "Orus", "label": "Orus — stevig"},
        {"id": "Alnilam", "label": "Alnilam — stevig, laag"},
        {"id": "Charon", "label": "Charon — rustig, informatief"},
        {"id": "Enceladus", "label": "Enceladus — hees, ademend"},
        {"id": "Umbriel", "label": "Umbriel — ontspannen"},
        {"id": "Zubenelgenubi", "label": "Zubenelgenubi — casual"},
        {"id": "Algieba", "label": "Algieba — zacht, smooth"},
        {"id": "Puck", "label": "Puck — vrolijk"},
        {"id": "Iapetus", "label": "Iapetus — helder"},
        {"id": "Sadachbia", "label": "Sadachbia — levendig"},
    ],
    "female": [
        {"id": "Kore", "label": "Kore — stevig, zelfzeker"},
        {"id": "Pulcherrima", "label": "Pulcherrima — vooruit, direct"},
        {"id": "Zephyr", "label": "Zephyr — helder"},
        {"id": "Laomedeia", "label": "Laomedeia — opgewekt"},
        {"id": "Despina", "label": "Despina — smooth"},
        {"id": "Autonoe", "label": "Autonoe — helder"},
        {"id": "Leda", "label": "Leda — jeugdig"},
        {"id": "Sulafat", "label": "Sulafat — warm"},
        {"id": "Gacrux", "label": "Gacrux — volwassen"},
        {"id": "Aoede", "label": "Aoede — luchtig"},
        {"id": "Callirrhoe", "label": "Callirrhoe — relaxed"},
        {"id": "Erinome", "label": "Erinome — helder"},
    ],
}


class GeminiTTSUnavailable(RuntimeError):
    """Gemini TTS is (tijdelijk) niet bruikbaar: geen key, quota bereikt of netwerkfout."""


class GeminiTTSService:
    """Streaming Gemini TTS met automatische cooldown bij quota-limieten."""

    def __init__(self, timeout_seconds: float = 30.0, cooldown_seconds: float = 90.0) -> None:
        self.timeout_seconds = timeout_seconds
        self.cooldown_seconds = cooldown_seconds
        self._cooldown_until = 0.0
        self.last_error = ""

    @staticmethod
    def api_key() -> str:
        return os.getenv("GEMINI_API_KEY", "").strip()

    def is_available(self) -> bool:
        return bool(self.api_key()) and time.monotonic() >= self._cooldown_until

    def cooldown_remaining(self) -> float:
        return max(0.0, self._cooldown_until - time.monotonic())

    @staticmethod
    def resolve_voice(speaker: str, scenario: str, overrides: dict[str, str] | None = None) -> tuple[str, str]:
        if scenario == "gta_vi":
            voices, styles = GTA_VI_GEMINI_VOICES, GTA_VI_GEMINI_STYLES
        elif scenario == "boardroom":
            voices, styles = BOARDROOM_GEMINI_VOICES, BOARDROOM_GEMINI_STYLES
        else:
            voices, styles = STANDARD_GEMINI_VOICES, STANDARD_GEMINI_STYLES
        voice = voices.get(speaker, voices["gemini"])
        style = styles.get(speaker, styles["gemini"])
        if overrides:
            voice = str(overrides.get(f"{speaker}_voice") or voice).strip() or voice
            style = str(overrides.get(f"{speaker}_style") or style).strip() or style
        return voice, style

    @staticmethod
    def build_prompt(text: str, style: str) -> str:
        return f"# DIRECTOR'S NOTES\nStyle: {style}\n\n# TRANSCRIPT\n{text.strip()}"

    async def stream_pcm(
        self,
        text: str,
        voice: str,
        style: str,
        model: str = DEFAULT_GEMINI_TTS_MODEL,
    ) -> AsyncIterator[bytes]:
        """Yieldt PCM-blokken (altijd een even aantal bytes) zodra Gemini ze streamt."""
        key = self.api_key()
        if not key:
            raise GeminiTTSUnavailable("Geen GEMINI_API_KEY in .env")
        if not self.is_available():
            raise GeminiTTSUnavailable(
                f"Gemini TTS in cooldown ({int(self.cooldown_remaining())}s) na: {self.last_error}"
            )

        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:streamGenerateContent"
        body = {
            "contents": [{"parts": [{"text": self.build_prompt(text, style)}]}],
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
            },
        }

        carry = b""
        produced = False
        try:
            async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
                async with client.stream(
                    "POST", url, params={"key": key, "alt": "sse"}, json=body
                ) as resp:
                    if resp.status_code >= 400:
                        detail = (await resp.aread())[:200].decode("utf-8", errors="replace")
                        self.last_error = f"HTTP {resp.status_code}"
                        if resp.status_code == 429:
                            self._cooldown_until = time.monotonic() + self.cooldown_seconds
                            raise GeminiTTSUnavailable(
                                "Gratis Gemini TTS-limiet bereikt (429); tijdelijk terug naar edge-tts."
                            )
                        raise GeminiTTSUnavailable(f"Gemini TTS fout {resp.status_code}: {detail}")

                    async for line in resp.aiter_lines():
                        if not line.startswith("data:"):
                            continue
                        try:
                            data = json.loads(line[5:])
                        except ValueError:
                            continue
                        candidates = data.get("candidates") or [{}]
                        parts = (candidates[0].get("content") or {}).get("parts") or []
                        for part in parts:
                            inline = part.get("inlineData") if isinstance(part, dict) else None
                            if not inline or not inline.get("data"):
                                continue
                            chunk = carry + base64.b64decode(inline["data"])
                            usable = len(chunk) - (len(chunk) % 2)
                            carry = chunk[usable:]
                            if usable:
                                produced = True
                                yield chunk[:usable]
        except httpx.HTTPError as exc:
            self.last_error = str(exc)
            raise GeminiTTSUnavailable(f"Netwerkfout richting Gemini TTS: {exc}") from exc

        if not produced:
            raise GeminiTTSUnavailable("Gemini TTS gaf geen audio terug.")
