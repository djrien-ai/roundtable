#!/usr/bin/env python3
"""Automatische montage van een Roundtable-opname (OBS, 1080x1920).

1. Standaard: alleen stilte vooraan en achteraan weg; tussenin NIETS knippen (een doorlopend
   gesprek oogt echt). Met --cut-silences worden ook lange stiltes tussenin ingekort.
2. Optioneel (--subtitles): Whisper (faster-whisper, lokaal) schrijft ondertitels.
3. Export voor TikTok / iPhone: H.264 + AAC, 1080x1920, 30 fps, faststart.

Uitvoer (naast de opname, in ~/Movies/Roundtable montage/):
  <naam>_tiktok.mp4    met ingebrande ondertitels
  <naam>_clean.mp4     zonder ondertitels (TikTok kan zelf ondertitelen)
  <naam>.srt           ondertitelbestand

Gebruik (Whisper zit in een aparte omgeving, zodat de app er niets van merkt):
  .venv-montage/bin/python tools/montage.py "~/Movies/2026-12-13 19-52-38.mp4"
"""

from __future__ import annotations

import argparse
import re
import subprocess
import sys
import tempfile
from pathlib import Path

SILENCE_DB = -35  # alles stiller dan dit telt als stilte
MIN_SILENCE = 0.8  # alleen stiltes langer dan dit worden ingekort
KEEP_PAUSE = 0.45  # zoveel pauze blijft er over (0,2 s na + 0,25 s voor het praten)


def ffmpeg_bin() -> str:
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        root = Path(__file__).resolve().parent.parent
        found = sorted((root / ".venv").glob("lib/python*/site-packages/imageio_ffmpeg/binaries/ffmpeg-*"))
        if found:
            return str(found[0])
        return "ffmpeg"


FF = ffmpeg_bin()


def run(args: list[str]) -> str:
    proc = subprocess.run([FF, "-hide_banner", *args], capture_output=True, text=True)
    if proc.returncode != 0:
        sys.exit(f"ffmpeg faalde:\n{proc.stderr[-2000:]}")
    return proc.stderr


def duration(path: Path) -> float:
    out = subprocess.run([FF, "-hide_banner", "-i", str(path)], capture_output=True, text=True).stderr
    m = re.search(r"Duration: (\d+):(\d+):([\d.]+)", out)
    if not m:
        sys.exit("Kon de duur van de video niet lezen.")
    h, mnt, sec = m.groups()
    return int(h) * 3600 + int(mnt) * 60 + float(sec)


def keep_segments(path: Path) -> list[tuple[float, float]]:
    total = duration(path)
    log = run(["-i", str(path), "-af", f"silencedetect=noise={SILENCE_DB}dB:d={MIN_SILENCE}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    if len(ends) < len(starts):
        ends.append(total)
    segments: list[tuple[float, float]] = []
    cursor = 0.0
    for s, e in zip(starts, ends):
        if s <= 0.05:  # stilte aan het begin: bijna helemaal weg
            cursor = max(0.0, e - 0.15)
            continue
        if e >= total - 0.05:  # stilte op het einde
            segments.append((cursor, min(total, s + 0.35)))
            cursor = total
            break
        segments.append((cursor, s + 0.20))
        cursor = e - 0.25
    if cursor < total:
        segments.append((cursor, total))
    return [(a, b) for a, b in segments if b - a > 0.05]


def trim_segment(path: Path) -> list[tuple[float, float]]:
    """Standaard: één doorlopend stuk van net voor het eerste tot net na het laatste geluid.
    Tussenin wordt niets geknipt (anders zie je de sprongen en lijkt het gecomponeerd)."""
    total = duration(path)
    log = run(["-i", str(path), "-af", f"silencedetect=noise={SILENCE_DB}dB:d={MIN_SILENCE}", "-f", "null", "-"])
    starts = [float(x) for x in re.findall(r"silence_start: ([\d.]+)", log)]
    ends = [float(x) for x in re.findall(r"silence_end: ([\d.]+)", log)]
    begin = ends[0] - 0.4 if starts and starts[0] <= 0.05 and ends else 0.0
    finish = starts[-1] + 0.6 if starts and (len(ends) < len(starts) or ends[-1] >= total - 0.05) else total
    return [(max(0.0, begin), min(total, finish))]


def cut(src: Path, dst: Path, segments: list[tuple[float, float]]) -> None:
    expr = "+".join(f"between(t,{a:.3f},{b:.3f})" for a, b in segments)
    with tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False) as fh:
        fh.write(
            f"[0:v]select='{expr}',setpts=N/FRAME_RATE/TB[v];"
            f"[0:a]aselect='{expr}',asetpts=N/SR/TB[a]"
        )
        script = fh.name
    run([
        "-y", "-i", str(src), "-/filter_complex", script, "-map", "[v]", "-map", "[a]",
        "-r", "30", "-c:v", "libx264", "-preset", "medium", "-crf", "18", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k", "-movflags", "+faststart", str(dst),
    ])


def transcribe(video: Path) -> list[dict]:
    from faster_whisper import WhisperModel  # type: ignore

    with tempfile.TemporaryDirectory() as tmp:
        wav = Path(tmp) / "audio.wav"
        run(["-y", "-i", str(video), "-vn", "-ac", "1", "-ar", "16000", str(wav)])
        model = WhisperModel("small.en", device="cpu", compute_type="int8")
        segments, _ = model.transcribe(str(wav), language="en", word_timestamps=True, vad_filter=True)
        words = []
        for seg in segments:
            for w in seg.words or []:
                words.append({"start": w.start, "end": w.end, "text": w.word.strip()})
    return words


def chunk_words(words: list[dict], max_words: int = 5, max_chars: int = 30, max_dur: float = 2.2) -> list[dict]:
    """Korte, snel wisselende ondertitels (TikTok-stijl): max. 5 woorden, 1 regel."""
    chunks: list[dict] = []
    cur: list[dict] = []
    for w in words:
        text = " ".join(x["text"] for x in cur + [w])
        if cur and (len(cur) >= max_words or len(text) > max_chars or w["end"] - cur[0]["start"] > max_dur
                    or w["start"] - cur[-1]["end"] > 0.6):
            chunks.append(cur)
            cur = []
        cur.append(w)
        if re.search(r"[.!?]$", w["text"]):
            chunks.append(cur)
            cur = []
    if cur:
        chunks.append(cur)
    out = []
    for c in chunks:
        out.append({"start": c[0]["start"], "end": max(c[-1]["end"], c[0]["start"] + 0.5),
                    "text": " ".join(x["text"] for x in c)})
    # Niet overlappen
    for a, b in zip(out, out[1:]):
        a["end"] = min(a["end"], b["start"])
    return out


def ts(t: float, sep: str = ",") -> str:
    h, rem = divmod(max(0.0, t), 3600)
    m, s = divmod(rem, 60)
    if sep == ".":  # ASS: h:mm:ss.cc
        return f"{int(h)}:{int(m):02d}:{s:05.2f}"
    return f"{int(h):02d}:{int(m):02d}:{int(s):02d},{int(round((s % 1) * 1000)):03d}"


def write_srt(chunks: list[dict], path: Path) -> None:
    lines = []
    for i, c in enumerate(chunks, 1):
        lines += [str(i), f"{ts(c['start'])} --> {ts(c['end'])}", c["text"], ""]
    path.write_text("\n".join(lines), encoding="utf-8")


def write_ass(chunks: list[dict], path: Path) -> None:
    # Midden onderaan Lucia / bovenaan jouw tegel: geen gezichten, weg van de TikTok-knoppen.
    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Cap,Helvetica Neue,64,&H00FFFFFF,&H00FFFFFF,&H00000000,&H64000000,1,0,0,0,100,100,0,0,1,6,2,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for c in chunks:
        text = c["text"].replace("{", "(").replace("}", ")")
        events.append(f"Dialogue: 0,{ts(c['start'], '.')},{ts(c['end'], '.')},Cap,,0,0,0,,{{\\pos(540,1288)}}{text}")
    path.write_text(header + "\n".join(events) + "\n", encoding="utf-8")


def burn(src: Path, ass: Path, dst: Path) -> None:
    ass_arg = str(ass).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
    run([
        "-y", "-i", str(src), "-vf", f"subtitles='{ass_arg}'", "-c:v", "libx264", "-preset", "medium",
        "-crf", "18", "-pix_fmt", "yuv420p", "-c:a", "copy", "-movflags", "+faststart", str(dst),
    ])


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("video", type=Path)
    ap.add_argument("--out", type=Path, default=Path.home() / "Movies" / "Roundtable montage")
    ap.add_argument("--cut-silences", action="store_true",
                    help="Ook stiltes TUSSENIN inkorten (standaard niet: alleen begin en einde).")
    ap.add_argument("--subtitles", action="store_true",
                    help="Ook Whisper-ondertitels inbranden (standaard uit: de app toont al ondertitels in beeld).")
    args = ap.parse_args()
    src = args.video.expanduser()
    args.out.mkdir(parents=True, exist_ok=True)
    stem = src.stem.replace(" ", "_")
    clean = args.out / f"{stem}_clean.mp4"
    final = args.out / f"{stem}_tiktok.mp4"
    srt = args.out / f"{stem}.srt"
    ass = args.out / f"{stem}.ass"

    segs = keep_segments(src) if args.cut_silences else trim_segment(src)
    before, after = duration(src), sum(b - a for a, b in segs)
    what = f"stiltes inkorten ({len(segs)} stukken)" if args.cut_silences else "alleen begin en einde"
    print(f"1/3 Knippen, {what}: {before:.1f}s -> {after:.1f}s", flush=True)
    cut(src, clean, segs)
    if not args.subtitles:
        print(f"KLAAR\n  {clean}", flush=True)
        return
    print("2/3 Whisper ondertitels...", flush=True)
    chunks = chunk_words(transcribe(clean))
    write_srt(chunks, srt)
    write_ass(chunks, ass)
    print(f"    {len(chunks)} ondertitels", flush=True)
    print("3/3 Ondertitels inbranden + export...", flush=True)
    burn(clean, ass, final)
    print(f"KLAAR\n  {final}\n  {clean}\n  {srt}", flush=True)


if __name__ == "__main__":
    main()
