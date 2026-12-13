#!/usr/bin/env python3
"""Zet de 16 viseme-PNG's per personage om naar een lichte atlas voor de browser.

Invoer:  frontend/assets/avatars/visemes/<jason|lucia>/01_rest.png ... 16_brows_up.png
Uitvoer: frontend/assets/avatars/visemes/<naam>/atlas/
         - base.jpg                (01_rest, het volledige beeld)
         - <variant>.webp          (alleen de mond- of oogzone, met zachte alfarand)
         - manifest.json           (posities + welke zone bij welke variant hoort)

De zones worden automatisch bepaald uit waar de varianten van 01_rest verschillen;
alles daarbuiten komt van het basisbeeld, zodat kleine kleurverschillen van het
beeldmodel onzichtbaar blijven.
"""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
VISEME_DIR = ROOT / "frontend" / "assets" / "avatars" / "visemes"

MOUTH = [
    "02_mbp", "03_fv", "04_th", "05_l", "06_aa", "07_ah", "08_ee",
    "09_eh", "10_oh", "11_oo", "12_s", "13_r",
]
EYES = ["14_eyes_half", "15_eyes_closed", "16_brows_up"]
GAZE = [
    "gaze_left", "gaze_right", "gaze_up", "gaze_down",
    "gaze_up_left", "gaze_up_right", "gaze_down_left", "gaze_down_right",
]
# Gedraaide/andere houdingen: elk een eigen 01_rest + volledige viseme-set in <naam>/<pose>/.
POSES = ["pose_left", "pose_right", "pose_lean_in", "pose_lean_back", "pose_tilt", "pose_shrug"]


def load(path: Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB")).astype(np.int16)


def zone_box(base: np.ndarray, variants: list[np.ndarray], margin: int) -> tuple[int, int, int, int]:
    diff = np.zeros(base.shape[:2], dtype=np.float32)
    for v in variants:
        diff = np.maximum(diff, np.abs(v - base).mean(axis=2))
    blurred = np.asarray(Image.fromarray(diff.clip(0, 255).astype(np.uint8)).filter(ImageFilter.GaussianBlur(6)))
    ys, xs = np.where(blurred > 18)
    if len(xs) < 50:
        raise SystemExit("Te weinig verschil gevonden: zijn de varianten wel verschillend van 01_rest?")
    # Robuust tegen losse ruis (haarlokken, randen): 1e-99e percentiel van de sterke pixels.
    x0, x1 = np.percentile(xs, [1, 99]).astype(int)
    y0, y1 = np.percentile(ys, [1, 99]).astype(int)
    h, w = base.shape[:2]
    return (max(0, x0 - margin), max(0, y0 - margin), min(w, x1 + margin), min(h, y1 + margin))


def feather_mask(w: int, h: int, edge: float = 0.22) -> Image.Image:
    """Elliptisch masker: volledig dekkend in het midden, zacht aflopend naar de randen."""
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx - (w - 1) / 2) / (w / 2)
    ny = (yy - (h - 1) / 2) / (h / 2)
    r = np.sqrt(nx**2 + ny**2)
    alpha = np.clip((1.0 - r) / edge, 0.0, 1.0)
    alpha = alpha * alpha * (3 - 2 * alpha)  # smoothstep
    return Image.fromarray((alpha * 255).astype(np.uint8), "L")


def build_set(src: Path, out: Path, prefix: str, extra_eyes: dict[str, Path] | None = None) -> dict:
    """Eén set (vooraanzicht of een pose): basisbeeld + mond-/oogzones met zachte rand."""
    base_img = Image.open(src / "01_rest.png").convert("RGB")
    base = np.asarray(base_img).astype(np.int16)
    out.mkdir(parents=True, exist_ok=True)
    base_img.save(out / "base.jpg", quality=92)
    result: dict = {"base": f"{prefix}base.jpg", "zones": {}, "frames": {}}
    eye_files = {n: src / f"{n}.png" for n in EYES if (src / f"{n}.png").exists()}
    eye_files.update(extra_eyes or {})
    mouth_files = {n: src / f"{n}.png" for n in MOUTH if (src / f"{n}.png").exists()}
    for zone, files, margin in (("mouth", mouth_files, 26), ("eyes", eye_files, 22)):
        if not files:
            continue
        x0, y0, x1, y1 = zone_box(base, [load(f) for f in files.values()], margin)
        w, h = x1 - x0, y1 - y0
        mask = feather_mask(w, h)
        result["zones"][zone] = {"x": int(x0), "y": int(y0), "w": int(w), "h": int(h)}
        for n, f in files.items():
            crop = Image.open(f).convert("RGB").crop((x0, y0, x1, y1))
            crop.putalpha(mask)
            crop.save(out / f"{n}.webp", quality=90)
            result["frames"][n] = {"zone": zone, "src": f"{prefix}{n}.webp"}
    return result


def face_shift(front: Path, pose: Path, zones: dict) -> dict:
    """Hoeveel het gezicht in de pose verschoven is t.o.v. het vooraanzicht (voor een vloeiende overgang)."""
    m, e = zones["mouth"], zones["eyes"]
    x0, y0 = min(m["x"], e["x"]), e["y"]
    x1, y1 = max(m["x"] + m["w"], e["x"] + e["w"]), m["y"] + m["h"]
    a = np.asarray(Image.open(front).convert("L")).astype(np.float32)
    b = np.asarray(Image.open(pose).convert("L")).astype(np.float32)
    ref = a[y0:y1:2, x0:x1:2]
    best = (1e9, 0, 0)
    for dy in range(-30, 31, 2):
        for dx in range(-80, 81, 2):
            if y0 + dy < 0 or x0 + dx < 0 or y1 + dy > b.shape[0] or x1 + dx > b.shape[1]:
                continue
            err = float(np.abs(b[y0 + dy:y1 + dy:2, x0 + dx:x1 + dx:2] - ref).mean())
            if err < best[0]:
                best = (err, dx, dy)
    return {"x": best[1], "y": best[2]}


def build(person: Path) -> dict:
    out = person / "atlas"
    gaze = {n: person / "gaze" / f"{n}.png" for n in GAZE if (person / "gaze" / f"{n}.png").exists()}
    front = build_set(person, out, "", gaze)
    w, h = Image.open(person / "01_rest.png").size
    manifest: dict = {"width": w, "height": h, **front, "poses": {}}
    for pose in POSES:
        src = person / pose
        # Alleen bruikbaar als het basisbeeld en alle mondstanden er zijn (oogbeelden zijn optioneel).
        if not (src / "01_rest.png").exists() or any(not (src / f"{n}.png").exists() for n in MOUTH):
            continue
        manifest["poses"][pose] = build_set(src, out / pose, f"{pose}/")
        manifest["poses"][pose]["shift"] = face_shift(person / "01_rest.png", src / "01_rest.png", front["zones"])
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    for person in sorted(p for p in VISEME_DIR.iterdir() if p.is_dir()):
        if not (person / "01_rest.png").exists():
            continue
        m = build(person)
        poses = ", ".join(f"{k} ({len(v['frames'])})" for k, v in m["poses"].items()) or "geen"
        print(f"{person.name}: zones {m['zones']} -> {len(m['frames'])} frames; poses: {poses}")


if __name__ == "__main__":
    main()
