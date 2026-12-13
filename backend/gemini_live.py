"""Gemini Live API: denkt én spreekt in één streaming-verbinding (gratis tier met een AI Studio-key).

Waarom: de gewone Gemini TTS-modellen staan op de gratis tier maar ~10 verzoeken per dag
per model toe. De Live API (`bidiGenerateContent` over WebSocket) heeft die daglimiet niet
(getest: 12+ sessies na elkaar) en levert in ~1s de eerste audio, inclusief het denkwerk.

Per beurt opent de orchestrator een korte sessie met de persona + stemregie als
systeeminstructie, stuurt de gedeelde tijdlijn als tekst en ontvangt:
- `audio`: ruwe PCM (16-bit, mono, 24 kHz) -> direct door naar de browser;
- `text`: transcriptie van wat het personage zegt -> ondertitels en chat-transcript.
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import asyncio
import base64
import json
import os
import ssl

import certifi
import websockets

LIVE_URL = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)
DEFAULT_LIVE_MODEL = "gemini-3.1-flash-live-preview"
LIVE_SAMPLE_RATE = 24000

_SSL_CONTEXT = ssl.create_default_context(cafile=certifi.where())


class GeminiLiveUnavailable(RuntimeError):
    """De Live API is niet bruikbaar (geen key, limiet, netwerk- of protocolfout)."""


class GeminiLiveVoice:
    """Eén beurt = één korte Live-sessie: tekst erin, gestreamde stem + transcript eruit."""

    def __init__(
        self,
        model: str = DEFAULT_LIVE_MODEL,
        connect_timeout: float = 8.0,
        idle_timeout: float = 20.0,
    ) -> None:
        self.model = model
        self.connect_timeout = connect_timeout
        self.idle_timeout = idle_timeout

    @staticmethod
    def api_key() -> str:
        return os.getenv("GEMINI_API_KEY", "").strip()

    def is_available(self) -> bool:
        return bool(self.api_key())

    async def speak(
        self,
        system_prompt: str,
        user_text: str,
        voice: str,
    ) -> AsyncIterator[tuple[str, bytes | str]]:
        key = self.api_key()
        if not key:
            raise GeminiLiveUnavailable("Geen GEMINI_API_KEY in .env")

        setup = {
            "setup": {
                "model": f"models/{self.model}",
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {"voiceConfig": {"prebuiltVoiceConfig": {"voiceName": voice}}},
                },
                "systemInstruction": {"parts": [{"text": system_prompt}]},
                "outputAudioTranscription": {},
            }
        }

        try:
            ws = await asyncio.wait_for(
                websockets.connect(
                    f"{LIVE_URL}?key={key}",
                    max_size=None,
                    ssl=_SSL_CONTEXT,
                    open_timeout=self.connect_timeout,
                ),
                timeout=self.connect_timeout,
            )
        except (OSError, asyncio.TimeoutError, websockets.WebSocketException) as exc:
            raise GeminiLiveUnavailable(f"Kon geen verbinding maken met Gemini Live: {exc}") from exc

        carry = b""
        try:
            await ws.send(json.dumps(setup))
            first = json.loads(await asyncio.wait_for(ws.recv(), timeout=self.connect_timeout))
            if "setupComplete" not in first:
                raise GeminiLiveUnavailable(f"Gemini Live weigerde de sessie: {str(first)[:200]}")

            await ws.send(json.dumps({"realtimeInput": {"text": user_text}}))

            while True:
                raw = await asyncio.wait_for(ws.recv(), timeout=self.idle_timeout)
                message = json.loads(raw)
                content = message.get("serverContent") or {}

                for part in (content.get("modelTurn") or {}).get("parts") or []:
                    inline = part.get("inlineData") if isinstance(part, dict) else None
                    if inline and inline.get("data"):
                        chunk = carry + base64.b64decode(inline["data"])
                        usable = len(chunk) - (len(chunk) % 2)
                        carry = chunk[usable:]
                        if usable:
                            yield ("audio", chunk[:usable])

                transcript = (content.get("outputTranscription") or {}).get("text")
                if transcript:
                    yield ("text", transcript)

                if content.get("turnComplete") or message.get("goAway"):
                    break
        except websockets.ConnectionClosed as exc:
            reason = getattr(exc, "reason", "") or str(exc)
            raise GeminiLiveUnavailable(f"Gemini Live sloot de verbinding: {reason[:200]}") from exc
        except asyncio.TimeoutError as exc:
            raise GeminiLiveUnavailable("Gemini Live reageerde niet op tijd.") from exc
        finally:
            await ws.close()
