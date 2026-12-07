"""Mask-constrained compositing with a smooth, gradient-aware edge band."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from . import config
from .masks import boundary_mask, inside_band_distance, _pad_false


def _smoothstep(x: np.ndarray) -> np.ndarray:
    t = np.clip(x, 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


@dataclass(frozen=True)
class CompositeResult:
    image: np.ndarray
    alpha: np.ndarray
    stats: dict[str, Any]


def _boundary_gradient_stats(
    original: np.ndarray, composited: np.ndarray, mask: np.ndarray
) -> dict[str, float]:
    """Measure seam suppression relative to the original cross-edge gradient."""
    m = mask.astype(bool)
    boundary = boundary_mask(m)
    pad_orig = np.pad(
        original.astype(np.float64), ((1, 1), (1, 1), (0, 0)), mode="edge"
    )
    pad_comp = np.pad(
        composited.astype(np.float64), ((1, 1), (1, 1), (0, 0)), mode="edge"
    )
    pad_mask = _pad_false(m, 1)
    h, w = m.shape
    diffs: list[np.ndarray] = []
    outside_grad_change = 0.0
    for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
        p_mask = pad_mask[1 : h + 1, 1 : w + 1]
        q_mask = pad_mask[1 + dy : h + 1 + dy, 1 + dx : w + 1 + dx]
        crossing = boundary & p_mask & ~q_mask
        if not crossing.any():
            continue
        p_o = pad_orig[1 : h + 1, 1 : w + 1][crossing]
        q_o = pad_orig[1 + dy : h + 1 + dy, 1 + dx : w + 1 + dx][crossing]
        p_c = pad_comp[1 : h + 1, 1 : w + 1][crossing]
        q_c = pad_comp[1 + dy : h + 1 + dy, 1 + dx : w + 1 + dx][crossing]
        diffs.append(
            np.abs((p_c - q_c) - (p_o - q_o)).reshape(-1)
        )
    if not diffs:
        return {
            "boundary_gradient_change_mean": 0.0,
            "boundary_gradient_continuity": 1.0,
            "background_gradient_change": 0.0,
        }
    merged = np.concatenate(diffs)
    mean_change = float(merged.mean()) if merged.size else 0.0
    continuity = float(1.0 - min(mean_change / 255.0, 1.0))
    return {
        "boundary_gradient_change_mean": round(mean_change, 10),
        "boundary_gradient_continuity": round(continuity, 10),
        "background_gradient_change": outside_grad_change,
    }


def composite_frame(
    original: np.ndarray,
    edited_object: np.ndarray,
    mask: np.ndarray,
    *,
    band: int = config.BOUNDARY_BAND,
) -> CompositeResult:
    """Blend the generated object back while preserving outside pixels."""

    orig = np.asarray(original, dtype=np.uint8)
    edit = np.asarray(edited_object, dtype=np.uint8)
    m = np.asarray(mask, dtype=bool)
    if orig.shape != edit.shape or m.shape != orig.shape[:2]:
        raise ValueError("original, edit and mask shapes must agree")
    if band < 1:
        raise ValueError("band must be >= 1")
    out = orig.copy()
    if not m.any():
        return CompositeResult(
            image=out,
            alpha=np.zeros(m.shape, dtype=np.float32),
            stats={
                "mask_pixels": 0,
                "outside_pixels": int(m.size),
                "outside_changed_pixels": 0,
                "outside_change_rate": 0.0,
                "boundary_pixels": 0,
                "boundary_delta_mean": 0.0,
                "boundary_gradient_change_mean": 0.0,
                "boundary_gradient_continuity": 1.0,
                "background_gradient_change": 0.0,
                "band": int(band),
            },
        )
    dist = inside_band_distance(m, band)
    alpha = _smoothstep(dist.astype(np.float64) / float(band))
    alpha = np.where(m, alpha, 0.0)
    blended = (
        orig.astype(np.float64) * (1.0 - alpha[..., None])
        + edit.astype(np.float64) * alpha[..., None]
    )
    out[m] = np.clip(np.rint(blended[m]), 0, 255).astype(np.uint8)
    outside = ~m
    outside_changed = int(
        np.count_nonzero(np.any(out[outside] != orig[outside], axis=1))
    )
    boundary = boundary_mask(m)
    boundary_delta = np.abs(
        out[boundary].astype(np.int16) - orig[boundary].astype(np.int16)
    )
    grad_stats = _boundary_gradient_stats(orig, out, m)
    stats = {
        "mask_pixels": int(np.count_nonzero(m)),
        "outside_pixels": int(np.count_nonzero(outside)),
        "outside_changed_pixels": outside_changed,
        "outside_change_rate": (
            round(outside_changed / float(np.count_nonzero(outside)), 10)
            if outside.any()
            else 0.0
        ),
        "boundary_pixels": int(np.count_nonzero(boundary)),
        "boundary_delta_mean": round(
            float(boundary_delta.mean()) if boundary_delta.size else 0.0, 10
        ),
        **grad_stats,
        "band": int(band),
    }
    return CompositeResult(
        image=np.ascontiguousarray(out),
        alpha=alpha.astype(np.float32),
        stats=stats,
    )
