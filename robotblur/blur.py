"""Cone-weighted adaptive reprojection accumulation with energy normalisation."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import RunConfig
from .geometry import bilinear_sample, cone_weight, sample_time_grid
from .motion import MotionEstimator
from .schema import Bundle


@dataclass
class BlockResult:
    blur_u8: np.ndarray      # (m,3) uint8 final quantised colour
    accum_color: np.ndarray  # (m,3) float64 sum of cone-weighted samples (0..255)
    weight_sum: np.ndarray   # (m,) float64 sum of cone weights
    counts: np.ndarray       # (m,) int32 sample counts


def accumulate_block(bundle: Bundle, estimator: MotionEstimator, frame: int,
                     flat_idx: np.ndarray, counts: np.ndarray,
                     cfg: RunConfig) -> BlockResult:
    """Compute blur for an arbitrary flat-pixel subset.

    The function is pure per-pixel work: the full run passes every pixel index
    and the incremental run passes only the affected indices, so identical
    pixels receive bit-identical results on both paths.
    """
    flat_idx = np.asarray(flat_idx, dtype=np.int64)
    counts = np.asarray(counts, dtype=np.int32)
    m = flat_idx.size
    width = bundle.width
    v_idx, u_idx = np.divmod(flat_idx, width)
    u_float = u_idx.astype(np.float64)
    v_float = v_idx.astype(np.float64)

    color_image = bundle.color[frame].astype(np.float64)
    t_center = float(bundle.times[frame])
    exposure = float(cfg.exposure)
    t_open = t_center - exposure / 2.0

    accum = np.zeros((m, 3), dtype=np.float64)
    weight_sum = np.zeros(m, dtype=np.float64)
    n_max = int(counts.max()) if m else 1

    for k in range(n_max):
        active = counts > k
        if not np.any(active):
            continue
        t_k = sample_time_grid(counts, k, t_open, exposure)
        weight = cone_weight(t_k, t_center, exposure)
        weight = np.where(active, weight, 0.0)
        flow = estimator.flow_at(frame, t_k, idx=flat_idx)
        source_x = u_float - flow[:, 0]
        source_y = v_float - flow[:, 1]
        sampled = bilinear_sample(color_image, source_x, source_y)
        accum += weight[:, None] * sampled
        weight_sum += weight

    normalized = accum / np.maximum(weight_sum[:, None], 1e-12)
    blur_u8 = np.clip(np.round(normalized), 0, 255).astype(np.uint8)

    # Static / slow single-sample pixels fall back to the exact keyframe byte.
    single = counts == 1
    if np.any(single):
        exact = bundle.color[frame][v_idx[single], u_idx[single]]
        blur_u8[single] = exact
        accum[single] = exact.astype(np.float64)
        weight_sum[single] = 1.0

    return BlockResult(blur_u8=blur_u8, accum_color=accum,
                       weight_sum=weight_sum, counts=counts)
