"""Generate a deterministic tunnel-lining panorama with known seam defects.

The sample is deliberately small enough to run in a few seconds, but keeps
enough texture and overlap to exercise local PSNR/SSIM, seam metrology and
source-frame attribution.
"""

from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .config import (
    FRAME_DEFECTS,
    FRAME_HEIGHT,
    FRAME_STARTS,
    FRAME_WIDTH,
    ORIGIN_MILEAGE_M,
    PANORAMA_HEIGHT,
    PANORAMA_WIDTH,
    PIXELS_PER_METER,
    SAMPLE_SEED,
    SEAM_Y_SPLITS,
)
from .imageops import bilinear_upsample, clip_u8, gaussian_blur, shift_y


def _line(canvas: np.ndarray, x0: int, y0: int, x1: int, y1: int,
          width: int, delta: float, rng: np.random.Generator) -> None:
    """Draw a softly antialiased dark/light line by stamping a small disk."""
    n = max(abs(x1 - x0), abs(y1 - y0), 1)
    for i in range(n + 1):
        t = i / n
        x = int(round(x0 + (x1 - x0) * t)) + int(rng.integers(-1, 2))
        y = int(round(y0 + (y1 - y0) * t)) + int(rng.integers(-1, 2))
        r = max(1, width)
        yy0, yy1 = max(0, y - r), min(canvas.shape[0], y + r + 1)
        xx0, xx1 = max(0, x - r), min(canvas.shape[1], x + r + 1)
        if yy0 >= yy1 or xx0 >= xx1:
            continue
        gy, gx = np.ogrid[yy0:yy1, xx0:xx1]
        falloff = np.maximum(0.0, 1.0 - np.sqrt((gy - y) ** 2 + (gx - x) ** 2) / (r + 0.5))
        canvas[yy0:yy1, xx0:xx1] += delta * falloff


def generate_base_texture(width: int, height: int,
                          rng: np.random.Generator) -> np.ndarray:
    """Procedural concrete-ish texture: broad mottling + ridges + fine grain."""
    low_grid = rng.normal(size=(max(3, height // 48 + 2), max(3, width // 48 + 2)))
    low = bilinear_upsample(low_grid, height, width)
    mid_grid = rng.normal(size=(max(5, height // 12 + 2), max(5, width // 12 + 2)))
    mid = bilinear_upsample(mid_grid, height, width)
    fine = rng.normal(size=(height, width))

    canvas = 128.0
    canvas += 24.0 * low / (np.std(low) + 1e-6)
    canvas += 8.0 * mid / (np.std(mid) + 1e-6)
    canvas += 2.0 * fine

    yy = np.arange(height)[:, None]
    xx = np.arange(width)[None, :]
    for _ in range(16):
        angle = rng.uniform(0.0, np.pi)
        wavelength = rng.uniform(4.0, 42.0)
        phase = rng.uniform(0.0, 2.0 * np.pi)
        amp = rng.uniform(0.8, 4.2)
        canvas += amp * np.sin(
            2.0 * np.pi * (xx * np.cos(angle) + yy * np.sin(angle)) / wavelength + phase
        )

    # Longitudinal construction-like ridges.
    for _ in range(7):
        x = int(rng.integers(10, width - 10))
        y0 = int(rng.integers(0, height // 3))
        y1 = int(rng.integers(2 * height // 3, height))
        delta = rng.choice([-1.0, 1.0]) * rng.uniform(9.0, 24.0)
        _line(canvas, x, y0, x + int(rng.integers(-8, 9)), y1,
              int(rng.integers(1, 3)), delta, rng)
    # Circumferential ridges and small pits.
    for _ in range(6):
        y = int(rng.integers(8, height - 8))
        x0 = int(rng.integers(0, width // 3))
        x1 = int(rng.integers(2 * width // 3, width))
        delta = rng.choice([-1.0, 1.0]) * rng.uniform(8.0, 22.0)
        _line(canvas, x0, y, x1, y + int(rng.integers(-6, 7)),
              int(rng.integers(1, 3)), delta, rng)
    for _ in range(30):
        x = int(rng.integers(3, width - 3))
        y = int(rng.integers(3, height - 3))
        r = int(rng.integers(1, 5))
        yy0, yy1 = max(0, y - r), min(height, y + r + 1)
        xx0, xx1 = max(0, x - r), min(width, x + r + 1)
        gy, gx = np.ogrid[yy0:yy1, xx0:xx1]
        mask = (gy - y) ** 2 + (gx - x) ** 2 <= r * r
        canvas[yy0:yy1, xx0:xx1][mask] -= rng.uniform(8.0, 26.0)

    # Gentle illumination drift across the panorama.
    canvas += np.linspace(-20.0, 20.0, width)[None, :]
    return clip_u8(canvas)


def _frame_index(starts: list[int], width: int, height: int, total_width: int) -> list[dict[str, Any]]:
    frames: list[dict[str, Any]] = []
    for i, x0 in enumerate(starts):
        cover_end = min(x0 + FRAME_WIDTH, total_width)
        prev_x0 = starts[i - 1] if i > 0 else None
        next_x0 = starts[i + 1] if i + 1 < len(starts) else None
        stitch_left = x0
        stitch_right = next_x0 if next_x0 is not None else total_width
        frames.append({
            "frame_id": f"F{i:02d}",
            "file": f"blocks/frame_{i:02d}.png",
            "x0": x0,
            "width": width,
            "height": height,
            "coverage": [x0, cover_end],
            "stitch_left": stitch_left,
            "stitch_right": stitch_right,
            "overlap_left": [x0, min(prev_x0 + FRAME_WIDTH, total_width)] if prev_x0 is not None else None,
            "overlap_right": [next_x0, min(x0 + FRAME_WIDTH, total_width)] if next_x0 is not None else None,
        })
    return frames


def _apply_defect(img: np.ndarray, defect: dict[str, float]) -> np.ndarray:
    out = np.asarray(img, dtype=np.float64).copy()
    sigma = float(defect.get("blur_sigma", 0.0))
    if sigma > 0:
        out = gaussian_blur(out, sigma)
    dy = int(round(defect.get("shift_y", 0.0)))
    if dy:
        out = shift_y(out, dy)
    brightness = float(defect.get("brightness", 0.0))
    if brightness:
        out += brightness
    return clip_u8(out)


def _composite(frame_images: list[np.ndarray], frames: list[dict[str, Any]],
               defect_by_id: dict[str, dict[str, float]] | None,
               width: int, height: int) -> np.ndarray:
    canvas = np.zeros((height, width), dtype=np.uint8)
    for frame, meta in zip(frame_images, frames):
        img = frame if defect_by_id is None else _apply_defect(frame, defect_by_id.get(meta["frame_id"], {}))
        x0 = int(meta["x0"])
        x1 = min(x0 + int(meta["width"]), width)
        canvas[:, x0:x1] = img[:, : x1 - x0]
    return canvas


def _mileage_label(mileage_m: float) -> str:
    km = int(mileage_m // 1000)
    m = int(round(mileage_m - km * 1000))
    return f"K{km}+{m:03d}"


def _write_calibration(path: Path) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for mileage in range(int(ORIGIN_MILEAGE_M), int(ORIGIN_MILEAGE_M) + 401, 25):
        col = int(round((mileage - ORIGIN_MILEAGE_M) * PIXELS_PER_METER))
        if col < PANORAMA_WIDTH:
            rows.append({"mileage_m": f"{float(mileage):.3f}", "pixel_column": col,
                         "mileage_label": _mileage_label(float(mileage))})
    last_col = PANORAMA_WIDTH - 1
    last_mileage = ORIGIN_MILEAGE_M + last_col / PIXELS_PER_METER
    if rows[-1]["pixel_column"] != last_col:
        rows.append({"mileage_m": f"{last_mileage:.3f}", "pixel_column": last_col,
                     "mileage_label": _mileage_label(last_mileage)})
    with path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=["mileage_m", "pixel_column", "mileage_label"])
        writer.writeheader()
        writer.writerows(rows)
    return rows


def _seam_rows(starts: list[int]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for i, x in enumerate(starts[1:], start=1):
        seam_id = f"J{x}"
        for seg, (y0, y1) in enumerate(zip(SEAM_Y_SPLITS[:-1], SEAM_Y_SPLITS[1:])):
            rows.append({
                "seam_id": seam_id,
                "segment_id": f"{seam_id}-{'AB'[seg] if seg < 2 else seg}",
                "x_column": x,
                "y_start": y0,
                "y_end": y1,
                "orientation": "vertical",
                "left_frame": f"F{i - 1:02d}",
                "right_frame": f"F{i:02d}",
            })
    return rows


def _frame_defect_truth() -> dict[str, dict[str, float]]:
    return {fid: dict(values) for fid, values in FRAME_DEFECTS.items()}


def _seam_truth(seam_rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for row in seam_rows:
        left = FRAME_DEFECTS.get(row["left_frame"], {})
        right = FRAME_DEFECTS.get(row["right_frame"], {})
        exp_dy = float(right.get("shift_y", 0.0)) - float(left.get("shift_y", 0.0))
        exp_bright = float(right.get("brightness", 0.0)) - float(left.get("brightness", 0.0))
        if float(right.get("blur_sigma", 0.0)) > float(left.get("blur_sigma", 0.0)) + 1e-9:
            exp_blur = "right_softer"
        elif float(left.get("blur_sigma", 0.0)) > float(right.get("blur_sigma", 0.0)) + 1e-9:
            exp_blur = "left_softer"
        else:
            exp_blur = "balanced"
        defects: list[str] = []
        if abs(exp_dy) >= 0.5:
            defects.append("misalignment")
        if abs(exp_bright) >= 1.0:
            defects.append("brightness")
        if exp_blur != "balanced" or max(float(left.get("blur_sigma", 0.0)),
                                          float(right.get("blur_sigma", 0.0))) > 0.5:
            defects.append("blur")
        out.append({
            **row,
            "expected_displacement_px": exp_dy,
            "expected_brightness_delta_luma": exp_bright,
            "expected_blur_relation": exp_blur,
            "expected_defect_types": defects,
        })
    return out


def _defect_regions() -> list[dict[str, Any]]:
    return [
        {
            "region_id": "MIS-K1+240",
            "class": "misalignment",
            "x0": 1200, "x1": 1550, "y0": 0, "y1": PANORAMA_HEIGHT,
            "primary_frame": "F07", "secondary_frame": "F08",
            "note": "F07/F08 shifted down 2 px between seams at K1+240 and K1+310",
        },
        {
            "region_id": "BRIGHT-K1+345",
            "class": "brightness",
            "x0": 1725, "x1": 1900, "y0": 0, "y1": PANORAMA_HEIGHT,
            "primary_frame": "F10", "secondary_frame": "F09",
            "note": "F10 is 16 luma levels brighter than its neighbours",
        },
        {
            "region_id": "BLUR-K1+065",
            "class": "blur",
            "x0": 325, "x1": 500, "y0": 0, "y1": PANORAMA_HEIGHT,
            "primary_frame": "F02", "secondary_frame": "F01",
            "note": "F02 blurred with sigma 1.1",
        },
        {
            "region_id": "MIX-K1+100",
            "class": "blur",
            "x0": 500, "x1": 675, "y0": 0, "y1": PANORAMA_HEIGHT,
            "primary_frame": "F03", "secondary_frame": "F02",
            "note": "F03 blurred with sigma 1.4 and shifted by 1 px",
        },
        {
            "region_id": "BLUR-K1+170",
            "class": "blur",
            "x0": 850, "x1": 1025, "y0": 0, "y1": PANORAMA_HEIGHT,
            "primary_frame": "F05", "secondary_frame": "F04",
            "note": "F05 blurred with sigma 2.0",
        },
    ]


def generate_dataset(out_dir: str | Path, seed: int = SAMPLE_SEED) -> dict[str, Any]:
    out = Path(out_dir)
    blocks_dir = out / "blocks"
    blocks_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    base_width = FRAME_STARTS[-1] + FRAME_WIDTH
    base = generate_base_texture(base_width, PANORAMA_HEIGHT, rng)

    frame_images: list[np.ndarray] = []
    for i, x0 in enumerate(FRAME_STARTS):
        crop = base[:, x0:x0 + FRAME_WIDTH].astype(np.float64)
        noise = np.random.default_rng(seed + 1000 + i).normal(0.0, 1.1, crop.shape)
        crop = clip_u8(crop + noise)
        frame_images.append(crop)
        Image.fromarray(crop, mode="L").save(blocks_dir / f"frame_{i:02d}.png", optimize=False)

    frames = _frame_index(FRAME_STARTS, FRAME_WIDTH, PANORAMA_HEIGHT, PANORAMA_WIDTH)
    reference = _composite(frame_images, frames, None, PANORAMA_WIDTH, PANORAMA_HEIGHT)
    panorama = _composite(frame_images, frames, FRAME_DEFECTS, PANORAMA_WIDTH, PANORAMA_HEIGHT)
    Image.fromarray(panorama, mode="L").save(out / "panorama.png", optimize=False)
    Image.fromarray(reference, mode="L").save(out / "reference_nominal.png", optimize=False)

    cal_rows = _write_calibration(out / "mileage_calibration.csv")
    seam_rows = _seam_rows(FRAME_STARTS)
    with (out / "seams.csv").open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(seam_rows[0].keys()))
        writer.writeheader()
        writer.writerows(seam_rows)

    index = {
        "schema": "lining_source_index/v1",
        "seed": seed,
        "panorama": {
            "width": PANORAMA_WIDTH,
            "height": PANORAMA_HEIGHT,
            "mode": "L",
            "bit_depth": 8,
        },
        "calibration": {
            "origin_mileage_m": ORIGIN_MILEAGE_M,
            "pixels_per_meter": PIXELS_PER_METER,
        },
        "frames": frames,
    }
    (out / "source_index.json").write_text(
        json.dumps(index, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    truth = {
        "schema": "lining_ground_truth/v1",
        "seed": seed,
        "panorama": {"width": PANORAMA_WIDTH, "height": PANORAMA_HEIGHT,
                     "pixels_per_meter": PIXELS_PER_METER,
                     "origin_mileage_m": ORIGIN_MILEAGE_M},
        "frame_starts": list(FRAME_STARTS),
        "frame_defects": _frame_defect_truth(),
        "seam_segments": _seam_truth(seam_rows),
        "defect_regions": _defect_regions(),
    }
    (out / "ground_truth.json").write_text(
        json.dumps(truth, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )

    return {
        "out_dir": str(out),
        "frames": len(frames),
        "seam_segments": len(seam_rows),
        "calibration_rows": len(cal_rows),
        "panorama": [PANORAMA_WIDTH, PANORAMA_HEIGHT],
        "seed": seed,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", default="data", help="output dataset directory")
    parser.add_argument("--seed", type=int, default=SAMPLE_SEED)
    args = parser.parse_args(argv)
    summary = generate_dataset(args.out, args.seed)
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
