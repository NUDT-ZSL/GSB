"""PSNR and windowed SSIM statistics over masked layer pixels."""

from __future__ import annotations

import math

import numpy as np


def masked_mse(reference: np.ndarray, test: np.ndarray, mask: np.ndarray) -> float:
    if not mask.any():
        return 0.0
    diff = reference.astype(np.float64) - test.astype(np.float64)
    selected = diff[mask.astype(bool)]
    return float(np.mean(selected * selected))


def psnr(reference: np.ndarray, test: np.ndarray, mask: np.ndarray, peak: float = 255.0) -> float:
    mse = masked_mse(reference, test, mask)
    if mse <= 0.0:
        return math.inf
    return float(10.0 * math.log10((peak * peak) / mse))


def _to_luma(image: np.ndarray) -> np.ndarray:
    values = image.astype(np.float64)
    return 0.299 * values[..., 0] + 0.587 * values[..., 1] + 0.114 * values[..., 2]


def _window_sum(values: np.ndarray, radius: int) -> np.ndarray:
    padded = np.pad(values, radius, mode="reflect")
    integral = np.pad(padded, ((1, 0), (1, 0)), mode="constant")
    integral = integral.cumsum(axis=0).cumsum(axis=1)
    size = 2 * radius + 1
    height, width = values.shape
    total = (
        integral[size : size + height, size : size + width]
        - integral[:height, size : size + width]
        - integral[size : size + height, :width]
        + integral[:height, :width]
    )
    return total / float(size * size)


def masked_ssim(
    reference: np.ndarray,
    test: np.ndarray,
    mask: np.ndarray,
    window_radius: int = 4,
) -> float:
    """Mean local SSIM at masked pixel centres (uniform 9x9 windows)."""

    if not mask.any():
        return 1.0
    x = _to_luma(reference)
    y = _to_luma(test)
    radius = int(window_radius)
    mu_x = _window_sum(x, radius)
    mu_y = _window_sum(y, radius)
    mu_x2 = mu_x * mu_x
    mu_y2 = mu_y * mu_y
    mu_xy = mu_x * mu_y
    sigma_x2 = _window_sum(x * x, radius) - mu_x2
    sigma_y2 = _window_sum(y * y, radius) - mu_y2
    sigma_xy = _window_sum(x * y, radius) - mu_xy
    c1 = (0.01 * 255.0) ** 2
    c2 = (0.03 * 255.0) ** 2
    numerator = (2.0 * mu_xy + c1) * (2.0 * sigma_xy + c2)
    denominator = (mu_x2 + mu_y2 + c1) * (sigma_x2 + sigma_y2 + c2)
    ssim_map = numerator / np.maximum(denominator, 1e-12)
    return float(np.mean(ssim_map[mask]))
