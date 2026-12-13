"""Brug tussen de lokale Roundtable-backend en een externe Google Colab GPU Avatar Worker."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urljoin
from urllib.request import Request, urlopen


class AvatarWorkerClient:
    """Client voor communicatie met een externe GPU Avatar Worker (zoals Google Colab).

    Wanneer `AVATAR_WORKER_URL` is ingesteld (via env of de Instellingen-modal),
    stuurt de backend tekst/turn-metadata naar `{url}/render_avatar` zodat de frontend
    automatisch overschakelt van de lokale avatar naar de Colab-stream of frames.
    """

    def __init__(self, worker_url: str | None = None, timeout_seconds: float = 10.0) -> None:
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
                "message": "Geen AVATAR_WORKER_URL ingesteld. Lokale avatar-modus is actief.",
            }

        endpoint = f"{target_url}/health"

        def _fetch() -> dict[str, Any]:
            req = Request(
                endpoint,
                headers={"Accept": "application/json", "User-Agent": "Roundtable/2.0"},
                method="GET",
            )
            with urlopen(req, timeout=min(self.timeout_seconds, 6.0)) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                data = json.loads(raw) if raw else {}
                return {
                    "ok": resp.status == 200,
                    "mode": "colab",
                    "url": target_url,
                    "worker": data,
                    "message": f"Colab GPU worker bereikbaar ({data.get('renderer', 'verbonden')}).",
                }

        try:
            return await asyncio.to_thread(_fetch)
        except (HTTPError, URLError, TimeoutError, json.JSONDecodeError, OSError) as exc:
            return {
                "ok": False,
                "mode": "local",
                "url": target_url,
                "message": f"Colab worker niet bereikbaar: {exc}",
            }

    async def render_avatar(
        self,
        speaker: str,
        text: str,
        turn_id: str,
        audio_base64: str | None = None,
    ) -> dict[str, Any] | None:
        """Vraagt een gerenderde video-URL of framesequentie op bij de Colab worker."""
        if not self.is_configured():
            return None

        endpoint = f"{self.url}/render_avatar"
        payload = json.dumps(
            {
                "speaker": speaker,
                "text": text,
                "turn_id": turn_id,
                "audio_base64": audio_base64,
            }
        ).encode("utf-8")

        def _post() -> dict[str, Any]:
            req = Request(
                endpoint,
                data=payload,
                headers={
                    "Content-Type": "application/json",
                    "Accept": "application/json",
                    "User-Agent": "Roundtable/2.0",
                },
                method="POST",
            )
            with urlopen(req, timeout=self.timeout_seconds) as resp:
                raw = resp.read().decode("utf-8", errors="replace")
                return json.loads(raw) if raw else {}

        data = await asyncio.to_thread(_post)
        if not isinstance(data, dict):
            return None

        video_url = data.get("video_url")
        if isinstance(video_url, str) and video_url.startswith("/"):
            video_url = urljoin(f"{self.url}/", video_url.lstrip("/"))

        return {
            "source": "colab",
            "mode": data.get("mode", "video" if video_url else "frames"),
            "video_url": video_url,
            "frames": data.get("frames") or [],
            "fps": data.get("fps", 12),
            "duration_ms": data.get("duration_ms"),
            "renderer": data.get("renderer", "colab-gpu"),
        }
