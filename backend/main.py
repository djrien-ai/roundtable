"""FastAPI-server met WebSocket-endpoint voor het AI-discussiepanel."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from backend.orchestrator import PanelOrchestrator, TurnBusyError

BASE_DIR = Path(__file__).resolve().parent.parent
FRONTEND_DIR = BASE_DIR / "frontend"

app = FastAPI(
    title="AI Discussiepanel",
    description="Lokale gespreksregisseur met gestructureerde beurtverdeling voor AI-agents.",
    version="1.0.0",
)

app.mount("/static", StaticFiles(directory=str(FRONTEND_DIR)), name="static")

orchestrator = PanelOrchestrator()


class ConnectionManager:
    """Beheert actieve WebSocket-verbindingen en broadcast events naar alle clients."""

    def __init__(self) -> None:
        self._connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self._connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self._connections.discard(websocket)

    async def broadcast(self, payload: dict[str, Any]) -> None:
        stale: list[WebSocket] = []
        for ws in list(self._connections):
            try:
                await ws.send_json(payload)
            except Exception:
                stale.append(ws)
        for ws in stale:
            self._connections.discard(ws)


manager = ConnectionManager()
background_tasks: set[asyncio.Task[Any]] = set()


def _spawn_task(coro: Any) -> None:
    task = asyncio.create_task(coro)
    background_tasks.add(task)
    task.add_done_callback(background_tasks.discard)


@app.get("/")
async def serve_index() -> FileResponse:
    """Levert de Teams-achtige webinterface."""
    return FileResponse(FRONTEND_DIR / "index.html")


@app.get("/api/health")
async def health_check() -> dict[str, Any]:
    """Eenvoudige healthcheck voor status en startscript."""
    return {
        "status": "ok",
        "mode": orchestrator.get_panel_mode(),
        "messages": len(orchestrator.timeline),
        "is_busy": orchestrator.is_busy,
    }


@app.websocket("/ws")
async def panel_websocket(websocket: WebSocket) -> None:
    """Centraal WebSocket-kanaal voor berichten, beurtverdeling en live sprekersstatus."""
    await manager.connect(websocket)
    await websocket.send_json(orchestrator.get_state())

    try:
        while True:
            payload = await websocket.receive_json()
            action = payload.get("action")

            if action == "user_message":
                await _handle_user_message(websocket, payload)
            elif action == "request_turn":
                _spawn_task(_handle_request_turn(websocket, payload))
            elif action == "reset":
                await _handle_reset(websocket)
            elif action == "ping":
                await websocket.send_json({"type": "pong"})
            else:
                await websocket.send_json(
                    {
                        "type": "error",
                        "message": f"Onbekende actie: {action}",
                    }
                )
    except WebSocketDisconnect:
        manager.disconnect(websocket)
    except Exception:
        manager.disconnect(websocket)


async def _handle_user_message(websocket: WebSocket, payload: dict[str, Any]) -> None:
    text = str(payload.get("text", "")).strip()
    if not text:
        await websocket.send_json(
            {"type": "error", "message": "Typ eerst een bericht voordat je verzendt."}
        )
        return

    entry = orchestrator.add_user_message(text)
    await manager.broadcast({"type": "message", "entry": entry.to_dict()})

    # Laat de deelnemerskaart van de gebruiker kort oplichten bij het insturen van een bericht.
    if not orchestrator.is_busy:
        await manager.broadcast(
            {"type": "speaker_pulse", "speaker": "user", "duration_ms": 950}
        )


async def _handle_request_turn(websocket: WebSocket, payload: dict[str, Any]) -> None:
    target = str(payload.get("target", "")).lower().strip()

    try:
        if target in ("gemini", "claude"):
            await orchestrator.run_agent_turn(target, manager.broadcast)
        elif target == "round":
            await orchestrator.run_round(manager.broadcast, order=["gemini", "claude"])
        else:
            await websocket.send_json(
                {
                    "type": "error",
                    "message": f"Ongeldig beurtdoel: '{target}'. Kies gemini, claude of round.",
                }
            )
    except TurnBusyError as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
    except Exception as exc:
        await websocket.send_json(
            {"type": "error", "message": f"Fout tijdens beurt: {exc}"}
        )


async def _handle_reset(websocket: WebSocket) -> None:
    try:
        orchestrator.reset()
        await manager.broadcast(orchestrator.get_state())
        await manager.broadcast(
            {
                "type": "notice",
                "level": "info",
                "message": "Gesprekstijdlijn gewist. Klaar voor een nieuw onderwerp.",
            }
        )
    except TurnBusyError as exc:
        await websocket.send_json({"type": "error", "message": str(exc)})
