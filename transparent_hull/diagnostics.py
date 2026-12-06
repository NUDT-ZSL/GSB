"""Offscreen diagnostic view built from the shared fragment table."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np

from .compositing import rgb_to_u8
from .models import Camera, Scene
from .peeling import FragmentTable
from .pits import PitVisibility
from .png import write_png


_DIGITS = {
    "0": ("111", "101", "101", "101", "111"),
    "1": ("010", "110", "010", "010", "111"),
    "2": ("111", "001", "111", "100", "111"),
    "3": ("111", "001", "111", "001", "111"),
    "4": ("101", "101", "111", "001", "001"),
    "5": ("111", "100", "111", "001", "111"),
    "6": ("111", "100", "111", "101", "111"),
    "7": ("111", "001", "010", "010", "010"),
    "8": ("111", "101", "111", "101", "111"),
    "9": ("111", "101", "111", "001", "111"),
}


def _put_pixel(canvas: np.ndarray, x: int, y: int, color: np.ndarray) -> None:
    if 0 <= y < canvas.shape[0] and 0 <= x < canvas.shape[1]:
        canvas[y, x] = color


def _draw_digit(
    canvas: np.ndarray, x: int, y: int, char: str, color: np.ndarray, scale: int
) -> None:
    pattern = _DIGITS.get(char, _DIGITS["?"] if "?" in _DIGITS else _DIGITS["0"])
    for yy, row in enumerate(pattern):
        for xx, bit in enumerate(row):
            if bit == "1":
                for sy in range(scale):
                    for sx in range(scale):
                        _put_pixel(canvas, x + xx * scale + sx, y + yy * scale + sy, color)


def build_rank_map(table: FragmentTable) -> np.ndarray:
    """Rank of each coating layer in the sorted fragment list (NaN when absent)."""
    h, w = table.height, table.width
    index = {layer_id: i for i, layer_id in enumerate(table.layer_ids)}
    ranks = np.full((h, w, len(index)), np.nan, dtype=np.float64)
    for p, (v, u) in enumerate(
        (v, u) for v in range(h) for u in range(w)
    ):
        for rank, frag in enumerate(table.pixels[p]):
            if frag.kind == "coating":
                ranks[v, u, index[frag.layer_id]] = float(rank)
    return ranks


def create_diagnostic_view(
    scene: Scene,
    camera: Camera,
    table: FragmentTable,
    composite_rgb: np.ndarray,
    visibility: PitVisibility,
    over_limit_mask: np.ndarray,
    *,
    output_dir: str | Path,
) -> dict:
    """Create a scaled overlay using only the shared table/camera/visibility."""
    if camera.width != table.width or camera.height != table.height:
        raise ValueError("camera and fragment table dimensions differ")
    out = Path(output_dir)
    out.mkdir(parents=True, exist_ok=True)
    scale = 4
    base = np.clip(composite_rgb * 0.72 + 0.06, 0.0, 1.0)
    canvas = np.repeat(np.repeat(rgb_to_u8(base), scale, axis=0), scale, axis=1)

    over = np.asarray(over_limit_mask, dtype=bool)
    if over.any():
        display = np.repeat(np.repeat(over, scale, axis=0), scale, axis=1)
        canvas[display] = (
            canvas[display].astype(np.float64) * 0.55
            + np.array([210, 45, 200], dtype=np.float64) * 0.45
        ).astype(np.uint8)

    occluded_pixels = np.zeros((scene.camera.height, scene.camera.width), dtype=bool)
    visible_pixels = np.zeros_like(occluded_pixels)
    for pi, pit_id in enumerate(visibility.pit_ids):
        summary = visibility.pit_summary[pit_id]
        if summary["fully_occluded"]:
            occluded_pixels |= visibility.pit_masks[pi]
        else:
            visible_pixels |= visibility.full_visible_mask[pi]
    if occluded_pixels.any():
        yy, xx = np.mgrid[0 : scene.camera.height, 0 : scene.camera.width]
        checker = ((xx // 2 + yy // 2) % 2) == 0
        display = np.repeat(
            np.repeat(occluded_pixels & checker, scale, axis=0), scale, axis=1
        )
        canvas[display] = np.array([220, 35, 30], dtype=np.uint8)
    if visible_pixels.any():
        display = np.repeat(np.repeat(visible_pixels, scale, axis=0), scale, axis=1)
        canvas[display] = np.clip(
            canvas[display].astype(np.int16) + np.array([0, 95, 0], dtype=np.int16),
            0,
            255,
        ).astype(np.uint8)

    ranks = build_rank_map(table)
    layer_colors = {
        layer.layer_id: rgb_to_u8(layer.base_rgb[None, None, :])[0, 0]
        for layer in scene.layers
    }
    # Every 12 source pixels, draw the sorted fragment ranks left-to-right.
    for v in range(2, scene.camera.height, 12):
        for u in range(2, scene.camera.width, 12):
            pixel_ranks = []
            for li, layer_id in enumerate(table.layer_ids):
                if np.isfinite(ranks[v, u, li]):
                    pixel_ranks.append((int(round(ranks[v, u, li])), layer_id))
            for stack_i, (rank, layer_id) in enumerate(sorted(pixel_ranks)):
                color = layer_colors[layer_id]
                _draw_digit(
                    canvas,
                    u * scale + 2 + stack_i * 8 * scale,
                    v * scale + 2,
                    str(rank),
                    color,
                    2,
                )
    # Compact legend: one rank digit per coating layer at top-left.
    for li, layer_id in enumerate(table.layer_ids):
        _draw_digit(
            canvas,
            3 + li * 18,
            3,
            str(li),
            layer_colors[layer_id],
            2,
        )

    write_png(out / "diagnostic_view.png", canvas)
    np.save(out / "diagnostic_rank_map.npy", ranks)
    np.save(out / "overlay_limit_mask.npy", over)
    np.save(out / "occluded_pit_mask.npy", occluded_pixels)
    metadata = {
        "view": "diagnostic_view.png",
        "scale": scale,
        "source": "shared fragment table + shared camera pose",
        "camera": {
            "position": [float(x) for x in camera.position],
            "target": [float(x) for x in camera.target],
            "up": [float(x) for x in camera.up],
            "fov_y_deg": float(camera.fov_y_deg),
            "width": int(camera.width),
            "height": int(camera.height),
        },
        "overlay_legend": {
            "layer_rank_digits": "colored digits at 10-pixel sample grid; digit is fragment rank",
            "magenta_checker": "semi-transparent overlay count over limit",
            "red_checker": "fully occluded pit pixels from pit visibility",
            "green_tint": "pit pixels still visible at the full stack",
        },
        "layer_colors": {
            str(lid): [int(x) for x in color]
            for lid, color in layer_colors.items()
        },
        "files": {
            "rank_map": "diagnostic_rank_map.npy",
            "overlay_limit_mask": "overlay_limit_mask.npy",
            "occluded_pit_mask": "occluded_pit_mask.npy",
        },
    }
    (out / "diagnostic_metadata.json").write_text(
        json.dumps(metadata, indent=2) + "\n", encoding="utf-8"
    )
    return metadata
