"""Brug tussen de lokale Roundtable-backend en Google Colab GPU Avatar Worker (MuseTalk).

Downloadt gerenderde MP4-video's rechtstreeks in de backend (met `Bypass-Tunnel-Reminder: true`)
naar een lokale temp-map zodat de browser ze altijd probleemloos en same-origin afspeelt
via `/api/avatar_media/{clip_name}` zonder Localtunnel-blokkades.
"""

from __future__ import annotations

import os
from pathlib import Path
import tempfile
import time
from typing import Any
from urllib.parse import urljoin
import uuid

import httpx

LOCAL_MEDIA_DIR = Path(tempfile.gettempdir()) / "roundtable_avatar_media"
LOCAL_MEDIA_DIR.mkdir(parents=True, exist_ok=True)

MAX_LOCAL_MEDIA_FILES = 32
MAX_LOCAL_MEDIA_AGE_S = 900  # 15 minuten


def cleanup_local_media() -> None:
    """Ruimt oude lokale tijdelijke MP4/MP3 media-bestanden op (behoudt `idle_*.mp4` loops)."""
    LOCAL_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
    now = time.time()
    files = sorted(
        (p for p in LOCAL_MEDIA_DIR.iterdir() if p.is_file() and not p.name.startswith("idle_")),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for idx, path in enumerate(files):
        try:
            age = now - path.stat().st_mtime
            if idx >= MAX_LOCAL_MEDIA_FILES or age > MAX_LOCAL_MEDIA_AGE_S:
                path.unlink(missing_ok=True)
        except OSError:
            pass


def save_local_audio(turn_id: str, audio_bytes: bytes) -> str:
    """Slaat door `edge-tts` gegenereerde MP3 lokaal op en geeft een directe `/api/avatar_media/...` URL terug."""
    cleanup_local_media()
    safe_id = "".join(ch for ch in turn_id if ch.isalnum() or ch in ("-", "_")) or uuid.uuid4().hex[:8]
    filename = f"tts_{safe_id}.mp3"
    out_path = LOCAL_MEDIA_DIR / filename
    out_path.write_bytes(audio_bytes)
    return f"/api/avatar_media/{filename}"


def resolve_local_media_path(clip_name: str) -> Path | None:
    """Geeft het veilige lokale pad terug voor `/api/avatar_media/{clip_name}`."""
    safe_name = Path(clip_name).name
    if not safe_name or safe_name != clip_name:
        return None
    target = LOCAL_MEDIA_DIR / safe_name
    if not target.exists() or not target.is_file():
        return None
    return target


class AvatarWorkerClient:
    """Asynchrone client voor de Google Colab MuseTalk GPU Avatar Worker met lokale MP4-proxy."""

    def __init__(self, worker_url: str | None = None, timeout_seconds: float = 55.0) -> None:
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

    @staticmethod
    def _default_headers() -> dict[str, str]:
        return {
            "Accept": "application/json",
            "User-Agent": "Roundtable/4.1",
            "Bypass-Tunnel-Reminder": "true",
        }

    def get_cached_idle_urls(self, agent_ids: tuple[str, ...] = ("gemini", "claude", "custom")) -> dict[str, str]:
        """Geeft lokale `/api/avatar_media/idle_{id}.mp4` URL's voor reeds gesyncte idle-loops."""
        urls: dict[str, str] = {}
        for aid in agent_ids:
            path = LOCAL_MEDIA_DIR / f"idle_{aid}.mp4"
            if path.exists() and path.stat().st_size > 4096:
                urls[aid] = f"/api/avatar_media/idle_{aid}.mp4?v={int(path.stat().st_mtime)}"
        return urls

    async def sync_idle_videos(
        self,
        agent_ids: tuple[str, ...] = ("gemini", "claude", "custom"),
    ) -> dict[str, str]:
        """Downloadt de levende idle-loops (knipperen/ademen) van Colab naar lokale opslag."""
        if not self.is_configured():
            return {}

        LOCAL_MEDIA_DIR.mkdir(parents=True, exist_ok=True)
        synced: dict[str, str] = {}
        async with httpx.AsyncClient(timeout=15.0, follow_redirects=True) as client:
            for aid in agent_ids:
                url = f"{self.url}/idle/{aid}.mp4"
                try:
                    resp = await client.get(
                        url,
                        headers={
                            "User-Agent": "Roundtable/4.2",
                            "Bypass-Tunnel-Reminder": "true",
                        },
                    )
                    ctype = resp.headers.get("content-type", "").lower()
                    if resp.status_code == 200 and "text/html" not in ctype and len(resp.content) > 4096:
                        out_path = LOCAL_MEDIA_DIR / f"idle_{aid}.mp4"
                        out_path.write_bytes(resp.content)
                        synced[aid] = f"/api/avatar_media/idle_{aid}.mp4?v={int(out_path.stat().st_mtime)}"
                except Exception:
                    continue
        return synced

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
            async with httpx.AsyncClient(timeout=min(self.timeout_seconds, 8.0), follow_redirects=True) as client:
                resp = await client.get(endpoint, headers=self._default_headers())
                ctype = resp.headers.get("content-type", "")
                if "text/html" in ctype.lower():
                    return {
                        "ok": False,
                        "mode": "local",
                        "url": target_url,
                        "message": "Tunnel gaf een HTML-herinneringspagina terug in plaats van JSON.",
                    }
                data = resp.json() if resp.content else {}
                ok = resp.status_code == 200 and data.get("status") == "ok"
                return {
                    "ok": ok,
                    "mode": "colab" if ok else "local",
                    "url": target_url,
                    "worker": data,
                    "message": (
                        f"Colab GPU worker actief ({data.get('renderer', 'MuseTalk')} op {data.get('gpu', {}).get('device', 'GPU')})."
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
        """Rendert op Colab en proxiet de MP4 direct naar `/api/avatar_media/{clip_id}.mp4`."""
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

        async with httpx.AsyncClient(timeout=self.timeout_seconds, follow_redirects=True) as client:
            resp = await client.post(
                endpoint,
                json=payload,
                headers=self._default_headers(),
            )
            resp.raise_for_status()
            data = resp.json()

            if not isinstance(data, dict):
                return None

            remote_video_url = data.get("video_url")
            local_video_url: str | None = None

            if isinstance(remote_video_url, str) and remote_video_url.strip():
                if remote_video_url.startswith("/"):
                    full_remote_url = urljoin(f"{self.url}/", remote_video_url.lstrip("/"))
                else:
                    full_remote_url = remote_video_url

                # Download MP4 rechtstreeks via de backend mét Bypass-Tunnel-Reminder header
                dl_resp = await client.get(
                    full_remote_url,
                    headers={
                        "User-Agent": "Roundtable/4.1",
                        "Bypass-Tunnel-Reminder": "true",
                    },
                )
                dl_resp.raise_for_status()
                dl_ctype = dl_resp.headers.get("content-type", "").lower()
                mp4_bytes = dl_resp.content

                if "text/html" in dl_ctype or len(mp4_bytes) < 2048:
                    raise RuntimeError(
                        f"Ongeldige video-download van Colab (content-type={dl_ctype}, bytes={len(mp4_bytes)})."
                    )

                cleanup_local_media()
                clip_filename = f"{agent_id}_{turn_id}_{uuid.uuid4().hex[:6]}.mp4"
                local_path = LOCAL_MEDIA_DIR / clip_filename
                local_path.write_bytes(mp4_bytes)
                local_video_url = f"/api/avatar_media/{clip_filename}"

        return {
            "source": "colab",
            "mode": "video" if local_video_url else data.get("mode", "frames"),
            "video_url": local_video_url,
            "has_audio": bool(data.get("has_audio", bool(local_video_url and audio_base64))),
            "frames": data.get("frames") or [],
            "fps": data.get("fps", 25),
            "duration_ms": data.get("duration_ms"),
            "renderer": data.get("renderer", "musetalk-colab"),
        }
