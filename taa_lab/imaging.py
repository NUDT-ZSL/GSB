"""Numerically explicit image operations used by the pipeline and verifier."""

from __future__ import annotations

from collections import deque
from pathlib import Path
from typing import Any

import numpy as np


def luma(image: np.ndarray) -> np.ndarray:
    arr = np.asarray(image, dtype=np.float64)
    return 0.2126 * arr[..., 0] + 0.7152 * arr[..., 1] + 0.0722 * arr[..., 2]


def _reflect_pad(image: np.ndarray, pad: int) -> np.ndarray:
    mode = "reflect" if min(image.shape[:2]) > pad else "edge"
    widths = [(pad, pad), (pad, pad)] + [(0, 0)] * (image.ndim - 2)
    return np.pad(image, widths, mode=mode)


def sobel_gradients(image: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    values = luma(image)
    pad = _reflect_pad(values, 1)
    top_left = pad[:-2, :-2]
    top_center = pad[:-2, 1:-1]
    top_right = pad[:-2, 2:]
    middle_left = pad[1:-1, :-2]
    middle_right = pad[1:-1, 2:]
    bottom_left = pad[2:, :-2]
    bottom_center = pad[2:, 1:-1]
    bottom_right = pad[2:, 2:]
    gx = (
        top_right
        + 2.0 * middle_right
        + bottom_right
        - top_left
        - 2.0 * middle_left
        - bottom_left
    ) / 8.0
    gy = (
        bottom_left
        + 2.0 * bottom_center
        + bottom_right
        - top_left
        - 2.0 * top_center
        - top_right
    ) / 8.0
    return gx, gy


def gradient_energy(image: np.ndarray) -> float:
    """Mean squared Sobel gradient of luminance (sharpness reference metric)."""

    gx, gy = sobel_gradients(image)
    return float(np.mean(gx * gx + gy * gy))


def window_reduce(image: np.ndarray, reducer: str) -> np.ndarray:
    """3x3 neighborhood reduction with reflect padding at image borders."""

    pad = _reflect_pad(image, 1)
    h, w = image.shape[:2]
    windows: list[np.ndarray] = []
    for dy in range(3):
        for dx in range(3):
            windows.append(pad[dy : dy + h, dx : dx + w])
    stacked = np.stack(windows, axis=0)
    if reducer == "mean":
        return np.mean(stacked, axis=0)
    if reducer == "min":
        return np.min(stacked, axis=0)
    if reducer == "max":
        return np.max(stacked, axis=0)
    raise ValueError(f"unsupported reducer: {reducer}")


def bilinear_sample(
    image: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    """Bilinearly sample ``image`` at pixel coordinates using edge clamping.

    The second return value is strict inside-image validity. Samples outside
    the image are still returned using clamped coordinates for diagnostics,
    but callers must not treat them as valid history.
    """

    arr = np.asarray(image)
    height, width = arr.shape[:2]
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    inside = (
        np.isfinite(x)
        & np.isfinite(y)
        & (x >= 0.0)
        & (x <= width - 1)
        & (y >= 0.0)
        & (y <= height - 1)
    )
    x_safe = np.clip(np.where(np.isfinite(x), x, 0.0), 0.0, width - 1)
    y_safe = np.clip(np.where(np.isfinite(y), y, 0.0), 0.0, height - 1)
    x0 = np.floor(x_safe).astype(np.int64)
    y0 = np.floor(y_safe).astype(np.int64)
    x1 = np.minimum(x0 + 1, width - 1)
    y1 = np.minimum(y0 + 1, height - 1)
    fx = (x_safe - x0)[..., None]
    fy = (y_safe - y0)[..., None]
    if arr.ndim == 2:
        fx = fx[..., 0]
        fy = fy[..., 0]
    top = arr[y0, x0] * (1.0 - fx) + arr[y0, x1] * fx
    bottom = arr[y1, x0] * (1.0 - fx) + arr[y1, x1] * fx
    result = top * (1.0 - fy) + bottom * fy
    return result, inside


def nearest_sample(
    image: np.ndarray,
    x: np.ndarray,
    y: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    arr = np.asarray(image)
    height, width = arr.shape[:2]
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    inside = (
        np.isfinite(x)
        & np.isfinite(y)
        & (x >= 0.0)
        & (x <= width - 1)
        & (y >= 0.0)
        & (y <= height - 1)
    )
    xi = np.clip(np.rint(np.where(np.isfinite(x), x, 0.0)), 0, width - 1).astype(np.int64)
    yi = np.clip(np.rint(np.where(np.isfinite(y), y, 0.0)), 0, height - 1).astype(np.int64)
    return arr[yi, xi], inside


def previous_window_mean(history: np.ndarray, x: np.ndarray, y: np.ndarray) -> np.ndarray:
    """Mean of the 3x3 history window centered at rounded previous coordinates."""

    center_x = np.rint(np.asarray(x, dtype=np.float64))
    center_y = np.rint(np.asarray(y, dtype=np.float64))
    total = np.zeros(center_x.shape + np.asarray(history).shape[2:], dtype=np.float64)
    for dy in (-1, 0, 1):
        for dx in (-1, 0, 1):
            sample, _ = bilinear_sample(history, center_x + dx, center_y + dy)
            total += sample
    return total / 9.0


def _shift_reflect(image: np.ndarray, dy: int, dx: int) -> np.ndarray:
    pad = max(abs(dy), abs(dx))
    padded = _reflect_pad(image, pad)
    h, w = image.shape[:2]
    return padded[pad + dy : pad + dy + h, pad + dx : pad + dx + w]


def morphological_spatial_aa(
    color: np.ndarray,
    edge_threshold: float,
    strength: float,
) -> tuple[np.ndarray, dict[str, np.ndarray]]:
    """Directional morphological single-frame anti-aliasing.

    Sobel gradients select the edge tangent. Two samples are taken two pixels
    away in opposite tangent directions. Their luma interpolation supplies a
    candidate color, which is blended toward the center only on detected edges.
    All border accesses use reflected padding.
    """

    arr = np.asarray(color, dtype=np.float32)
    gx, gy = sobel_gradients(arr)
    magnitude = np.sqrt(gx * gx + gy * gy)
    tangent_x = -gy / np.maximum(magnitude, 1e-12)
    tangent_y = gx / np.maximum(magnitude, 1e-12)
    offset_x = np.rint(tangent_x * 2.0).astype(np.int64)
    offset_y = np.rint(tangent_y * 2.0).astype(np.int64)
    zero = (offset_x == 0) & (offset_y == 0)
    offset_x[zero] = np.where(np.abs(gx[zero]) >= np.abs(gy[zero]), 0, 1)
    offset_y[zero] = np.where(np.abs(gx[zero]) >= np.abs(gy[zero]), 1, 0)

    plus = np.empty_like(arr)
    minus = np.empty_like(arr)
    for oy in range(-2, 3):
        for ox in range(-2, 3):
            mask = (offset_y == oy) & (offset_x == ox)
            if np.any(mask):
                plus[mask] = _shift_reflect(arr, oy, ox)[mask]
                minus[mask] = _shift_reflect(arr, -oy, -ox)[mask]

    luma_center = luma(arr)
    luma_plus = luma(plus)
    luma_minus = luma(minus)
    denominator = luma_plus - luma_minus
    coverage = np.clip(
        (luma_center - luma_minus) / np.where(np.abs(denominator) > 1e-8, denominator, 1.0),
        0.0,
        1.0,
    )
    candidate = coverage[..., None] * plus + (1.0 - coverage[..., None]) * minus
    edge_weight = np.clip(
        (magnitude - edge_threshold) / max(edge_threshold * 2.0, 1e-8),
        0.0,
        1.0,
    )
    amount = (float(strength) * edge_weight)[..., None]
    result = arr * (1.0 - amount) + candidate.astype(np.float32) * amount
    result = np.clip(result, 0.0, 1.0).astype(np.float32)
    return result, {
        "edge_magnitude": magnitude.astype(np.float32),
        "candidate_plus": plus.astype(np.float32),
        "candidate_minus": minus.astype(np.float32),
        "edge_weight": edge_weight.astype(np.float32),
    }


def connected_components(mask: np.ndarray) -> list[dict[str, Any]]:
    """Return 4-connected components sorted by descending pixel count."""

    binary = np.asarray(mask, dtype=bool)
    height, width = binary.shape
    visited = np.zeros_like(binary)
    components: list[dict[str, Any]] = []
    for row in range(height):
        for col in range(width):
            if not binary[row, col] or visited[row, col]:
                continue
            queue: deque[tuple[int, int]] = deque([(row, col)])
            visited[row, col] = True
            pixels: list[tuple[int, int]] = []
            while queue:
                r, c = queue.popleft()
                pixels.append((r, c))
                for nr, nc in ((r - 1, c), (r + 1, c), (r, c - 1), (r, c + 1)):
                    if 0 <= nr < height and 0 <= nc < width and binary[nr, nc] and not visited[nr, nc]:
                        visited[nr, nc] = True
                        queue.append((nr, nc))
            rows = [p[0] for p in pixels]
            cols = [p[1] for p in pixels]
            components.append(
                {
                    "pixel_count": len(pixels),
                    "bbox": [min(rows), min(cols), max(rows), max(cols)],
                    "centroid": [float(np.mean(rows)), float(np.mean(cols))],
                }
            )
    components.sort(key=lambda item: item["pixel_count"], reverse=True)
    return components


def write_ppm(path: str | Path, image: np.ndarray) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rgb = np.clip(np.asarray(image, dtype=np.float64), 0.0, 1.0)
    rgb8 = np.rint(rgb * 255.0).astype(np.uint8)
    height, width = rgb8.shape[:2]
    with target.open("wb") as handle:
        handle.write(f"P6\n{width} {height}\n255\n".encode("ascii"))
        handle.write(rgb8.tobytes())
