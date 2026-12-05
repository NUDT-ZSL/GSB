from __future__ import annotations

import math

import numpy as np


def gaussian_kernel_1d(sigma: float, radius: int | None = None) -> np.ndarray:
    if sigma <= 0:
        return np.asarray([1.0], dtype=np.float64)
    if radius is None:
        radius = max(1, int(math.ceil(3.0 * sigma)))
    x = np.arange(-radius, radius + 1, dtype=np.float64)
    kernel = np.exp(-(x * x) / (2.0 * sigma * sigma))
    return kernel / kernel.sum()


def gaussian_smooth(image: np.ndarray, sigma: float) -> np.ndarray:
    """Separable reflect-padded Gaussian smoothing for 2D arrays."""
    arr = np.asarray(image, dtype=np.float64)
    if sigma <= 0:
        return arr.copy()
    kernel = gaussian_kernel_1d(sigma)
    radius = len(kernel) // 2
    height, width = arr.shape

    padded = np.pad(arr, ((0, 0), (radius, radius)), mode="reflect")
    horizontal = np.zeros_like(arr)
    for offset, weight in enumerate(kernel):
        horizontal += weight * padded[:, offset : offset + width]

    padded_vertical = np.pad(horizontal, ((radius, radius), (0, 0)), mode="reflect")
    result = np.zeros_like(arr)
    for offset, weight in enumerate(kernel):
        result += weight * padded_vertical[offset : offset + height, :]
    return result


def mask_boundary(mask: np.ndarray, *, connectivity: int = 4) -> np.ndarray:
    binary = np.asarray(mask, dtype=bool)
    padded = np.pad(binary, 1, mode="constant", constant_values=False)
    center = padded[1:-1, 1:-1]
    neighbors = [
        padded[:-2, 1:-1],
        padded[2:, 1:-1],
        padded[1:-1, :-2],
        padded[1:-1, 2:],
    ]
    if connectivity == 8:
        neighbors.extend(
            [
                padded[:-2, :-2],
                padded[:-2, 2:],
                padded[2:, :-2],
                padded[2:, 2:],
            ]
        )
    eroded = center.copy()
    for neighbor in neighbors:
        eroded &= neighbor
    return center & ~eroded


def erode_mask(mask: np.ndarray, iterations: int = 1) -> np.ndarray:
    result = np.asarray(mask, dtype=bool)
    for _ in range(max(0, iterations)):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        result = (
            padded[1:-1, 1:-1]
            & padded[:-2, 1:-1]
            & padded[2:, 1:-1]
            & padded[1:-1, :-2]
            & padded[1:-1, 2:]
        )
    return result


def dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """Approximate square/disk dilation by repeated 8-neighborhood dilation."""
    result = np.asarray(mask, dtype=bool)
    for _ in range(max(0, int(radius))):
        padded = np.pad(result, 1, mode="constant", constant_values=False)
        result = (
            padded[1:-1, 1:-1]
            | padded[:-2, 1:-1]
            | padded[2:, 1:-1]
            | padded[1:-1, :-2]
            | padded[1:-1, 2:]
            | padded[:-2, :-2]
            | padded[:-2, 2:]
            | padded[2:, :-2]
            | padded[2:, 2:]
        )
    return result


def sample_bilinear(image: np.ndarray, x: np.ndarray | float, y: np.ndarray | float) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float64)
    height, width = arr.shape
    x_array = np.asarray(x, dtype=np.float64)
    y_array = np.asarray(y, dtype=np.float64)
    x_clipped = np.clip(x_array, 0.0, width - 1.001)
    y_clipped = np.clip(y_array, 0.0, height - 1.001)
    x0 = np.floor(x_clipped).astype(np.int64)
    y0 = np.floor(y_clipped).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    dx = x_clipped - x0
    dy = y_clipped - y0
    return (
        arr[y0, x0] * (1.0 - dx) * (1.0 - dy)
        + arr[y0, x1] * dx * (1.0 - dy)
        + arr[y1, x0] * (1.0 - dx) * dy
        + arr[y1, x1] * dx * dy
    )


def gradient_norm(image: np.ndarray) -> np.ndarray:
    gy, gx = np.gradient(np.asarray(image, dtype=np.float64))
    return np.sqrt(gx * gx + gy * gy), gx, gy


def parity_angle_deg(angle_rad: float) -> float:
    return float(np.rad2deg(np.mod(angle_rad, np.pi)))
