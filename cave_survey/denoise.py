"""Edge-preserving spatial filtering and sampling-noise reporting."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import Config


@dataclass
class DenoiseResult:
    ao_denoised: np.ndarray
    diff: np.ndarray
    max_abs_diff: float
    top_diff_pixels: list[dict[str, Any]]
    filter_time_s: float


def bilateral_smooth(
    ao: np.ndarray,
    valid: np.ndarray,
    cfg: Config,
) -> np.ndarray:
    """Bilateral (spatial x value-range) weighted average over a square window.

    The range kernel strongly down-weights neighbours whose AO differs, so
    occlusion boundaries are not blurred across.  Invalid pixels never
    contribute and keep value 0.
    """
    radius = cfg.filter_radius
    sigma_s2 = 2.0 * cfg.sigma_space * cfg.sigma_space
    sigma_r2 = 2.0 * cfg.sigma_range * cfg.sigma_range
    h, w = ao.shape
    out = np.zeros_like(ao, dtype=np.float64)
    weight_sum = np.zeros_like(ao, dtype=np.float64)
    value_sum = np.zeros_like(ao, dtype=np.float64)

    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            y0_src = max(0, dy)
            y1_src = h + min(0, dy)
            x0_src = max(0, dx)
            x1_src = w + min(0, dx)
            y0_dst = max(0, -dy)
            y1_dst = h + min(0, -dy)
            x0_dst = max(0, -dx)
            x1_dst = w + min(0, -dx)
            if y1_src <= y0_src or x1_src <= x0_src:
                continue
            src_ao = ao[y0_src:y1_src, x0_src:x1_src]
            src_valid = valid[y0_src:y1_src, x0_src:x1_src]
            dst_ao = ao[y0_dst:y1_dst, x0_dst:x1_dst]
            dst_valid = valid[y0_dst:y1_dst, x0_dst:x1_dst]
            spatial_w = math_exp(-(dx * dx + dy * dy) / sigma_s2)
            range_w = math_exp(-((dst_ao - src_ao) ** 2) / sigma_r2)
            weights = spatial_w * range_w * src_valid.astype(np.float64) * dst_valid.astype(np.float64)
            value_sum[y0_dst:y1_dst, x0_dst:x1_dst] += weights * src_ao
            weight_sum[y0_dst:y1_dst, x0_dst:x1_dst] += weights

    safe = weight_sum > 1e-12
    out[safe] = value_sum[safe] / weight_sum[safe]
    out[~valid] = 0.0
    return np.clip(out, 0.0, 1.0)


def math_exp(x: float | np.ndarray) -> np.ndarray | float:
    return np.exp(x)


def denoise_and_report(
    ao: np.ndarray,
    valid: np.ndarray,
    noise_std: np.ndarray,
    cfg: Config,
    top_k: int = 12,
) -> DenoiseResult:
    import time

    started = time.perf_counter()
    denoised = bilateral_smooth(ao, valid, cfg)
    diff = denoised - ao
    abs_diff = np.abs(diff)
    max_diff = float(abs_diff[valid].max()) if valid.any() else 0.0

    top_pixels: list[dict[str, Any]] = []
    if valid.any():
        flat_idx = np.argpartition(abs_diff[valid], -min(top_k, int(valid.sum())))
        flat_idx = flat_idx[np.argsort(abs_diff[valid][flat_idx])[::-1]]
        valid_ys, valid_xs = np.nonzero(valid)
        for rank, idx in enumerate(flat_idx[:top_k]):
            y = int(valid_ys[idx])
            x = int(valid_xs[idx])
            top_pixels.append({
                "rank": rank + 1,
                "pixel": [x, y],
                "ao_raw": round(float(ao[y, x]), 5),
                "ao_denoised": round(float(denoised[y, x]), 5),
                "diff": round(float(diff[y, x]), 5),
                "abs_diff": round(float(abs_diff[y, x]), 5),
                "sampling_noise_std": round(float(noise_std[y, x]), 5),
            })

    return DenoiseResult(
        ao_denoised=denoised,
        diff=diff,
        max_abs_diff=max_diff,
        top_diff_pixels=top_pixels,
        filter_time_s=time.perf_counter() - started,
    )


def noise_report(noise_std: np.ndarray, variance: np.ndarray, valid: np.ndarray, samples: int) -> dict[str, Any]:
    vals = noise_std[valid]
    var_vals = variance[valid]
    return {
        "samples_per_pixel": int(samples),
        "variance_formula": "p*(1-p)/K (Bernoulli estimator variance of the blocked fraction)",
        "noise_std_mean": round(float(vals.mean()), 6) if len(vals) else 0.0,
        "noise_std_max": round(float(vals.max()), 6) if len(vals) else 0.0,
        "variance_max": round(float(var_vals.max()), 8) if len(var_vals) else 0.0,
        "noise_map": "stored as noise_std array (H,W float64)",
    }
