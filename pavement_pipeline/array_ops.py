from __future__ import annotations

from collections import deque
from typing import Any

import numpy as np


def box_filter(image: np.ndarray, window: int) -> np.ndarray:
    if window <= 1:
        return np.asarray(image, dtype=np.float64)
    radius = window // 2
    padded = np.pad(np.asarray(image, dtype=np.float64), radius, mode="edge")
    windows = np.lib.stride_tricks.sliding_window_view(padded, (window, window))
    return windows.mean(axis=(-2, -1))


def local_variance(image: np.ndarray, window: int = 5) -> np.ndarray:
    values = np.asarray(image, dtype=np.float64)
    mean = box_filter(values, window)
    mean_square = box_filter(values * values, window)
    return np.maximum(mean_square - mean * mean, 0.0)


def binary_dilate(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return np.asarray(mask, dtype=bool).copy()
    size = 2 * radius + 1
    padded = np.pad(np.asarray(mask, dtype=bool), radius, mode="constant", constant_values=False)
    windows = np.lib.stride_tricks.sliding_window_view(padded, (size, size))
    return windows.any(axis=(-2, -1))


def binary_erode(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    if radius <= 0:
        return np.asarray(mask, dtype=bool).copy()
    size = 2 * radius + 1
    padded = np.pad(np.asarray(mask, dtype=bool), radius, mode="constant", constant_values=False)
    windows = np.lib.stride_tricks.sliding_window_view(padded, (size, size))
    return windows.all(axis=(-2, -1))


def label_components(
    mask: np.ndarray,
    *,
    connectivity: int = 8,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    values = np.asarray(mask, dtype=bool)
    height, width = values.shape
    labels = np.zeros((height, width), dtype=np.int32)
    if connectivity == 8:
        neighbors = (
            (-1, -1), (-1, 0), (-1, 1),
            (0, -1), (0, 1),
            (1, -1), (1, 0), (1, 1),
        )
    else:
        neighbors = ((-1, 0), (0, -1), (0, 1), (1, 0))

    stats: list[dict[str, Any]] = []
    component_id = 0
    for y in range(height):
        for x in range(width):
            if not values[y, x] or labels[y, x] != 0:
                continue
            component_id += 1
            labels[y, x] = component_id
            queue: deque[tuple[int, int]] = deque([(y, x)])
            pixels: list[tuple[int, int]] = []
            while queue:
                cy, cx = queue.popleft()
                pixels.append((cy, cx))
                for dy, dx in neighbors:
                    ny = cy + dy
                    nx = cx + dx
                    if 0 <= ny < height and 0 <= nx < width:
                        if values[ny, nx] and labels[ny, nx] == 0:
                            labels[ny, nx] = component_id
                            queue.append((ny, nx))
            ys = np.asarray([point[0] for point in pixels])
            xs = np.asarray([point[1] for point in pixels])
            stats.append(
                {
                    "component_id": component_id,
                    "area": int(len(pixels)),
                    "x0": int(xs.min()),
                    "y0": int(ys.min()),
                    "x1": int(xs.max()) + 1,
                    "y1": int(ys.max()) + 1,
                    "width": int(xs.max() - xs.min() + 1),
                    "height": int(ys.max() - ys.min() + 1),
                    "centroid_x": float(xs.mean()),
                    "centroid_y": float(ys.mean()),
                }
            )
    return labels, stats


def filter_components(
    mask: np.ndarray,
    min_area: int,
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    labels, stats = label_components(mask)
    keep = np.zeros_like(mask, dtype=bool)
    kept_stats = []
    for component in stats:
        if component["area"] < min_area:
            continue
        keep |= labels == component["component_id"]
        kept_stats.append(component)
    return keep, kept_stats


def boundary_mask(mask: np.ndarray) -> np.ndarray:
    values = np.asarray(mask, dtype=bool)
    eroded = binary_erode(values, radius=1)
    return values & ~eroded


def bilinear_sample(image: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    values = np.asarray(image, dtype=np.float64)
    height, width = values.shape
    x = np.clip(np.asarray(x, dtype=np.float64), 0.0, width - 1.000001)
    y = np.clip(np.asarray(y, dtype=np.float64), 0.0, height - 1.000001)
    x0 = np.floor(x).astype(int)
    y0 = np.floor(y).astype(int)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    wx = x - x0
    wy = y - y0
    top = values[y0, x0] * (1.0 - wx) + values[y0, x1] * wx
    bottom = values[y1, x0] * (1.0 - wx) + values[y1, x1] * wx
    return top * (1.0 - wy) + bottom * wy


def normalized_cross_correlation(a: np.ndarray, b: np.ndarray) -> float:
    left = np.asarray(a, dtype=np.float64).ravel()
    right = np.asarray(b, dtype=np.float64).ravel()
    if left.size < 4:
        return -1.0
    left = left - left.mean()
    right = right - right.mean()
    denominator = float(np.sqrt(np.dot(left, left) * np.dot(right, right)))
    if denominator <= 1.0e-12:
        return -1.0
    return float(np.dot(left, right) / denominator)
