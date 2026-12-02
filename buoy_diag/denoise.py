"""Deterministic edge-preserving denoising."""

from __future__ import annotations

import numpy as np


def bilateral_filter(
    image: np.ndarray,
    *,
    radius: int = 2,
    sigma_spatial: float = 1.35,
    sigma_range: float = 19.0,
) -> np.ndarray:
    """Apply a small bilateral filter to a 2-D uint8 image.

    The implementation is intentionally dependency-light and deterministic.
    It preserves high-contrast fiducial edges while suppressing sensor noise,
    rain speckle and low-amplitude sea texture.
    """

    arr = np.asarray(image)
    if arr.ndim != 2:
        raise ValueError("bilateral_filter expects a 2-D grayscale image")
    src = arr.astype(np.float64)
    padded = np.pad(src, radius, mode="edge")
    height, width = src.shape
    result = np.zeros_like(src)
    weight_sum = np.zeros_like(src)

    spatial = np.empty((2 * radius + 1, 2 * radius + 1), dtype=np.float64)
    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            spatial[dy + radius, dx + radius] = np.exp(-(dx * dx + dy * dy) / (2.0 * sigma_spatial**2))

    for dy in range(-radius, radius + 1):
        for dx in range(-radius, radius + 1):
            shifted = padded[radius + dy : radius + dy + height, radius + dx : radius + dx + width]
            range_weight = np.exp(-((shifted - src) ** 2) / (2.0 * sigma_range**2))
            weight = spatial[dy + radius, dx + radius] * range_weight
            result += weight * shifted
            weight_sum += weight

    filtered = result / np.maximum(weight_sum, 1e-12)
    return np.clip(np.rint(filtered), 0, 255).astype(np.uint8)
