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


def build(person: Path) -> dict:
    base_img = Image.open(person / "01_rest.png").convert("RGB")
    base = np.asarray(base_img).astype(np.int16)
    out = person / "atlas"
    out.mkdir(exist_ok=True)
    base_img.save(out / "base.jpg", quality=92)

    manifest: dict = {"width": base_img.width, "height": base_img.height, "base": "base.jpg", "zones": {}, "frames": {}}
    for zone, names, margin in (("mouth", MOUTH, 26), ("eyes", EYES, 22)):
        present = [n for n in names if (person / f"{n}.png").exists()]
        if not present:
            continue
        x0, y0, x1, y1 = zone_box(base, [load(person / f"{n}.png") for n in present], margin)
        w, h = x1 - x0, y1 - y0
        mask = feather_mask(w, h)
        manifest["zones"][zone] = {"x": int(x0), "y": int(y0), "w": int(w), "h": int(h)}
        for n in present:
            crop = Image.open(person / f"{n}.png").convert("RGB").crop((x0, y0, x1, y1))
            crop.putalpha(mask)
            crop.save(out / f"{n}.webp", quality=90)
            manifest["frames"][n] = {"zone": zone, "src": f"{n}.webp"}
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def main() -> None:
    for person in sorted(p for p in VISEME_DIR.iterdir() if p.is_dir()):
        if not (person / "01_rest.png").exists():
            continue
        m = build(person)
        print(f"{person.name}: zones {m['zones']} -> {len(m['frames'])} frames")


if __name__ == "__main__":
    main()
