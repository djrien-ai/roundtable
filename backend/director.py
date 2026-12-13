"""Director Mode: vooraf gerenderde, gescripte dialogen voor een glitchvrije opname.

Werking:
1. Je schrijft een kort script (YOU / JASON / LUCIA-regels) in de app.
2. "Render" maakt per AI-regel:
   - de stem (exacte tekst): Gemini TTS (beste kwaliteit, roteert over de gratis modellen)
     met Kokoro (lokaal, onbeperkt) als terugval;
   - de video: echte lip-sync op de Colab GPU-worker (LatentSync) bovenop de praat-loop
     (`<id>_talk.mp4`, bv. Veo) of het portret. Zonder worker: lokaal de praat-loop +
     audio samengevoegd (levend, maar geen exacte lip-sync).
3. Alles komt in `director_cache/<script_id>/` en de browser laadt het vooraf in, zodat
   elke reactie tijdens de opname direct (<0,3s) start.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import asdict, dataclass, field
import json
from pathlib import Path
import re
import subprocess
import time
from typing import Any
import wave

import httpx

BASE_DIR = Path(__file__).resolve().parent.parent
CACHE_DIR = BASE_DIR / "director_cache"
AVATARS_DIR = BASE_DIR / "frontend" / "assets" / "avatars"

SPEAKER_ALIASES = {
    "you": "user", "jij": "user", "me": "user", "host": "user", "user": "user",
    "jason": "gemini", "gemini": "gemini", "jase": "gemini",
    "lucia": "claude", "claude": "claude", "luce": "claude",
}
LINE_RE = re.compile(r"^\s*([A-Za-z]+)\s*[:\-–]\s*(.+?)\s*$")

DEFAULT_SCRIPT = """YOU: Alright crew, the cartel wants their cash moved through the marina on Saturday. Jason, you in?
JASON: Look, man... marina's crawling with cops this time of year. That's a whole lotta heat for one bag of money.
LUCIA: Oh, come on, Jase! Cops at a yacht party are too busy drinking champagne to notice two more guests.
YOU: Lucia, how do we get in?
LUCIA: Easy. I know the caterer. We walk in with the trays, we walk out with the money. Nobody looks twice at the help.
JASON: Yeah... and if it goes sideways, I'm parking the boat on the south dock. Engine running.
"""

Emit = Callable[[dict[str, Any]], Awaitable[None]]


@dataclass
class ScriptLine:
    index: int
    speaker: str  # "user" | "gemini" | "claude"
    text: str
    status: str = "pending"  # pending | rendering | ready | error
    clip: str = ""  # bestandsnaam in de cachemap (mp4 of wav)
    kind: str = ""  # "lipsync" | "loop" | "audio"
    duration: float = 0.0
    error: str = ""


@dataclass
class DirectorScript:
    script_id: str
    raw: str
    lines: list[ScriptLine] = field(default_factory=list)
    rendered_at: float = 0.0

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for line in data["lines"]:
            line["url"] = f"/director_media/{self.script_id}/{line['clip']}" if line["clip"] else ""
        return data


def parse_script(raw: str) -> list[ScriptLine]:
    lines: list[ScriptLine] = []
    for row in (raw or "").splitlines():
        match = LINE_RE.match(row)
        if not match:
            continue
        speaker = SPEAKER_ALIASES.get(match.group(1).lower())
        if not speaker:
            continue
        lines.append(ScriptLine(index=len(lines), speaker=speaker, text=match.group(2)))
    return lines


def script_id_for(raw: str) -> str:
    import hashlib

    return hashlib.sha1(raw.strip().encode("utf-8")).hexdigest()[:12]


def _ffmpeg() -> str:
    import imageio_ffmpeg

    return imageio_ffmpeg.get_ffmpeg_exe()


def _write_wav(path: Path, pcm: bytes, rate: int = 24000) -> float:
    with wave.open(str(path), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(rate)
        wav.writeframes(pcm)
    return len(pcm) / (2 * rate)


def base_video_for(agent_id: str, workdir: Path) -> Path:
    """Praat-loop als basis; anders een stilstaande video van het portret."""
    talk = AVATARS_DIR / f"{agent_id}_talk.mp4"
    if talk.exists():
        return talk
    still = workdir / f"still_{agent_id}.mp4"
    if not still.exists():
        portrait = AVATARS_DIR / f"{agent_id}.jpg"
        subprocess.run(
            [
                _ffmpeg(), "-y", "-nostdin", "-loglevel", "error", "-loop", "1", "-i", str(portrait),
                "-vf", "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,fps=25",
                "-t", "6", "-pix_fmt", "yuv420p", "-c:v", "libx264", str(still),
            ],
            check=True,
        )
    return still


def mux_loop_with_audio(base_video: Path, wav_path: Path, out_path: Path) -> None:
    """Lokale terugval: praat-loop herhalen tot de audio op is, audio eronder."""
    subprocess.run(
        [
            _ffmpeg(), "-y", "-nostdin", "-loglevel", "error",
            "-stream_loop", "-1", "-i", str(base_video), "-i", str(wav_path),
            "-map", "0:v", "-map", "1:a", "-shortest",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "160k", "-movflags", "+faststart", str(out_path),
        ],
        check=True,
    )


class DirectorService:
    def __init__(self, orchestrator: Any) -> None:
        self.orch = orchestrator
        CACHE_DIR.mkdir(parents=True, exist_ok=True)
        self.current: DirectorScript | None = None
        self.render_task: asyncio.Task | None = None
        self._load_latest()

    # ---------- opslag ----------
    def _manifest_path(self, script_id: str) -> Path:
        return CACHE_DIR / script_id / "script.json"

    def _save(self, script: DirectorScript) -> None:
        folder = CACHE_DIR / script.script_id
        folder.mkdir(parents=True, exist_ok=True)
        self._manifest_path(script.script_id).write_text(
            json.dumps(asdict(script), indent=2, ensure_ascii=False), encoding="utf-8"
        )
        (CACHE_DIR / "latest.txt").write_text(script.script_id, encoding="utf-8")

    def _load_latest(self) -> None:
        latest = CACHE_DIR / "latest.txt"
        if not latest.exists():
            return
        path = self._manifest_path(latest.read_text(encoding="utf-8").strip())
        if not path.exists():
            return
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            self.current = DirectorScript(
                script_id=data["script_id"],
                raw=data["raw"],
                lines=[ScriptLine(**line) for line in data["lines"]],
                rendered_at=data.get("rendered_at", 0.0),
            )
        except (OSError, ValueError, KeyError, TypeError):
            self.current = None

    def state(self) -> dict[str, Any]:
        return {
            "script": self.current.to_dict() if self.current else None,
            "default_script": DEFAULT_SCRIPT,
            "rendering": bool(self.render_task and not self.render_task.done()),
            "worker_url": self.orch.avatar_bridge.url,
        }

    # ---------- renderen ----------
    def start_render(self, raw: str, emit: Emit, voice: str = "auto") -> DirectorScript:
        if self.render_task and not self.render_task.done():
            raise RuntimeError("Er wordt al gerenderd. Wacht tot dat klaar is.")
        lines = parse_script(raw)
        if not any(line.speaker != "user" for line in lines):
            raise ValueError("Het script bevat geen JASON- of LUCIA-regels.")
        script_id = script_id_for(raw + voice)
        previous = None
        if self.current and self.current.script_id == script_id:
            previous = {(l.index, l.text): l for l in self.current.lines}
        if previous:
            for line in lines:
                old = previous.get((line.index, line.text))
                if old and old.status == "ready" and (CACHE_DIR / script_id / old.clip).exists():
                    line.status, line.clip, line.kind, line.duration = old.status, old.clip, old.kind, old.duration
        script = DirectorScript(script_id=script_id, raw=raw, lines=lines)
        self.current = script
        self._save(script)
        self.render_task = asyncio.create_task(self._render_all(script, emit, voice))
        return script

    async def _progress(self, emit: Emit, script: DirectorScript, message: str = "") -> None:
        self._save(script)
        await emit({"type": "director_state", **self.state(), "message": message})

    async def _render_all(self, script: DirectorScript, emit: Emit, voice: str) -> None:
        folder = CACHE_DIR / script.script_id
        folder.mkdir(parents=True, exist_ok=True)
        worker_ok = False
        if self.orch.avatar_bridge.is_configured():
            health = await self.orch.avatar_bridge.check_health()
            worker_ok = bool(health.get("ok")) and "lipsync" in json.dumps(health.get("worker", {})).lower()
        await self._progress(
            emit,
            script,
            "Colab lip-sync worker gevonden: echte lip-sync wordt gerenderd."
            if worker_ok
            else "Geen Colab lip-sync worker: clips worden lokaal gemaakt (praat-loop + stem).",
        )

        for line in script.lines:
            if line.speaker == "user" or line.status == "ready":
                continue
            line.status = "rendering"
            line.error = ""
            await self._progress(emit, script)
            try:
                wav_path = folder / f"line_{line.index:02d}.wav"
                line.duration = await self._render_voice(line, wav_path, voice)
                base = await asyncio.to_thread(base_video_for, line.speaker, folder)
                mp4_path = folder / f"line_{line.index:02d}.mp4"
                if worker_ok:
                    try:
                        await self._render_lipsync(base, wav_path, mp4_path)
                        line.kind = "lipsync"
                    except Exception as exc:  # noqa: BLE001 - lokale terugval
                        await emit({"type": "notice", "level": "warning", "message": f"Lip-sync regel {line.index + 1} mislukt ({exc}); lokale clip gebruikt."})
                        await asyncio.to_thread(mux_loop_with_audio, base, wav_path, mp4_path)
                        line.kind = "loop"
                else:
                    await asyncio.to_thread(mux_loop_with_audio, base, wav_path, mp4_path)
                    line.kind = "loop"
                line.clip = mp4_path.name
                line.status = "ready"
            except Exception as exc:  # noqa: BLE001
                line.status = "error"
                line.error = str(exc)[:300]
            await self._progress(emit, script)

        script.rendered_at = time.time()
        done = sum(1 for l in script.lines if l.status == "ready")
        total = sum(1 for l in script.lines if l.speaker != "user")
        await self._progress(emit, script, f"Director Mode klaar: {done}/{total} clips gerenderd.")

    async def _render_voice(self, line: ScriptLine, wav_path: Path, voice: str) -> float:
        """Exacte tekst inspreken. 'auto' = Gemini TTS (rotatie gratis modellen) -> Kokoro."""
        if voice in ("auto", "gemini"):
            tts = self.orch.gemini_tts
            gemini_voice, style = tts.resolve_voice(line.speaker, self.orch.scenario, self.orch.gemini_voice_overrides)
            for model in ("gemini-3.8-flash-tts", "gemini-3.1-flash-tts-preview", "gemini-3.8-flash-lite-tts"):
                try:
                    pcm = b""
                    tts._cooldown_until = 0.0  # cooldown geldt per model; hier proberen we elk model
                    async for chunk in tts.stream_pcm(line.text, gemini_voice, style, model=model):
                        pcm += chunk
                    if pcm:
                        return _write_wav(wav_path, pcm)
                except Exception:  # noqa: BLE001 - volgende model / Kokoro
                    continue
        k_voice, k_speed = self.orch.kokoro.resolve(line.speaker, self.orch.kokoro_overrides)
        pcm = await self.orch.kokoro.synthesize_pcm(line.text, k_voice, k_speed)
        return _write_wav(wav_path, pcm)

    async def _render_lipsync(self, base_video: Path, wav_path: Path, out_path: Path) -> None:
        bridge = self.orch.avatar_bridge
        headers = {"Bypass-Tunnel-Reminder": "true", "User-Agent": "Roundtable/5"}
        async with httpx.AsyncClient(timeout=httpx.Timeout(900.0, connect=20.0), follow_redirects=True) as client:
            with base_video.open("rb") as vf, wav_path.open("rb") as af:
                resp = await client.post(
                    f"{bridge.url}/lipsync",
                    headers=headers,
                    files={"video": (base_video.name, vf, "video/mp4"), "audio": (wav_path.name, af, "audio/wav")},
                )
        ctype = resp.headers.get("content-type", "")
        if resp.status_code != 200 or "video" not in ctype:
            raise RuntimeError(f"worker gaf {resp.status_code}: {resp.text[:200] if 'text' in ctype or 'json' in ctype else ctype}")
        out_path.write_bytes(resp.content)
