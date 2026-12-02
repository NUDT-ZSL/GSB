"""Local gradient-variance driven per-pixel adaptive gain with clip records."""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import GainConfig
from .imaging import local_mean_var, sobel_magnitude


@dataclass
class GainResult:
    gain: np.ndarray
    record: dict


def adaptive_gain(filtered_detail: np.ndarray, cfg: GainConfig) -> GainResult:
    """Compute gain map from local variance of the detail-layer gradient.

    Low local gradient variance (flat noise areas) -> low gain; high variance
    (structure/edges) -> high gain. The unclipped affine response is hard-clipped
    to [clip_low, clip_high] and every clip event is counted.
    """
    gradient = sobel_magnitude(filtered_detail)
    _mean_grad, grad_var = local_mean_var(gradient, cfg.window)
    reference = float(np.percentile(grad_var, cfg.ref_percentile))
    scale_ref = reference + 1e-12
    response = grad_var / (grad_var + cfg.tau * scale_ref)
    response = np.clip(response, 0.0, 1.0)

    gain_raw = cfg.nominal * (cfg.flat_weight + cfg.edge_weight * response)
    clipped_low_mask = gain_raw < cfg.clip_low
    clipped_high_mask = gain_raw > cfg.clip_high
    gain = np.clip(gain_raw, cfg.clip_low, cfg.clip_high)

    total = int(gain.size)
    record = {
        "enabled": cfg.enabled,
        "window": cfg.window,
        "tau": cfg.tau,
        "ref_percentile": cfg.ref_percentile,
        "gradient_variance_reference": reference,
        "response_mean": float(response.mean()),
        "gain_raw_mean": float(gain_raw.mean()),
        "gain_mean": float(gain.mean()),
        "gain_min": float(gain.min()),
        "gain_max": float(gain.max()),
        "clip_low": cfg.clip_low,
        "clip_high": cfg.clip_high,
        "n_clip_low": int(clipped_low_mask.sum()),
        "n_clip_high": int(clipped_high_mask.sum()),
        "clip_low_fraction": float(clipped_low_mask.sum()) / total,
        "clip_high_fraction": float(clipped_high_mask.sum()) / total,
        "total_pixels": total,
    }
    return GainResult(gain=gain.astype(np.float64), record=record)


def apply_gain(filtered_detail: np.ndarray, gain_map: np.ndarray, enabled: bool = True) -> np.ndarray:
    if not enabled:
        return np.asarray(filtered_detail, dtype=np.float64)
    return np.ascontiguousarray(filtered_detail * gain_map)
