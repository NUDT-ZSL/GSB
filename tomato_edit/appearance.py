"""Conditional fruit appearance synthesis inside the object mask."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .masks import bbox, centroid


@dataclass(frozen=True)
class AppearanceResult:
    edited_full: np.ndarray
    object_full: np.ndarray
    stats: dict[str, Any]


def _sigmoid(x: np.ndarray) -> np.ndarray:
    return 1.0 / (1.0 + np.exp(-np.clip(x, -30.0, 30.0)))


def _box3(array: np.ndarray) -> np.ndarray:
    p = np.pad(array, 1, mode="edge")
    return (
        p[:-2, :-2]
        + p[:-2, 1:-1]
        + p[:-2, 2:]
        + p[1:-1, :-2]
        + p[1:-1, 1:-1]
        + p[1:-1, 2:]
        + p[2:, :-2]
        + p[2:, 1:-1]
        + p[2:, 2:]
    ) / 9.0


def _z(z: np.ndarray, index: int) -> float:
    if index >= z.size:
        return 0.0
    return float(np.tanh(z[index]))


def _estimated_fruit_color(crop: np.ndarray, mask: np.ndarray, fruit_like: np.ndarray) -> np.ndarray:
    selected = mask & (fruit_like > 0.55)
    if np.count_nonzero(selected) >= 8:
        return np.median(crop[selected].astype(np.float64), axis=0)
    weighted = mask.astype(np.float64) * fruit_like
    if weighted.sum() > 1e-6:
        return (crop.astype(np.float64) * weighted[..., None]).sum(
            axis=(0, 1)
        ) / weighted.sum()
    return np.array([198.0, 60.0, 50.0])


def _procedural_fruit(
    crop: np.ndarray,
    mask: np.ndarray,
    fruit_like: np.ndarray,
    z: np.ndarray,
) -> np.ndarray:
    height, width = mask.shape
    center = centroid(mask)
    bb = bbox(mask)
    if center is None or bb is None:
        return crop.astype(np.float64).copy()
    cx, cy = center
    x0, y0, x1, y1 = bb
    rx = max((x1 - x0) / 2.0, 1.0)
    ry = max((y1 - y0) / 2.0, 1.0)
    yy, xx = np.mgrid[0:height, 0:width]
    u = (xx - cx) / rx
    v = (yy - cy) / ry
    q = np.clip(u * u + v * v, 0.0, 1.0)
    sphere = np.sqrt(1.0 - q)
    shade = 0.53 + 0.47 * sphere
    base = _estimated_fruit_color(crop, mask, fruit_like)

    t0, t1, t2 = _z(z, 0), _z(z, 1), _z(z, 2)
    tint = np.array(
        [
            0.28 * t0 + 0.08 * t1,
            -0.10 * t0 + 0.20 * t2,
            0.10 * t1 + 0.18 * t2,
        ]
    )
    field = np.tanh(
        1.2 * _z(z, 6) * u
        + 1.0 * _z(z, 7) * v
        + 0.7 * _z(z, 8) * u * v
    )
    stripe = 1.0 + 0.032 * np.sin(15.0 * sphere + 2.1 * t0)
    rgb = base[None, None, :] * (shade * stripe)[..., None]
    rgb += 44.0 * np.clip(tint, -1.0, 1.0)[None, None, :] * shade[..., None]
    rgb *= 1.0 + 0.035 * field[..., None]

    hx = cx - 0.33 * rx
    hy = cy - 0.36 * ry
    sigma = max(0.24 * rx, 1.0)
    glint = np.exp(
        -((xx - hx) ** 2 + (yy - hy) ** 2) / (2.0 * sigma * sigma)
    )
    rgb += (128.0 + 34.0 * _z(z, 4)) * glint[..., None]
    rgb[..., 0] += 10.0 * sphere
    return np.clip(rgb, 0, 255)


def synthesize_appearance(
    frame: np.ndarray,
    mask: np.ndarray,
    latent: np.ndarray,
    action: str,
) -> AppearanceResult:
    """Generate an edited full frame and a masked object layer."""

    original = np.asarray(frame, dtype=np.uint8)
    if original.ndim != 3 or original.shape[2] != 3:
        raise ValueError("frame must be an RGB uint8 array")
    mask_bool = np.asarray(mask, dtype=bool)
    if mask_bool.shape != original.shape[:2]:
        raise ValueError("mask and frame dimensions differ")
    if not mask_bool.any():
        return AppearanceResult(
            edited_full=original.copy(),
            object_full=np.zeros_like(original),
            stats={"action": action, "mask_pixels": 0},
        )

    bb = bbox(mask_bool)
    if bb is None:
        return AppearanceResult(
            edited_full=original.copy(),
            object_full=np.zeros_like(original),
            stats={"action": action, "mask_pixels": 0},
        )
    x0, y0, x1, y1 = bb
    raw_crop = original[y0:y1, x0:x1].astype(np.float64)
    mask_crop = mask_bool[y0:y1, x0:x1]
    z = np.asarray(latent, dtype=np.float64).reshape(-1)

    r = raw_crop[..., 0]
    g = raw_crop[..., 1]
    b = raw_crop[..., 2]
    redness = (r - 0.50 * g - 0.50 * b - 20.0) / 30.0
    fruit_like = _sigmoid(redness)
    procedural = _procedural_fruit(raw_crop, mask_crop, fruit_like, z)

    height, width = mask_crop.shape
    cy, cx = np.mgrid[0:height, 0:width]
    center = centroid(mask_crop)
    if center is None:
        center = ((width - 1) / 2.0, (height - 1) / 2.0)
    cxx, cyy = center
    bbc = bbox(mask_crop)
    assert bbc is not None
    bx0, by0, bx1, by1 = bbc
    rx = max((bx1 - bx0) / 2.0, 1.0)
    ry = max((by1 - by0) / 2.0, 1.0)
    u = (cx - cxx) / rx
    v = (cy - cyy) / ry
    field = np.tanh(
        1.0 * _z(z, 6) * u
        + 0.8 * _z(z, 7) * v
        + 0.5 * _z(z, 8) * u * v
    )

    edited = raw_crop.copy()
    weight_soft = (0.22 + 0.78 * fruit_like) * mask_crop
    texture = 1.0 + 0.030 * field

    if action == "deocclude":
        green = (g > r * 1.08) & (g > b * 1.20)
        fill_region = mask_crop & green & (v > -0.55)
        alpha = np.clip((0.62 - fruit_like) / 0.32, 0.0, 1.0)
        alpha = _box3(alpha * fill_region)
        alpha = np.clip(alpha * mask_crop, 0.0, 1.0)
        edited = raw_crop * (1.0 - alpha[..., None]) + procedural * alpha[..., None]
        edited = edited * texture[..., None]
        edited += (
            18.0 + 8.0 * _z(z, 4)
        ) * fruit_like[..., None] * mask_crop[..., None]
    elif action == "recolor":
        orange = np.array([232.0, 126.0, 52.0])
        purple = np.array([150.0, 62.0, 154.0])
        mix = 0.5 + 0.5 * _z(z, 1)
        target = orange * (1.0 - mix) + purple * mix
        hue_mix = 0.58 + 0.18 * _z(z, 5)
        shaded = target[None, None, :] * (
            0.55 + 0.45 * np.sqrt(np.clip(1.0 - (u * u + v * v), 0.0, 1.0))
        )[..., None]
        shaded += 82.0 * np.exp(
            -(
                (cx - (cxx - 0.32 * rx)) ** 2
                + (cy - (cyy - 0.36 * ry)) ** 2
            )
            / (2.0 * (0.23 * rx) ** 2)
        )[..., None]
        apply = (mask_crop * fruit_like * hue_mix)[..., None]
        edited = edited * (1.0 - apply) + shaded * apply
        edited = edited * texture[..., None]
    else:
        boost = 0.12 + 0.20 * (0.5 + 0.5 * _z(z, 3))
        edited = edited + (255.0 - edited) * (
            boost * weight_soft[..., None]
        )
        spec = np.exp(
            -(
                (cx - (cxx - 0.33 * rx)) ** 2
                + (cy - (cyy - 0.35 * ry)) ** 2
            )
            / (2.0 * (0.20 * rx) ** 2)
        )
        edited += (
            58.0 + 22.0 * _z(z, 4)
        ) * spec[..., None] * fruit_like[..., None]
        edited *= texture[..., None]

    edited = np.where(mask_crop[..., None], edited, raw_crop)
    edited = np.clip(np.rint(edited), 0, 255).astype(np.uint8)

    edited_full = original.copy()
    edited_full[y0:y1, x0:x1] = edited
    object_full = np.zeros_like(original)
    object_full[y0:y1, x0:x1] = np.where(mask_crop[..., None], edited, 0)
    changed = np.any(edited != raw_crop.astype(np.uint8), axis=2) & mask_crop
    stats = {
        "action": action,
        "bbox_xyxy": [int(x0), int(y0), int(x1), int(y1)],
        "mask_pixels": int(np.count_nonzero(mask_crop)),
        "changed_mask_pixels": int(np.count_nonzero(changed)),
        "mean_abs_change_in_mask": float(
            np.mean(
                np.abs(
                    edited.astype(np.int16)
                    - raw_crop.astype(np.int16)
                )[mask_crop]
            )
        )
        if mask_crop.any()
        else 0.0,
        "fruit_like_mean": float(fruit_like[mask_crop].mean())
        if mask_crop.any()
        else 0.0,
    }
    return AppearanceResult(edited_full=edited_full, object_full=object_full, stats=stats)
