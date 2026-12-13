#!/usr/bin/env python3
"""Zet een gegenereerde video (bv. Veo in de Gemini-app) om naar een naadloze avatar-loop.

Voorbeelden:
    python tools/prepare_avatar_loops.py jason idle ~/Downloads/jason_idle.mp4
    python tools/prepare_avatar_loops.py lucia talk ~/Downloads/lucia_praten.mp4

Wat het doet:
- schaalt/cropt naar 1280x720 (16:9, zoals de Teams-tegel), 25 fps, zonder audio;
- maakt het einde naadloos: de laatste 0,6s vloeit over in het begin, zodat de loop
  geen zichtbare sprong maakt;
- schrijft naar `frontend/assets/avatars/<gemini|claude>_<idle|talk>.mp4`.

Gebruikt de ffmpeg die met `imageio-ffmpeg` in de virtualenv zit (geen Homebrew nodig).
"""

from __future__ import annotations

import argparse
from pathlib import Path
import subprocess
import sys

import imageio_ffmpeg

ROOT = Path(__file__).resolve().parent.parent
AVATARS_DIR = ROOT / "frontend" / "assets" / "avatars"
AGENT_ALIASES = {
    "jason": "gemini",
    "gemini": "gemini",
    "lucia": "claude",
    "claude": "claude",
    "custom": "custom",
}
FADE_SECONDS = 0.6


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("agent", help="jason | lucia (of gemini | claude | custom)")
    parser.add_argument("kind", choices=("idle", "talk"), help="idle = stil luisteren, talk = praten")
    parser.add_argument("source", type=Path, help="pad naar de originele video")
    parser.add_argument("--max-seconds", type=float, default=8.0, help="maximale lengte van de bron (standaard 8s)")
    args = parser.parse_args()

    agent = AGENT_ALIASES.get(args.agent.lower())
    if not agent:
        parser.error(f"Onbekende deelnemer '{args.agent}'. Gebruik jason of lucia.")
    source = args.source.expanduser().resolve()
    if not source.exists():
        parser.error(f"Bestand niet gevonden: {source}")

    ffmpeg = imageio_ffmpeg.get_ffmpeg_exe()
    _frames, duration = imageio_ffmpeg.count_frames_and_secs(str(source))
    duration = min(duration, args.max_seconds)
    if duration < 2 * FADE_SECONDS + 0.5:
        parser.error(f"Video is te kort ({duration:.1f}s); gebruik minstens 2 seconden.")

    fade = FADE_SECONDS
    offset = duration - 2 * fade
    graph = (
        "[0:v]scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,fps=25,"
        "split[a][b];"
        f"[a]trim=start={fade}:end={duration},setpts=PTS-STARTPTS[main];"
        f"[b]trim=start=0:end={fade},setpts=PTS-STARTPTS[head];"
        f"[main][head]xfade=transition=fade:duration={fade}:offset={offset},format=yuv420p[out]"
    )

    AVATARS_DIR.mkdir(parents=True, exist_ok=True)
    target = AVATARS_DIR / f"{agent}_{args.kind}.mp4"
    cmd = [
        ffmpeg, "-y", "-nostdin", "-loglevel", "error",
        "-i", str(source),
        "-filter_complex", graph,
        "-map", "[out]", "-an",
        "-c:v", "libx264", "-preset", "medium", "-crf", "20",
        "-movflags", "+faststart",
        str(target),
    ]
    result = subprocess.run(cmd, capture_output=True, text=True)
    if result.returncode != 0:
        print(result.stderr.strip() or "ffmpeg faalde", file=sys.stderr)
        return result.returncode

    _f, out_seconds = imageio_ffmpeg.count_frames_and_secs(str(target))
    print(f"Klaar: {target.relative_to(ROOT)} ({out_seconds:.1f}s naadloze loop). Herlaad de pagina om hem te zien.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
