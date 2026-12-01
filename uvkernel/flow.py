"""Deterministic dense optical flow via exhaustive windowed block matching.

The matcher searches integer displacements in a fixed range with a square
matching window and an SSD cost evaluated through summed-area tables
(``box_sum``). The returned vector field is integer-quantized as required;
each pixel also receives a reliability confidence in [0, 1] built from the
best-match residual, the best/runner-up margin and local texture strength.

No randomness and no external dependency beyond NumPy: running with the same
parameters always yields byte-identical flow/confidence arrays.
"""

from __future__ import annotations

import time
from typing import Any

import numpy as np

from .raster import box_mean, box_sum, shift_clamped


def frames_to_luminance(frames: np.ndarray) -> np.ndarray:
    arr = np.asarray(frames, dtype=np.float64)
    if arr.ndim == 3 and arr.shape[-1] == 3:
        return arr[..., 0] * 0.299 + arr[..., 1] * 0.587 + arr[..., 2] * 0.114
    if arr.ndim == 4 and arr.shape[-1] == 3:
        return (arr[..., 0] * 0.299 + arr[..., 1] * 0.587
                + arr[..., 2] * 0.114)
    return arr.astype(np.float64)


def estimate_flow_pair(a_gray: np.ndarray, b_gray: np.ndarray,
                       block_radius: int = 4, search_radius: int = 8,
                       conf_match_tau: float = 12.0,
                       conf_texture_tau: float = 14.0
                       ) -> tuple[np.ndarray, np.ndarray]:
    """Estimate the integer flow ``(dx, dy)`` mapping ``a`` to ``b``.

    ``a_gray``/``b_gray`` are HxW luminance arrays in [0, 255].
    Returns ``(flow HxWx2 int16, confidence HxW float32)``.
    """
    a = np.asarray(a_gray, dtype=np.float64)
    b = np.asarray(b_gray, dtype=np.float64)
    h, w = a.shape
    r = int(block_radius)
    radius = int(search_radius)
    win_area = float((2 * r + 1) ** 2)

    # Edge-pad so every window/search offset of an original border pixel is
    # evaluated on consistent edge-replicated support instead of clipped
    # windows and clamped shifts; the padded rim is cropped off afterwards.
    pad = radius + r + 2
    a = np.pad(a, pad_width=pad, mode="edge")
    b = np.pad(b, pad_width=pad, mode="edge")
    ph, pw = a.shape

    box_a2 = box_sum(a * a, r)
    box_b2 = box_sum(b * b, r)
    mean_a = box_mean(a, r)
    var_a = np.maximum(box_mean(a * a, r) - mean_a * mean_a, 0.0)
    texture_std = np.sqrt(var_a)

    best_ssd = np.full((ph, pw), np.inf, dtype=np.float64)
    second_ssd = np.full((ph, pw), np.inf, dtype=np.float64)
    best_dx = np.zeros((ph, pw), dtype=np.int16)
    best_dy = np.zeros((ph, pw), dtype=np.int16)

    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            b_shifted = shift_clamped(b, dy, dx)
            box_ab = box_sum(a * b_shifted, r)
            box_b2_shift = shift_clamped(box_b2, dy, dx)
            ssd = box_a2 + box_b2_shift - 2.0 * box_ab
            np.maximum(ssd, 0.0, out=ssd)
            better = ssd < best_ssd
            second_ssd = np.where(better, best_ssd,
                                  np.minimum(second_ssd, ssd))
            best_ssd = np.where(better, ssd, best_ssd)
            best_dx = np.where(better, np.int16(dx), best_dx).astype(np.int16)
            best_dy = np.where(better, np.int16(dy), best_dy).astype(np.int16)

    rmse = np.sqrt(best_ssd / win_area)
    match_quality = np.exp(-rmse / float(conf_match_tau))
    texture_score = np.clip(texture_std / float(conf_texture_tau), 0.0, 1.0)
    margin = np.clip((second_ssd - best_ssd)
                     / (second_ssd + 1e-6), 0.0, 1.0)
    confidence = np.clip(
        match_quality * (0.30 + 0.70 * texture_score)
        * (0.45 + 0.55 * margin), 0.0, 1.0
    ).astype(np.float32)
    flow = np.stack([best_dx, best_dy], axis=-1)
    flow = flow[pad:pad + h, pad:pad + w, :]
    confidence = confidence[pad:pad + h, pad:pad + w]
    return flow.astype(np.int16), confidence


def estimate_dense_flow(frames: np.ndarray,
                        flow_params: dict[str, Any] | None = None,
                        progress: bool = False
                        ) -> tuple[np.ndarray, np.ndarray]:
    """Estimate flow for every consecutive frame pair.

    Returns ``flow`` int16 (N-1, H, W, 2) and ``confidence`` float32
    (N-1, H, W).
    """
    params = dict(flow_params or {})
    gray = frames_to_luminance(frames)
    n = gray.shape[0]
    h, w = gray.shape[1:3]
    flow = np.empty((n - 1, h, w, 2), dtype=np.int16)
    conf = np.empty((n - 1, h, w), dtype=np.float32)
    start = time.time()
    for t in range(n - 1):
        flow[t], conf[t] = estimate_flow_pair(
            gray[t], gray[t + 1],
            block_radius=int(params.get("block_radius", 4)),
            search_radius=int(params.get("search_radius", 8)),
            conf_match_tau=float(params.get("conf_match_tau", 12.0)),
            conf_texture_tau=float(params.get("conf_texture_tau", 14.0)),
        )
        if progress and (t + 1) % 10 == 0:
            print(f"  flow {t + 1}/{n - 1} pairs "
                  f"({time.time() - start:.1f}s)", flush=True)
    return flow, conf
