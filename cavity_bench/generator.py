"""Fixed-seed generator for the cavity grayscale image, edge mask and clean reference.

All randomness comes from a single ``np.random.default_rng(seed)`` with a fixed
call order, so repeated generation is byte-for-byte reproducible and needs no
network access.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw

from . import FIXED_SEED
from .imaging import (
    blur2d,
    load_gray_u8,
    save_gray_u8,
    save_mask_png,
    sha256_file,
)


@dataclass
class DatasetArrays:
    cavity: np.ndarray   # uint8 HxW, noisy endoscopic capture
    clean: np.ndarray    # uint8 HxW, noise-free reference
    edge_mask: np.ndarray  # bool HxW, hand-labelled structural edges
    meta: dict


def _smooth_field(rng: np.random.Generator, rows: int, cols: int, h: int, w: int,
                  amplitude: float, blur_sigma: float = 3.0) -> np.ndarray:
    small = rng.normal(0.0, 1.0, size=(rows, cols)).astype(np.float32)
    field = np.asarray(
        Image.fromarray(small, mode="F").resize((w, h), Image.Resampling.BILINEAR),
        dtype=np.float64,
    )
    field = blur2d(field, sigma=blur_sigma, boundary="edge")
    scale = field.std() + 1e-9
    return field / scale * amplitude


def _wood_field(rng: np.random.Generator, h: int, w: int, base: float,
                amplitude: float, grain_strength: float) -> np.ndarray:
    tone = _smooth_field(rng, 6, 9, h, w, amplitude=amplitude * 0.55, blur_sigma=4.0)
    streaks = _smooth_field(rng, max(12, h // 8), 4, h, w,
                           amplitude=amplitude * grain_strength, blur_sigma=1.6)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    phase1 = rng.uniform(0.0, 2.0 * np.pi)
    phase2 = rng.uniform(0.0, 2.0 * np.pi)
    freq1 = rng.uniform(5.0, 9.0)
    freq2 = rng.uniform(11.0, 17.0)
    waves = (
        grain_strength * amplitude * 0.45
        * np.sin(2.0 * np.pi * freq1 * yy / h + phase1
                 + 0.9 * np.sin(2.0 * np.pi * 1.3 * xx / w + phase2))
        + grain_strength * amplitude * 0.22
        * np.sin(2.0 * np.pi * freq2 * yy / h + phase2 + 0.5 * xx / w)
    )
    return base + tone + streaks + waves


def generate_dataset(out_dir: str | Path = "data",
                      seed: int = FIXED_SEED,
                      width: int = 320,
                      height: int = 240) -> DatasetArrays:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    h, w = height, width

    # --- wood background (dark, low-key endoscopic lighting) ----------------
    clean_f = _wood_field(rng, h, w, base=74.0, amplitude=13.0, grain_strength=1.0)

    # --- resonator chamber geometry ----------------------------------------
    cx, cy = int(w * 0.52), int(h * 0.53)
    rx, ry = int(w * 0.37), int(h * 0.355)
    chamber_box = [cx - rx, cy - ry, cx + rx, cy + ry]

    chamber_mask_img = Image.new("L", (w, h), 0)
    ImageDraw.Draw(chamber_mask_img).ellipse(chamber_box, fill=255)
    chamber_mask = np.asarray(chamber_mask_img, dtype=np.float64) > 0

    chamber_wood = _wood_field(rng, h, w, base=45.0, amplitude=10.0, grain_strength=0.9)
    clean_f[chamber_mask] = chamber_wood[chamber_mask]

    clean_u8 = np.clip(np.rint(clean_f), 0, 255).astype(np.uint8)
    scene = Image.fromarray(clean_u8, mode="L")
    draw = ImageDraw.Draw(scene)

    # Bright worn rim of the resonance cavity + inner dark groove.
    draw.ellipse(chamber_box, outline=106, width=7)
    inner_box = [chamber_box[0] + 6, chamber_box[1] + 6,
                 chamber_box[2] - 6, chamber_box[3] - 6]
    draw.ellipse(inner_box, outline=26, width=2)

    # Sound holes (dark bores with worn bright rims).
    holes = [
        (int(w * 0.37), int(h * 0.49), int(w * 0.062), 16, 92, 4),
        (int(w * 0.64), int(h * 0.43), int(w * 0.047), 14, 88, 3),
        (int(w * 0.52), int(h * 0.70), int(w * 0.041), 18, 90, 3),
    ]
    for hx, hy, hr, fill_val, rim_val, rim_w in holes:
        box = [hx - hr, hy - hr, hx + hr, hy + hr]
        draw.ellipse(box, fill=fill_val)
        draw.ellipse(box, outline=rim_val, width=rim_w)

    # Rectangular port.
    port_box = [int(w * 0.70), int(h * 0.66), int(w * 0.79), int(h * 0.76)]
    draw.rounded_rectangle(port_box, radius=6, fill=17, outline=91, width=3)

    # Structural seams / ribs inside the chamber.
    seam_a = [(int(w * 0.24), int(h * 0.62)), (int(w * 0.45), int(h * 0.60)),
              (int(w * 0.66), int(h * 0.63))]
    draw.line(seam_a, fill=30, width=2, joint="curve")
    draw.line([(x, y + 2) for x, y in seam_a], fill=78, width=1, joint="curve")
    rib = [(int(w * 0.52), int(h * 0.19)), (int(w * 0.50), int(h * 0.50)),
           (int(w * 0.53), int(h * 0.84))]
    draw.line(rib, fill=33, width=3, joint="curve")

    # Slight lens softness for the noise-free reference.
    clean_final = np.clip(blur2d(np.asarray(scene, dtype=np.float64), sigma=0.65), 0, 255)
    clean_u8 = np.rint(clean_final).astype(np.uint8)

    # --- Independent hand-labelled structural edge mask --------------------
    mask_img = Image.new("L", (w, h), 0)
    md = ImageDraw.Draw(mask_img)
    md.ellipse(chamber_box, outline=255, width=2)
    for hx, hy, hr, _f, _r, _rw in holes:
        md.ellipse([hx - hr, hy - hr, hx + hr, hy + hr], outline=255, width=2)
    md.rounded_rectangle(port_box, radius=6, outline=255, width=2)
    md.line(seam_a, fill=255, width=2, joint="curve")
    md.line(rib, fill=255, width=2, joint="curve")
    edge_mask = np.asarray(mask_img, dtype=np.uint8) > 127

    # --- Noisy endoscopic capture (signal-dependent sensor noise) -----------
    clean_f = clean_u8.astype(np.float64)
    sigma_noise = 2.2 + 0.085 * np.sqrt(clean_f)
    noise = rng.normal(0.0, 1.0, size=(h, w)) * sigma_noise
    cavity_u8 = np.clip(np.rint(clean_f + noise), 0, 255).astype(np.uint8)

    cavity_path = out_dir / "cavity_gray.png"
    clean_path = out_dir / "clean_reference.png"
    mask_path = out_dir / "structure_edge_mask.png"
    meta_path = out_dir / "dataset_meta.json"
    save_gray_u8(cavity_path, cavity_u8)
    save_gray_u8(clean_path, clean_u8)
    save_mask_png(mask_path, edge_mask)

    meta = {
        "generator": "cavity_bench.generator",
        "schema": "cavity-bench.dataset/v1",
        "seed": seed,
        "width": w,
        "height": h,
        "noise_model": "gaussian, sigma = 2.2 + 0.085*sqrt(clean)",
        "optical_blur_sigma": 0.65,
        "geometry": {
            "chamber_ellipse": {"center": [cx, cy], "radii": [rx, ry], "rim_width": 7},
            "sound_holes": [
                {"center": [hx, hy], "radius": hr} for hx, hy, hr, *_ in holes
            ],
            "port_box": port_box,
            "seam_polyline": seam_a,
            "rib_polyline": rib,
        },
        "files": {
            "cavity": "cavity_gray.png",
            "clean": "clean_reference.png",
            "edge_mask": "structure_edge_mask.png",
        },
        "sha256": {
            "cavity_gray.png": sha256_file(cavity_path),
            "clean_reference.png": sha256_file(clean_path),
            "structure_edge_mask.png": sha256_file(mask_path),
        },
    }
    with open(meta_path, "w", encoding="utf-8") as handle:
        json.dump(meta, handle, ensure_ascii=False, indent=2)
        handle.write("\n")

    return DatasetArrays(cavity=cavity_u8, clean=clean_u8, edge_mask=edge_mask, meta=meta)


def load_dataset(data_dir: str | Path = "data") -> DatasetArrays:
    data_dir = Path(data_dir)
    cavity = load_gray_u8(data_dir / "cavity_gray.png")
    clean = load_gray_u8(data_dir / "clean_reference.png")
    mask = load_gray_u8(data_dir / "structure_edge_mask.png") > 127
    meta_path = data_dir / "dataset_meta.json"
    meta = json.loads(meta_path.read_text(encoding="utf-8")) if meta_path.exists() else {}
    return DatasetArrays(cavity=cavity, clean=clean, edge_mask=mask, meta=meta)
