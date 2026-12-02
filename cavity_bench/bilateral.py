"""Edge-preserving bilateral filter for signed detail layers (NumPy only)."""

from __future__ import annotations

import numpy as np

from .config import LevelBFConfig
from .imaging import _pad_mode


def bilateral_filter(detail: np.ndarray, cfg: LevelBFConfig, boundary: str = "edge") -> np.ndarray:
    """Shift-and-accumulate bilateral filter.

    weight(i,j) = exp(-(dx^2+dy^2)/(2 sigma_s^2)) * exp(-(d_value^2)/(2 sigma_r^2))
    Spatial domain sigma/radius and range sigma are per-level configurable.
    """
    d = np.asarray(detail, dtype=np.float64)
    radius = cfg.effective_radius()
    padded = np.pad(d, radius, mode=_pad_mode(boundary))
    h, w = d.shape
    spatial_den = 2.0 * cfg.sigma_spatial * cfg.sigma_spatial
    range_den = 2.0 * cfg.sigma_range * cfg.sigma_range

    accum = np.zeros_like(d)
    weight_sum = np.zeros_like(d)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            neighbor = padded[radius + dy:radius + dy + h, radius + dx:radius + dx + w]
            spatial_w = np.exp(-(dy * dy + dx * dx) / spatial_den)
            value_diff = neighbor - d
            range_w = np.exp(-(value_diff * value_diff) / range_den)
            weights = spatial_w * range_w
            accum += weights * neighbor
            weight_sum += weights
    return np.ascontiguousarray(accum / np.maximum(weight_sum, 1e-12))


def filter_detail(detail: np.ndarray, sigma_spatial: float, sigma_range: float,
                 radius: int | None = None) -> np.ndarray:
    return bilateral_filter(
        detail, LevelBFConfig(sigma_spatial=sigma_spatial, sigma_range=sigma_range, radius=radius)
    )
