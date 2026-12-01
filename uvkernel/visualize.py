"""Deterministic visualization helpers (NumPy + stdlib PNG output)."""

from __future__ import annotations

import numpy as np

from . import LAYER_BACKGROUND, LAYER_DIVER, LAYER_PARTICLE
from .raster import capsule_geometry, coordinate_grid, disc_coverage

LABEL_COLORS = np.array([
    [16, 48, 92],      # background: deep water blue
    [255, 214, 92],    # particle: warm yellow
    [72, 220, 150],    # diver: green
], dtype=np.uint8)


def colorize_labels(labels: np.ndarray) -> np.ndarray:
    return LABEL_COLORS[np.clip(labels, 0, 2)].copy()


def blend_labels(frame: np.ndarray, labels: np.ndarray,
                 alpha: float = 0.5) -> np.ndarray:
    base = np.asarray(frame, dtype=np.float64)
    color = LABEL_COLORS[np.clip(labels, 0, 2)].astype(np.float64)
    out = base * (1.0 - alpha) + color * alpha
    return np.clip(out, 0, 255).astype(np.uint8)


def flow_to_rgb(flow: np.ndarray, max_mag: float | None = None) -> np.ndarray:
    """Color-wheel visualization of a (..., 2) flow field (x right, y down)."""
    fx = flow[..., 0].astype(np.float64)
    fy = flow[..., 1].astype(np.float64)
    mag = np.hypot(fx, fy)
    if max_mag is None:
        max_mag = float(np.quantile(mag, 0.99) + 1e-6)
    hue = (np.arctan2(fy, fx) / (2.0 * np.pi) + 0.5) % 1.0
    value = np.clip(mag / max_mag, 0.0, 1.0)
    saturation = np.ones_like(value)
    return _hsv_to_rgb(hue, saturation, value)


def _hsv_to_rgb(h: np.ndarray, s: np.ndarray, v: np.ndarray) -> np.ndarray:
    h6 = h * 6.0
    sector = np.floor(h6).astype(np.int32) % 6
    f = h6 - np.floor(h6)
    p = v * (1.0 - s)
    q = v * (1.0 - s * f)
    t = v * (1.0 - s * (1.0 - f))
    r = np.zeros_like(v)
    g = np.zeros_like(v)
    b = np.zeros_like(v)
    masks = [sector == 0, sector == 1, sector == 2,
             sector == 3, sector == 4, sector == 5]
    for mask, (rr, gg, bb) in zip(masks, [
        (v, t, p), (q, v, p), (p, v, t),
        (p, q, v), (t, p, v), (v, p, q)]):
        r = np.where(mask, rr, r)
        g = np.where(mask, gg, g)
        b = np.where(mask, bb, b)
    return (np.stack([r, g, b], axis=-1) * 255.0).clip(0, 255).astype(np.uint8)


def _paint_hard_line(image: np.ndarray, p0: np.ndarray, p1: np.ndarray,
                     color: tuple[int, int, int], radius: float = 1.4) -> None:
    h, w = image.shape[:2]
    cx = (p0[0] + p1[0]) * 0.5
    cy = (p0[1] + p1[1]) * 0.5
    rad = float(np.hypot(p1[0] - p0[0], p1[1] - p0[1]) * 0.5 + radius + 2)
    x0 = max(0, int(np.floor(cx - rad)))
    x1 = min(w, int(np.ceil(cx + rad)) + 1)
    y0 = max(0, int(np.floor(cy - rad)))
    y1 = min(h, int(np.ceil(cy + rad)) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    ly, lx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
    cov, _, _ = capsule_geometry(ly, lx, tuple(p0), tuple(p1), radius, radius)
    view = image[y0:y1, x0:x1]
    view[cov >= 0.5] = np.asarray(color, dtype=np.uint8)


def _paint_hard_disc(image: np.ndarray, center: np.ndarray, radius: float,
                     color: tuple[int, int, int]) -> None:
    h, w = image.shape[:2]
    cx, cy = float(center[0]), float(center[1])
    x0 = max(0, int(np.floor(cx - radius - 2)))
    x1 = min(w, int(np.ceil(cx + radius + 2)) + 1)
    y0 = max(0, int(np.floor(cy - radius - 2)))
    y1 = min(h, int(np.ceil(cy + radius + 2)) + 1)
    if x1 <= x0 or y1 <= y0:
        return
    ly, lx = np.mgrid[y0:y1, x0:x1].astype(np.float64)
    cov = disc_coverage(ly, lx, cx, cy, radius)
    view = image[y0:y1, x0:x1]
    view[cov >= 0.5] = np.asarray(color, dtype=np.uint8)


SKELETON_EDGES = [
    ("head", "neck"), ("neck", "chest"), ("chest", "pelvis"),
    ("neck", "shoulder_L"), ("shoulder_L", "elbow_L"), ("elbow_L", "wrist_L"),
    ("neck", "shoulder_R"), ("shoulder_R", "elbow_R"), ("elbow_R", "wrist_R"),
    ("pelvis", "hip_L"), ("hip_L", "knee_L"), ("knee_L", "ankle_L"),
    ("pelvis", "hip_R"), ("hip_R", "knee_R"), ("knee_R", "ankle_R"),
    ("chest", "shoulder_L"), ("chest", "shoulder_R"),
]


def overlay_skeleton(frame: np.ndarray, joints: np.ndarray,
                    joint_names: list[str],
                    edges: list[tuple[str, str]] | None = None,
                    joint_color: tuple[int, int, int] = (255, 255, 255),
                    bone_color: tuple[int, int, int] = (255, 220, 90),
                    active_name: str | None = "wrist_L") -> np.ndarray:
    out = np.asarray(frame).copy()
    index = {name: i for i, name in enumerate(joint_names)}
    edges = edges or SKELETON_EDGES
    for a, b in edges:
        if a in index and b in index:
            _paint_hard_line(out, joints[index[a]], joints[index[b]],
                             bone_color, radius=1.3)
    for name, i in index.items():
        color = (255, 80, 80) if name == active_name else joint_color
        _paint_hard_disc(out, joints[i], 2.6 if name == active_name else 2.0,
                         color)
    return out


def overlay_trajectory(frame: np.ndarray, points: np.ndarray,
                       color: tuple[int, int, int] = (255, 80, 80),
                       radius: float = 1.6) -> np.ndarray:
    out = np.asarray(frame).copy()
    for i in range(len(points) - 1):
        _paint_hard_line(out, points[i], points[i + 1], color, radius=radius)
    for p in points:
        _paint_hard_disc(out, p, radius + 0.6, color)
    return out


def contact_sheet(tiles: list[np.ndarray], cols: int = 4,
                  pad: int = 3, bg: tuple[int, int, int] = (10, 10, 10)
                  ) -> np.ndarray:
    if not tiles:
        raise ValueError("no tiles")
    th, tw = tiles[0].shape[:2]
    rows = int(np.ceil(len(tiles) / cols))
    sheet = np.full((rows * (th + pad) + pad, cols * (tw + pad) + pad, 3),
                    bg, dtype=np.uint8)
    for k, tile in enumerate(tiles):
        r, c = divmod(k, cols)
        y = pad + r * (th + pad)
        x = pad + c * (tw + pad)
        if tile.ndim == 2:
            tile = np.stack([tile] * 3, axis=-1)
        sheet[y:y + th, x:x + tw] = tile[:, :, :3]
    return sheet
