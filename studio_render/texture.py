"""Procedural background texture generation (requirements 1 and 8).

A tile is a pure function of ``(skin, frame_no, tile_coordinates)``.  Every
noise sample hashes the explicit tuple ``(pattern_seed, layer, frame, x, y)``
in :mod:`studio_render.rand`, so the result never depends on block order,
worker thread identity or scheduling.
"""

from __future__ import annotations

import math
import numpy as np

from .model import Project, Skin, FrameSpec, Octave
from . import rand

# Number of float64 scratch buffers held while rendering one tile.  Used to
# enforce the per-thread block memory budget in a reproducible, portable way.
SCRATCH_BUFFERS = 6


def estimate_tile_bytes(tile_w: int, tile_h: int) -> int:
    """Peak per-tile memory estimate: six float64 scratch buffers plus output."""
    pixels = int(tile_w) * int(tile_h)
    scratch = pixels * 8 * SCRATCH_BUFFERS
    output = pixels * 3 * 8
    return scratch + output


def _region_mask(octave: Octave, px: np.ndarray, py: np.ndarray) -> np.ndarray:
    if octave.region is None:
        return np.ones_like(px, dtype=bool)
    x, y, w, h = octave.region
    return (px >= x) & (px < x + w) & (py >= y) & (py < y + h)


def tile_intersects_region(octave: Octave, tx: int, ty: int,
                           frame: FrameSpec) -> bool:
    """Whether tile ``(tx, ty)`` can receive any contribution from ``octave``."""
    if octave.region is None:
        return True
    x, y, w, h = octave.region
    x0 = tx * frame.tile_w
    y0 = ty * frame.tile_h
    x1 = min(x0 + frame.tile_w, frame.width)
    y1 = min(y0 + frame.tile_h, frame.height)
    return x1 > x and y1 > y and x0 < x + w and y0 < y + h


def octave_tiles(octave: Octave, project: Project) -> set[tuple[int, int]]:
    cols, rows = project.tile_grid()
    return {(tx, ty)
            for tx in range(cols)
            for ty in range(rows)
            if tile_intersects_region(octave, tx, ty, project.frame)}


def render_tile(skin: Skin, frame_spec: FrameSpec, frame_no: int,
                tx: int, ty: int) -> np.ndarray:
    """Render one background tile as an ``H x W x 3`` float64 RGB buffer."""
    x0 = tx * frame_spec.tile_w
    y0 = ty * frame_spec.tile_h
    w = min(frame_spec.tile_w, frame_spec.width - x0)
    h = min(frame_spec.tile_h, frame_spec.height - y0)

    local_x = np.arange(w, dtype=np.float64)
    local_y = np.arange(h, dtype=np.float64)
    px = local_x[None, :] + np.float64(x0)
    py = local_y[:, None] + np.float64(y0)

    angle = math.radians(float(skin.gradient["angle_deg"]))
    dx = math.cos(angle)
    dy = math.sin(angle)
    diag = max(1.0, abs(dx) * frame_spec.width + abs(dy) * frame_spec.height)
    projection = (px * dx + py * dy - 0.0) / diag
    t = np.clip(
        projection + float(skin.gradient.get("offset", 0.0)), 0.0, 1.0
    )

    color_a = np.asarray(skin.palette["background_a"], dtype=np.float64)
    color_b = np.asarray(skin.palette["background_b"], dtype=np.float64)
    base = color_a[None, None, :] * (1.0 - t[..., None]) \
        + color_b[None, None, :] * t[..., None]

    fbm = np.zeros((h, w), dtype=np.float64)
    for octave in skin.octaves:
        freq = np.float64(octave.frequency)
        nx = px * freq
        ny = py * freq + np.float64(frame_no) * np.float64(
            skin.gradient.get("frame_drift", 0.0)
        )
        if octave.noise == "value":
            sample = rand.value_noise_2d(
                skin.pattern_seed, octave.index, frame_no, nx, ny
            ) * 2.0 - 1.0
        else:
            sample = rand.gradient_noise_2d(
                skin.pattern_seed, octave.index, frame_no, nx, ny
            )
        mask = _region_mask(octave, px, py)
        fbm = fbm + np.where(mask, sample * np.float64(octave.amplitude), 0.0)

    shade = 1.0 + 0.35 * np.clip(fbm, -1.0, 1.0)
    return np.clip(base * shade[..., None], 0.0, 255.0)
