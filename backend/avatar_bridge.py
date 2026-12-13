"""Brug tussen de lokale Roundtable-backend en een externe Google Colab GPU Avatar Worker (MuseTalk)."""

from __future__ import annotations

import os
from typing import Any
from urllib.parse import urljoin

import httpx


class AvatarWorkerClient:
    """Asynchrone client voor de Google Colab MuseTalk GPU Avatar Worker.

    Wanneer `AVATAR_WORKER_URL` is ingesteld (Piste 1), stuurt de backend de door
    `edge-tts` gegenereerde MP3-audio (base64) + agent-ID (en optioneel portret)
    naar `{url}/render_avatar` en ontvangt een directe MP4-clip URL met ingebouwde audio.
    """

    def __init__(self, worker_url: str | None = None, timeout_seconds: float = 45.0) -> None:
        raw = worker_url if worker_url is not None else os.getenv("AVATAR_WORKER_URL", "")
        self.url = self._normalize_url(raw)
        self.timeout_seconds = timeout_seconds

    @staticmethod
    def _normalize_url(url: str) -> str:
        cleaned = (url or "").strip().rstrip("/")
        if not cleaned:
            return ""
        if not (cleaned.startswith("http://") or cleaned.startswith("https://")):
            cleaned = f"https://{cleaned}"
        return cleaned

    def set_url(self, url: str) -> str:
        self.url = self._normalize_url(url)
        return self.url

    def is_configured(self) -> bool:
        return bool(self.url)

    @property
    def mode(self) -> str:
        return "colab" if self.is_configured() else "local"

    async def check_health(self, url_override: str | None = None) -> dict[str, Any]:
        target_url = self._normalize_url(url_override) if url_override is not None else self.url
        if not target_url:
            return {
                "ok": False,
                "mode": "local",
                "message": "Geen AVATAR_WORKER_URL ingesteld. Lokale fotorealistische modus (Piste 2) is actief.",
            }

        endpoint = f"{target_url}/health"
        try:
            async with httpx.AsyncClient(timeout=min(self.timeout_seconds, 8.0)) as client:
                resp = await client.get(
                    endpoint,
                    headers={"Accept": "application/json", "Bypass-Tunnel-Reminder": "true"},
                )
                data = resp.json() if resp.content else {}
                ok = resp.status_code == 200
                return {
                    "ok": ok,
                    "mode": "colab" if ok else "local",
                    "url": target_url,
                    "worker": data,
                    "message": (
                        f"Colab GPU worker bereikbaar ({data.get('renderer', 'MuseTalk')})."
                        if ok
                        else f"Colab worker gaf status {resp.status_code}."
                    ),
                }
        except Exception as exc:
            return {
                "ok": False,
                "mode": "local",
                "url": target_url,
                "message": f"Colab worker niet bereikbaar: {exc}",
            }

    async def render_avatar(
        self,
        agent_id: str,
        text: str,
        turn_id: str,
        audio_base64: str | None = None,
        portrait_base64: str | None = None,
    ) -> dict[str, Any] | None:
        """Stuurt MP3-audio + agent-ID naar Colab `/render_avatar` en retourneert MP4-metadata."""
        if not self.is_configured():
            return None

        endpoint = f"{self.url}/render_avatar"
        payload: dict[str, Any] = {
            "agent_id": agent_id,
            "speaker": agent_id,
            "text": text,
            "turn_id": turn_id,
            "audio_base64": audio_base64,
        }
        if portrait_base64:
            payload["portrait_base64"] = portrait_base64

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            resp = await client.post(
                endpoint,
                json=payload,
                headers={
                    "Accept": "application/json",
                    "User-Agent": "Roundtable/4.0",
                    "Bypass-Tunnel-Reminder": "true",
                },
            )
            resp.raise_for_status()
            data = resp.json()

        if not isinstance(data, dict):
            return None

        video_url = data.get("video_url")
        if isinstance(video_url, str) and video_url.startswith("/"):
            video_url = urljoin(f"{self.url}/", video_url.lstrip("/"))

        return {
            "source": "colab",
            "mode": data.get("mode", "video" if video_url else "frames"),
            "video_url": video_url,
            "has_audio": bool(data.get("has_audio", bool(video_url and audio_base64))),
            "frames": data.get("frames") or [],
            "fps": data.get("fps", 25),
            "duration_ms": data.get("duration_ms"),
            "renderer": data.get("renderer", "musetalk-colab"),
        }
