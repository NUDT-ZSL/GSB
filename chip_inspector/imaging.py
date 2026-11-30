"""Small, dependency-light numerical imaging primitives."""

from __future__ import annotations

import math

import numpy as np


def gaussian_kernel(sigma: float) -> np.ndarray:
    if sigma <= 0:
        return np.array([1.0], dtype=np.float64)
    radius = max(1, int(math.ceil(3.0 * sigma)))
    axis = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-0.5 * (axis / sigma) ** 2)
    return kernel / kernel.sum()


def gaussian_blur(image: np.ndarray, sigma: float) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    if sigma <= 0:
        return array.copy()
    kernel = gaussian_kernel(sigma)
    radius = len(kernel) // 2
    padded = np.pad(array, ((0, 0), (radius, radius)), mode="reflect")
    horizontal = np.zeros_like(array)
    for index, weight in enumerate(kernel):
        horizontal += weight * padded[:, index : index + array.shape[1]]
    padded = np.pad(horizontal, ((radius, radius), (0, 0)), mode="reflect")
    vertical = np.zeros_like(array)
    for index, weight in enumerate(kernel):
        vertical += weight * padded[index : index + array.shape[0], :]
    return vertical


def box_filter(image: np.ndarray, radius: int) -> np.ndarray:
    if radius <= 0:
        return np.asarray(image, dtype=np.float64).copy()
    array = np.asarray(image, dtype=np.float64)
    padded = np.pad(array, radius, mode="reflect")
    integral = np.pad(padded, ((1, 0), (1, 0)), mode="constant")
    integral = integral.cumsum(axis=0).cumsum(axis=1)
    size = 2 * radius + 1
    height, width = array.shape
    y0 = np.arange(height)
    x0 = np.arange(width)
    total = (
        integral[y0[:, None] + size, x0[None, :] + size]
        - integral[y0[:, None], x0[None, :] + size]
        - integral[y0[:, None] + size, x0[None, :]]
        + integral[y0[:, None], x0[None, :]]
    )
    return total / float(size * size)


def gradients(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    array = np.asarray(image, dtype=np.float64)
    gy, gx = np.gradient(array)
    return gx, gy


def gradient_magnitude(image: np.ndarray) -> np.ndarray:
    gx, gy = gradients(image)
    return np.hypot(gx, gy)


def bilinear_sample(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    height, width = array.shape
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    x0 = np.floor(x).astype(np.int64)
    y0 = np.floor(y).astype(np.int64)
    x1 = x0 + 1
    y1 = y0 + 1
    wx = x - x0
    wy = y - y0
    x0c = np.clip(x0, 0, width - 1)
    x1c = np.clip(x1, 0, width - 1)
    y0c = np.clip(y0, 0, height - 1)
    y1c = np.clip(y1, 0, height - 1)
    top = (1.0 - wx) * array[y0c, x0c] + wx * array[y0c, x1c]
    bottom = (1.0 - wx) * array[y1c, x0c] + wx * array[y1c, x1c]
    sampled = (1.0 - wy) * top + wy * bottom
    outside = (x < 0.0) | (x > width - 1.0) | (y < 0.0) | (y > height - 1.0)
    return np.where(outside, 0.0, sampled)


def robust_sigma(values: np.ndarray) -> float:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return float("nan")
    median = np.median(finite)
    mad = np.median(np.abs(finite - median))
    return float(1.4826 * mad)


def highpass_residual(image: np.ndarray, sigma: float = 2.0) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    return array - gaussian_blur(array, sigma)


def smoothstep(edge0: float, edge1: float, value: np.ndarray) -> np.ndarray:
    if edge0 == edge1:
        return (value >= edge1).astype(np.float64)
    t = np.clip((value - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def normalize_local_contrast(image: np.ndarray) -> np.ndarray:
    array = np.asarray(image, dtype=np.float64)
    background = gaussian_blur(array, 8.0)
    local = array - background
    scale = max(robust_sigma(local), 1e-4)
    return np.clip(0.5 + 2.5 * local / scale, 0.0, 1.0)


def dilate_binary(mask: np.ndarray, radius: int) -> np.ndarray:
    result = np.asarray(mask, dtype=bool).copy()
    for _ in range(max(0, radius)):
        padded = np.pad(result, 1, mode="constant")
        result = (
            padded[1:-1, 1:-1]
            | padded[:-2, 1:-1]
            | padded[2:, 1:-1]
            | padded[1:-1, :-2]
            | padded[1:-1, 2:]
        )
    return result


def percentile_or_nan(values: np.ndarray, q: float) -> float:
    finite = np.asarray(values, dtype=np.float64)
    finite = finite[np.isfinite(finite)]
    if finite.size == 0:
        return float("nan")
    return float(np.percentile(finite, q))

