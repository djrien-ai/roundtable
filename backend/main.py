"""FastAPI-server voor Roundtable v3: Dual-Track Providers, Neurale edge-tts, Audio-Lock & Colab Bridge."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from backend.orchestrator import PanelOrchestrator, TurnBusyError
from backend.tts import NeuralTTSService, TTSUnavailableError

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="Roundtable",
    description="Lokale Teams-stijl gespreksregisseur met Dual-Track LLM providers (CLI/API/Ollama), neurale edge-tts stemmen, audio-lock en Colab GPU avatar-brug.",
    version="3.0.0",
)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

orchestrator = PanelOrchestrator()
tts_service = NeuralTTSService()


class SettingsPayload(BaseModel):
    avatar_worker_url: str | None = None
    tts: dict[str, Any] | None = None
    providers: dict[str, dict[str, Any]] | None = None
    # Backward-compat platte velden
    gemini_api_key: str | None = None
    gemini_oauth_token: str | None = None
    anthropic_api_key: str | None = None
    claude_oauth_token: str | None = None


class AvatarTestPayload(BaseModel):
    url: str | None = None


class TTSRequestPayload(BaseModel):
    text: str
    speaker: str = "gemini"
    voice: str | None = None
    language: str | None = None
    rate: str | float | None = None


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


@app.get("/")
async def serve_index() -> FileResponse:
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
async def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "version": "3.0.0",
        "mode": orchestrator.get_panel_mode(),
        "avatar_mode": orchestrator.avatar_bridge.mode,
        "avatar_worker_url": orchestrator.avatar_bridge.url,
        "enabled_agents": orchestrator.get_enabled_agent_ids(),
        "messages": len(orchestrator.timeline),
        "is_busy": orchestrator.is_busy,
    }


@app.get("/api/providers/status")
async def providers_status() -> dict[str, Any]:
    """Automatische detectie van lokale CLI-tools (`gemini`, `claude`), `.env` keys en lokale Ollama."""
    return await orchestrator.get_providers_status()


@app.get("/api/settings")
async def get_settings() -> dict[str, Any]:
    return orchestrator.get_settings()


@app.post("/api/settings")
async def update_settings(payload: SettingsPayload) -> dict[str, Any]:
    updates = payload.model_dump(exclude_none=True)
    updated = orchestrator.update_settings(updates, persist=True)
    await manager.broadcast(orchestrator.get_state())
    return {"status": "ok", "settings": updated}


@app.post("/api/avatar-worker/test")
async def test_avatar_worker(payload: AvatarTestPayload) -> dict[str, Any]:
    return await orchestrator.avatar_bridge.check_health(url_override=payload.url)


@app.get("/api/tts/voices")
async def get_tts_voices() -> dict[str, Any]:
    return NeuralTTSService.get_catalog()


@app.post("/api/tts")
async def synthesize_tts(payload: TTSRequestPayload) -> Response:
    """Genereert natuurlijke neurale spraak (audio/mpeg) via Microsoft `edge-tts`."""
    language = payload.language or orchestrator.tts_settings.get("language", "nl")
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
    """Centraal WebSocket-kanaal voor berichten, beurtverdeling, audio-lock en status."""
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


async def _handle_user_message(websocket: WebSocket, payload: dict[str, Any]) -> None:
    text = str(payload.get("text", "")).strip()
    if not text:
        await websocket.send_json(
            {"type": "error", "message": "Typ of spreek eerst een bericht in."}
        )
        return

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
            {"type": "speaker_pulse", "speaker": "user", "duration_ms": 1100}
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
            await orchestrator.run_round(
                manager.broadcast,
                order=orchestrator.get_enabled_agent_ids(),
                wait_for_speech=wait_for_speech,
            )
        else:
            await websocket.send_json(
                {
                    "type": "error",
                    "message": f"Ongeldig beurtdoel: '{target}'.",
                }
            )
    except asyncio.CancelledError:
        orchestrator.cancel_active_speech()
        raise
    except (TurnBusyError, ValueError) as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
    except Exception as exc:
        await websocket.send_json(
            {"type": "error", "message": f"Fout tijdens beurt: {exc}"}
        )


async def _handle_reset() -> None:
    global active_turn_task
    orchestrator.cancel_active_speech()

    if active_turn_task and not active_turn_task.done():
        active_turn_task.cancel()
        try:
            await active_turn_task
        except (asyncio.CancelledError, Exception):
            pass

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
