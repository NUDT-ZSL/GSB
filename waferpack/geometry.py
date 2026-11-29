"""Polygon generation, camera poses, and exact pixel-centre rasterization."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .config import (
    BASE_BLEND_ALPHAS,
    BASE_PALETTES,
    BACKGROUND_RGB,
    FPS,
    HEIGHT,
    LAYERS,
    N_FRAMES,
    REVISION_BLEND_UPDATES,
    REVISION_PALETTE_UPDATES,
    SEED,
    SHOTS,
    WIDTH,
)


def _rect(x0: float, y0: float, x1: float, y1: float) -> list[list[float]]:
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _octagon(cx: float, cy: float, rx: float, ry: float) -> list[list[float]]:
    points = []
    for index in range(8):
        theta = math.pi / 8.0 + index * math.pi / 4.0
        points.append([cx + rx * math.cos(theta), cy + ry * math.sin(theta)])
    return points


def _layer_polygons() -> dict[int, list[dict[str, Any]]]:
    """Return intentionally dense layout geometry with fine metal gratings."""

    metal: list[dict[str, Any]] = [
        {"material": "interconnect", "points": _rect(18.0, 14.0, 142.0, 106.0)},
        {"material": "barrier", "points": _rect(22.0, 18.0, 138.0, 102.0)},
    ]

    # Thin copper gratings make the metal layer transform-sensitive.
    for x in np.arange(28.0, 134.0, 8.0):
        metal.append(
            {
                "material": "trace",
                "points": _rect(float(x), 23.0, float(x + 1.15), 97.0),
            }
        )
    for y in np.arange(26.0, 97.0, 7.0):
        metal.append(
            {
                "material": "trace",
                "points": _rect(24.0, float(y), 136.0, float(y + 0.85)),
            }
        )
    for y in (36.0, 56.0, 76.0):
        for x in (42.0, 60.0, 78.0, 96.0, 114.0):
            metal.append(
                {
                    "material": "via",
                    "points": _octagon(float(x), float(y), 2.2, 1.7),
                }
            )

    dielectric = [
        {"material": "ild", "points": _rect(3.0, 7.0, 18.0, 113.0)},
        {"material": "field", "points": _rect(142.0, 7.0, 157.0, 113.0)},
        {"material": "ild", "points": _rect(3.0, 4.0, 157.0, 15.0)},
        {"material": "field", "points": _rect(3.0, 105.0, 157.0, 116.0)},
        {"material": "liner", "points": _rect(53.0, 44.0, 107.0, 47.0)},
        {"material": "liner", "points": _rect(53.0, 73.0, 107.0, 76.0)},
    ]

    passivation = [
        {"material": "passivation", "points": _rect(12.0, 9.0, 148.0, 17.0)},
        {"material": "rim", "points": _rect(12.0, 103.0, 148.0, 111.0)},
        {"material": "passivation", "points": _rect(12.0, 17.0, 19.0, 103.0)},
        {"material": "rim", "points": _rect(141.0, 17.0, 148.0, 103.0)},
        {"material": "opening", "points": _octagon(80.0, 60.0, 5.0, 4.0)},
        {
            "material": "rim",
            "points": _rect(74.0, 10.0, 78.0, 16.0),
            "visible_window": [18, 23],
        },
    ]
    return {0: metal, 1: dielectric, 2: passivation}


def camera_for_frame(frame_index: int) -> dict[str, float]:
    shot = next(s for s in SHOTS if s["start_frame"] <= frame_index <= s["end_frame"])
    local = frame_index - int(shot["start_frame"])
    if shot["shot_id"] == 0:
        scale = 1.020 + 0.0025 * local
        tx = -7.0 + 0.95 * local
        ty = -3.0 + 0.55 * local
        rotation = -1.1 + 0.20 * local
    elif shot["shot_id"] == 1:
        scale = 1.075 - 0.0035 * local
        tx = 5.0 - 1.20 * local
        ty = 3.0 - 0.70 * local
        rotation = 1.4 - 0.24 * local
    else:
        scale = 0.995 + 0.0025 * local
        tx = -4.0 + 0.75 * local
        ty = 2.0 - 0.35 * local
        rotation = 0.35 + 0.12 * local
    return {
        "scale": float(scale),
        "tx": float(tx),
        "ty": float(ty),
        "rotation_deg": float(rotation),
        "center_x": WIDTH / 2.0,
        "center_y": HEIGHT / 2.0,
    }


def transform_points(points: Iterable[Iterable[float]], camera: dict[str, float]) -> np.ndarray:
    pts = np.asarray(list(points), dtype=np.float64)
    cx = float(camera["center_x"])
    cy = float(camera["center_y"])
    theta = math.radians(float(camera["rotation_deg"]))
    cos_t = math.cos(theta)
    sin_t = math.sin(theta)
    scale = float(camera["scale"])
    x = scale * (cos_t * (pts[:, 0] - cx) - sin_t * (pts[:, 1] - cy))
    y = scale * (sin_t * (pts[:, 0] - cx) + cos_t * (pts[:, 1] - cy))
    x = x + cx + float(camera["tx"])
    y = y + cy + float(camera["ty"])
    return np.stack((x, y), axis=1)


def rasterize_polygon(
    points: np.ndarray,
    width: int,
    height: int,
) -> np.ndarray:
    """Fill a polygon using even-odd scanlines at integer pixel centres.

    A pixel (x, y) is inside when its centre (x+0.5, y+0.5) lies in the
    polygon. The rule is deliberately explicit so independent references can
    reproduce boundaries exactly.
    """

    out = np.zeros((height, width), dtype=bool)
    if len(points) < 3:
        return out
    pts = np.asarray(points, dtype=np.float64)
    y_min = max(0, int(math.floor(float(np.min(pts[:, 1])) - 0.5)))
    y_max = min(height - 1, int(math.ceil(float(np.max(pts[:, 1])) - 0.5)))
    x_centres = np.arange(width, dtype=np.float64) + 0.5
    if y_max < y_min:
        return out

    edge_count = len(pts)
    for y in range(y_min, y_max + 1):
        yc = y + 0.5
        crossings: list[float] = []
        for edge_index in range(edge_count):
            x0, y0 = pts[edge_index]
            x1, y1 = pts[(edge_index + 1) % edge_count]
            if y0 == y1:
                continue
            lower = min(y0, y1)
            upper = max(y0, y1)
            if not (lower <= yc < upper):
                continue
            x = x0 + (yc - y0) * (x1 - x0) / (y1 - y0)
            crossings.append(float(x))
        if len(crossings) < 2:
            continue
        crossings.sort()
        for index in range(0, len(crossings) - 1, 2):
            x_start = crossings[index]
            x_end = crossings[index + 1]
            out[y, (x_centres >= x_start) & (x_centres < x_end)] = True
    return out


def build_layout() -> dict[str, Any]:
    polygons = _layer_polygons()
    layers = []
    for spec in LAYERS:
        layers.append(
            {
                "layer_id": spec.layer_id,
                "name": spec.name,
                "palette_version": 1,
                "palette": BASE_PALETTES[spec.layer_id],
                "min_psnr": spec.min_psnr,
                "min_ssim": spec.min_ssim,
                "polygons": polygons[spec.layer_id],
            }
        )

    weights = []
    for spec in LAYERS:
        for shot in SHOTS:
            weights.append(
                {
                    "layer_id": spec.layer_id,
                    "shot_id": shot["shot_id"],
                    "alpha": BASE_BLEND_ALPHAS[spec.layer_id][shot["shot_id"]],
                    "blend_version": 1,
                }
            )

    frames = []
    for frame_index in range(N_FRAMES):
        shot = next(s for s in SHOTS if s["start_frame"] <= frame_index <= s["end_frame"])
        frames.append(
            {
                "frame_index": frame_index,
                "timestamp_ms": int(round(frame_index * 1000.0 / FPS)),
                "shot_id": int(shot["shot_id"]),
                "camera": camera_for_frame(frame_index),
            }
        )

    return {
        "schema_version": 1,
        "seed": SEED,
        "width": WIDTH,
        "height": HEIGHT,
        "fps": FPS,
        "block_size": 8,
        "layer_order": [0, 1, 2],
        "shots": list(SHOTS),
        "layers": layers,
        "blend_table": {
            "version": 1,
            "background_rgb": list(BACKGROUND_RGB),
            "weights": weights,
        },
        "frames": frames,
        "layout_units": "pixel",
        "raster_rule": "even-odd; pixel centre (x+0.5,y+0.5); left/top inclusive, right/bottom exclusive",
    }


def build_revision_spec() -> dict[str, Any]:
    return {
        "schema_version": 1,
        "revision_id": 2,
        "from_revision": 1,
        "description": (
            "Metal palette refresh, dielectric shot-1 alpha refinement, and "
            "passivation end-of-timeline palette refresh."
        ),
        "palette_updates": list(REVISION_PALETTE_UPDATES),
        "blend_updates": list(REVISION_BLEND_UPDATES),
    }
