#!/usr/bin/env python3
"""Startscript voor het lokale AI-discussiepanel.

Start de FastAPI-server via Uvicorn en opent automatisch de webinterface in de browser.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import socket
import sys
import threading
import time
import webbrowser

ROOT_DIR = Path(__file__).resolve().parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))


def _wait_and_open_browser(host: str, port: int, url: str, timeout: float = 8.0) -> None:
    """Wacht tot de lokale server luistert en opent daarna de browser."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                webbrowser.open(url)
                return
        except OSError:
            time.sleep(0.15)


def main() -> None:
    parser = argparse.ArgumentParser(description="Start het lokale AI-discussiepanel.")
    parser.add_argument("--host", default=os.getenv("HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.getenv("PORT", "8000")))
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="Open de browser niet automatisch bij het opstarten.",
    )
    parser.add_argument(
        "--reload",
        action="store_true",
        help="Schakel Uvicorn auto-reload in voor ontwikkeling.",
    )
    args = parser.parse_args()

    try:
        import uvicorn
    except ImportError:
        print("Fout: vereiste pakketten (fastapi/uvicorn) zijn nog niet geïnstalleerd.")
        print("Installeer ze eerst met:")
        print("  pip install -r requirements.txt")
        sys.exit(1)

    url = f"http://{args.host}:{args.port}"
    print(f"AI Discussiepanel wordt gestart op {url}")
    print("Druk op Ctrl+C om de server te stoppen.\n")

    if not args.no_browser:
        threading.Thread(
            target=_wait_and_open_browser,
            args=(args.host, args.port, url),
            daemon=True,
        ).start()

    uvicorn.run(
        "backend.main:app",
        host=args.host,
        port=args.port,
        reload=args.reload,
        log_level="info",
    )


if __name__ == "__main__":
    main()
