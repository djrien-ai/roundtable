"""FastAPI-server voor Roundtable v4: Webcam/Portret-uploads, Colab MuseTalk Bridge, Neurale TTS, Auto-Flow & Barge-in."""

from __future__ import annotations

import asyncio
from datetime import datetime
from contextlib import asynccontextmanager
from io import BytesIO
from pathlib import Path
from typing import Any

from fastapi import FastAPI, File, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps
from pydantic import BaseModel

from backend.avatar_bridge import resolve_local_media_path
from backend.director import CACHE_DIR as DIRECTOR_CACHE_DIR, DirectorService
from backend.orchestrator import AVATARS_DIR, PanelOrchestrator, TurnBusyError
from backend.tts import NeuralTTSService, TTSUnavailableError

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

@asynccontextmanager
async def _lifespan(_app: FastAPI):
    # Synchroniseer bij opstart direct de levende Colab idle-loops (knipperen/ademen) op de achtergrond
    if orchestrator.avatar_bridge.is_configured():
        asyncio.create_task(_sync_idle_loops_and_broadcast())
    yield


app = FastAPI(
    title="Roundtable",
    description="Teams-stijl AI-discussiepanel met live webcam, streaming LLM, Gemini karakterstemmen, levende avatar-loops, Auto-Flow & Barge-in.",
    version="5.0.0",
    lifespan=_lifespan,
)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")
DIRECTOR_CACHE_DIR.mkdir(parents=True, exist_ok=True)
app.mount("/director_media", StaticFiles(directory=str(DIRECTOR_CACHE_DIR)), name="director_media")

tts_service = NeuralTTSService()
orchestrator = PanelOrchestrator(tts_service=tts_service)


class SettingsPayload(BaseModel):
    avatar_worker_url: str | None = None
    scenario: str | None = None
    voice_engine: str | None = None
    avatar_engine: str | None = None
    gemini_voices: dict[str, dict[str, str]] | None = None
    kokoro_voices: dict[str, dict[str, Any]] | None = None
    tts: dict[str, Any] | None = None
    providers: dict[str, dict[str, Any]] | None = None
    gemini_api_key: str | None = None
    gemini_oauth_token: str | None = None
    anthropic_api_key: str | None = None
    claude_oauth_token: str | None = None


class DirectorRenderPayload(BaseModel):
    script: str
    voice: str = "auto"  # auto (Gemini TTS -> Kokoro) | kokoro


class VoicePreviewPayload(BaseModel):
    agent: str
    voice: str | None = None
    style: str | None = None
    engine: str | None = None
    speed: float | None = None


class AvatarTestPayload(BaseModel):
    url: str | None = None


class TTSRequestPayload(BaseModel):
    text: str
    speaker: str = "gemini"
    voice: str | None = None
    language: str | None = None
    rate: str | float | None = None
    scenario: str | None = None


class ConnectionManager:
    """Beheert actieve WebSocket-verbindingen en broadcast events naar alle clients."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    @property
    def has_connections(self) -> bool:
        return len(self._connections) > 0

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)
        if not self._connections:
            orchestrator.cancel_active_speech()

    async def broadcast(self, payload: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self.disconnect(ws)


manager = ConnectionManager()
director = DirectorService(orchestrator)
active_turn_task: asyncio.Task[Any] | None = None


def _start_turn_task(coro: Any) -> None:
    global active_turn_task
    task = asyncio.create_task(coro)
    if active_turn_task is None or active_turn_task.done():
        active_turn_task = task

    def _clear(finished: asyncio.Task[Any]) -> None:
        global active_turn_task
        if active_turn_task is finished:
            active_turn_task = None

    task.add_done_callback(_clear)


async def _cancel_active_turn() -> None:
    """Annuleert de lopende beurt/ronde en ontgrendelt de audio-lock schoon."""
    global active_turn_task
    orchestrator.cancel_active_speech()
    if active_turn_task and not active_turn_task.done():
        active_turn_task.cancel()
        try:
            await active_turn_task
        except (asyncio.CancelledError, Exception):
            pass
    active_turn_task = None


async def _sync_idle_loops_and_broadcast() -> dict[str, str]:
    """Haalt de knipperende/bewegende idle-loops van Colab binnen en ververst verbonden clients."""
    if not orchestrator.uses_colab:
        return {}
    synced = await orchestrator.avatar_bridge.sync_idle_videos(tuple(orchestrator.agents.keys()))
    if synced:
        print(f"[AVATAR] Levende Colab idle-loops gesynchroniseerd: {list(synced.keys())}", flush=True)
        await manager.broadcast(orchestrator.get_state())
    return synced


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
async def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": "5.0.0",
        "scenario": orchestrator.scenario,
        "mode": orchestrator.get_panel_mode(),
        "avatar_mode": orchestrator.avatar_mode,
        "voice_engine": orchestrator.effective_voice_engine,
        "avatar_worker_url": orchestrator.avatar_bridge.url,
        "enabled_agents": orchestrator.get_enabled_agent_ids(),
        "messages": len(orchestrator.timeline),
        "is_busy": orchestrator.is_busy,
    }


@app.get("/api/providers/status")
async def providers_status() -> dict[str, Any]:
    return await orchestrator.get_providers_status()


@app.get("/api/avatars")
async def list_avatars() -> dict[str, Any]:
    """Geeft de huidige portret-URL's uit `frontend/assets/avatars/` terug."""
    return {"avatars": orchestrator.get_avatar_assets()}


@app.post("/api/avatars/upload/{agent_id}")
async def upload_avatar(agent_id: str, file: UploadFile = File(...)) -> dict[str, Any]:
    """Uploadt en normaliseert een eigen fotorealistisch portret naar `frontend/assets/avatars/{agent_id}.jpg`."""
    normalized_id = agent_id.lower().strip()
    if normalized_id not in orchestrator.agents:
        raise HTTPException(status_code=400, detail=f"Onbekende agent: {agent_id}")

    raw_bytes = await file.read()
    if not raw_bytes or len(raw_bytes) > 12 * 1024 * 1024:
        raise HTTPException(status_code=400, detail="Bestand is leeg of groter dan 12 MB.")

    try:
        with Image.open(BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGB")
            img.thumbnail((1280, 1280), Image.Resampling.LANCZOS)
            AVATARS_DIR.mkdir(parents=True, exist_ok=True)
            out_path = AVATARS_DIR / f"{normalized_id}.jpg"
            img.save(out_path, format="JPEG", quality=90, optimize=True)
    except Exception as exc:
        raise HTTPException(status_code=400, detail=f"Ongeldig afbeeldingsbestand: {exc}") from exc

    await manager.broadcast(orchestrator.get_state())
    assets = orchestrator.get_avatar_assets()
    return {
        "status": "ok",
        "agent_id": normalized_id,
        "avatar": assets.get(normalized_id),
    }


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return orchestrator.get_settings()


@app.post("/api/settings")
async def update_settings(payload: SettingsPayload) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    updated = orchestrator.update_settings(updates, persist=True)
    await manager.broadcast(orchestrator.get_state())
    if orchestrator.avatar_bridge.is_configured():
        asyncio.create_task(_sync_idle_loops_and_broadcast())
    return {"status": "ok", "settings": updated}


@app.get("/api/progress")
async def get_progress() -> dict[str, Any]:
    return orchestrator.player_progress


@app.post("/api/progress")
async def set_progress(payload: dict[str, Any]) -> dict[str, Any]:
    return orchestrator.update_player_progress(payload)


@app.get("/api/director")
async def director_state() -> dict[str, Any]:
    return director.state()


@app.post("/api/director/render")
async def director_render(payload: DirectorRenderPayload) -> dict[str, Any]:
    try:
        director.start_render(payload.script, manager.broadcast, voice=payload.voice)
    except (ValueError, RuntimeError) as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return director.state()


@app.post("/api/voice_preview")
async def voice_preview(payload: VoicePreviewPayload) -> Response:
    """Korte stemproef via Gemini Live (WAV), voor de stemkiezer in Instellingen."""
    try:
        wav = await orchestrator.preview_voice(
            payload.agent, payload.voice, payload.style, engine=payload.engine, speed=payload.speed
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=503, detail=f"Stemproef mislukt: {exc}") from exc
    return Response(content=wav, media_type="audio/wav")


@app.get("/api/avatar_media/{clip_name}")
async def serve_proxied_avatar_media(clip_name: str) -> FileResponse:
    """Serveert lokaal geproxiede Colab MP4-video's en gecachte edge-tts MP3's (same-origin, zonder Localtunnel-blokkade)."""
    media_path = resolve_local_media_path(clip_name)
    if not media_path:
        raise HTTPException(status_code=404, detail="Mediabestand niet gevonden of verlopen.")
    media_type = "audio/mpeg" if media_path.suffix.lower() == ".mp3" else "video/mp4"
    return FileResponse(media_path, media_type=media_type)


@app.post("/api/avatar-worker/test")
async def test_avatar_worker(payload: AvatarTestPayload) -> dict[str, Any]:
    res = await orchestrator.avatar_bridge.check_health(url_override=payload.url)
    if res.get("ok") and not payload.url:
        asyncio.create_task(_sync_idle_loops_and_broadcast())
    return res


@app.get("/api/tts/voices")
async def get_tts_voices() -> dict[str, Any]:
    return NeuralTTSService.get_catalog()


@app.post("/api/tts")
async def synthesize_tts(payload: TTSRequestPayload) -> Response:
    """Genereert natuurlijke neurale spraak (audio/mpeg) via Microsoft `edge-tts`."""
    scenario = payload.scenario or orchestrator.scenario
    language = (
        "en"
        if scenario in ("gta_vi", "boardroom")
        else (payload.language or orchestrator.tts_settings.get("language", "nl"))
    )
    rate = payload.rate if payload.rate is not None else orchestrator.tts_settings.get("rate", "+5%")
    configured_voices = orchestrator.tts_settings.get("voices", {})

    try:
        audio_bytes, voice_used = await tts_service.synthesize(
            text=payload.text,
            speaker=payload.speaker,
            language=language,
            voice_override=payload.voice,
            configured_voices=configured_voices,
            rate=rate,
            scenario=scenario,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except TTSUnavailableError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return Response(
        content=audio_bytes,
        media_type="audio/mpeg",
        headers={
            "X-TTS-Voice": voice_used,
            "Cache-Control": "no-store",
        },
    )


@app.websocket("/ws")
async def panel_websocket(websocket: WebSocket) -> None:
    """Centraal WebSocket-kanaal voor berichten, Auto-Flow, Barge-in (`interrupt`) en audio-lock."""
    await manager.connect(websocket)
    await websocket.send_json(orchestrator.get_state())

    try:
        while True:
            payload = await websocket.receive_json()
            action = payload.get("action")

            if action == "user_message":
                await _handle_user_message(websocket, payload)
            elif action == "request_turn":
                _start_turn_task(_handle_request_turn(websocket, payload))
            elif action == "speech_done":
                turn_id = payload.get("turn_id")
                orchestrator.confirm_speech_done(str(turn_id) if turn_id else None)
            elif action == "interrupt":
                _session_log("interrupt", speaker=payload.get("speaker"), heard=payload.get("heard_text"))
                await _handle_interrupt()
                orchestrator.apply_interruption(payload.get("speaker"), str(payload.get("heard_text") or ""))
            elif action == "set_scenario":
                new_scenario = str(payload.get("scenario", "")).strip()
                if new_scenario in ("standard", "gta_vi", "boardroom"):
                    orchestrator.update_settings({"scenario": new_scenario}, persist=True)
                    await manager.broadcast(orchestrator.get_state())
                    label = {
                        "gta_vi": "GTA VI, Vice City (Jason & Lucia)",
                        "boardroom": "AI Advisory Board (Maya & Daniel)",
                    }.get(new_scenario, "Standard AI (Dutch/English)")
                    await manager.broadcast(
                        {
                            "type": "notice",
                            "level": "info",
                            "message": f"Scenario gewijzigd naar: {label}",
                        }
                    )
            elif action == "update_settings":
                updates = payload.get("settings")
                if isinstance(updates, dict):
                    orchestrator.update_settings(updates, persist=True)
                    await manager.broadcast(orchestrator.get_state())
                    await manager.broadcast(
                        {
                            "type": "notice",
                            "level": "info",
                            "message": "Instellingen lokaal opgeslagen.",
                        }
                    )
            elif action in ("reset", "hangup"):
                await _handle_reset()
            elif action == "ping":
                await websocket.send_json({"type": "pong"})
            else:
                await websocket.send_json(
                    {"type": "error", "message": f"Onbekende actie: {action}"}
                )
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


_SESSION_LOG = Path(__file__).resolve().parent.parent / "logs" / "session.log"


def _session_log(event: str, **data: Any) -> None:
    """Korte gesprekslog (lokaal, git-ignored) om haperingen achteraf te kunnen nalezen."""
    try:
        _SESSION_LOG.parent.mkdir(exist_ok=True)
        stamp = datetime.now().strftime("%H:%M:%S.%f")[:-3]
        details = " ".join(f"{k}={v!r}" for k, v in data.items())
        with _SESSION_LOG.open("a", encoding="utf-8") as fh:
            fh.write(f"{stamp} {event} {details}\n")
    except Exception:
        pass


async def _handle_user_message(websocket: WebSocket, payload: dict[str, Any]) -> None:
    text = str(payload.get("text", "")).strip()
    if not text:
        await websocket.send_json(
            {"type": "error", "message": "Typ of spreek eerst een bericht in."}
        )
        return

    # Als de gebruiker een nieuw bericht stuurt terwijl er nog een ronde loopt (barge-in via tekst/mic),
    # breek dan eerst netjes de lopende ronde af.
    if orchestrator.is_busy and payload.get("auto_round"):
        await _handle_interrupt(silent=True)

    _session_log("user", text=text, busy=orchestrator.is_busy, auto_round=bool(payload.get("auto_round")))
    entry = orchestrator.add_user_message(text)
    await manager.broadcast(
        {
            "type": "message",
            "entry": entry.to_dict(),
            "await_speech": False,
        }
    )

    if not orchestrator.is_busy:
        await manager.broadcast(
            {"type": "speaker_pulse", "speaker": "user", "duration_ms": 950}
        )

    if payload.get("auto_round"):
        _start_turn_task(
            _handle_request_turn(
                websocket,
                {
                    "target": "round",
                    "wait_for_speech": bool(payload.get("wait_for_speech", True)),
                },
            )
        )


async def _handle_request_turn(websocket: WebSocket, payload: dict[str, Any]) -> None:
    target = str(payload.get("target", "")).lower().strip()
    wait_for_speech = bool(payload.get("wait_for_speech", True)) and manager.has_connections

    try:
        if target in orchestrator.agents:
            await orchestrator.run_agent_turn(
                target,
                manager.broadcast,
                wait_for_speech=wait_for_speech,
            )
        elif target == "round":
            smart_order = orchestrator.resolve_round_order()
            _session_log("round", order=smart_order)
            await orchestrator.run_round(
                manager.broadcast,
                order=smart_order,
                wait_for_speech=wait_for_speech,
            )
        else:
            await websocket.send_json(
                {"type": "error", "message": f"Ongeldig beurtdoel: '{target}'."}
            )
    except asyncio.CancelledError:
        orchestrator.cancel_active_speech()
        raise
    except (TurnBusyError, ValueError) as exc:
        _session_log("turn_error", error=str(exc))
        await websocket.send_json({"type": "error", "message": str(exc)})
    except Exception as exc:
        _session_log("turn_exception", error=repr(exc))
        await websocket.send_json(
            {"type": "error", "message": f"Fout tijdens beurt: {exc}"}
        )


async def _handle_interrupt(silent: bool = False) -> None:
    """Barge-in: stopt lopende audio/video en geeft beurt + audio-lock direct vrij zonder geschiedenis te wissen."""
    await _cancel_active_turn()
    orchestrator.active_speaker = None
    orchestrator.active_phase = None

    await manager.broadcast({"type": "stop_speech"})
    await manager.broadcast(
        {
            "type": "speaker_state",
            "speaker": None,
            "phase": None,
            "is_busy": False,
        }
    )
    await manager.broadcast({"type": "interrupted"})
    if not silent:
        await manager.broadcast(
            {
                "type": "notice",
                "level": "info",
                "message": "Onderbroken (Barge-in) — jij hebt direct het woord.",
            }
        )


async def _handle_reset() -> None:
    await _cancel_active_turn()
    orchestrator.reset(force=True)
    await manager.broadcast({"type": "stop_speech"})
    await manager.broadcast(orchestrator.get_state())
    await manager.broadcast(
        {
            "type": "notice",
            "level": "info",
            "message": "Sessie beëindigd en gewist. Klaar voor een nieuwe roundtable.",
        }
    )
