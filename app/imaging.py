"""Deterministic image statistics and lightweight computer-vision helpers.

Everything here is implemented with NumPy only so the workbench has no
OpenCV / network dependency.
"""

from __future__ import annotations

from collections import deque

import numpy as np


def to_gray(frame: np.ndarray) -> np.ndarray:
    """Convert an RGB uint8/float frame to float64 luminance in [0, 255]."""
    arr = np.asarray(frame)
    if arr.ndim == 2:
        return arr.astype(np.float64)
    if arr.shape[2] == 4:
        arr = arr[..., :3]
    weights = np.array([0.299, 0.587, 0.114], dtype=np.float64)
    return arr.astype(np.float64) @ weights


def laplacian_response(gray: np.ndarray) -> np.ndarray:
    """3x3 Laplacian response with reflect padding."""
    g = np.asarray(gray, dtype=np.float64)
    padded = np.pad(g, 1, mode="reflect")
    center = padded[1:-1, 1:-1]
    response = (
        padded[1:-1, 2:]
        + padded[1:-1, :-2]
        + padded[2:, 1:-1]
        + padded[:-2, 1:-1]
        - 4.0 * center
    )
    return response


def laplacian_variance(frame: np.ndarray) -> float:
    """Laplacian variance sharpness score (higher = sharper)."""
    gray = to_gray(frame) if frame.ndim == 3 else frame.astype(np.float64)
    return float(np.var(laplacian_response(gray)))


def mean_abs_frame_diff(frame_a: np.ndarray, frame_b: np.ndarray) -> float:
    """Mean absolute difference over RGB pixels (frame-difference score)."""
    a = np.asarray(frame_a, dtype=np.float64)
    b = np.asarray(frame_b, dtype=np.float64)
    return float(np.mean(np.abs(a - b)))


def sobel_gradients(gray: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Return Sobel gradient components (gx horizontal, gy vertical)."""
    g = np.asarray(gray, dtype=np.float64)
    padded = np.pad(g, 1, mode="reflect")
    gx = (
        -padded[:-2, :-2]
        + padded[:-2, 2:]
        - 2.0 * padded[1:-1, :-2]
        + 2.0 * padded[1:-1, 2:]
        - padded[2:, :-2]
        + padded[2:, 2:]
    )
    gy = (
        -padded[:-2, :-2]
        - 2.0 * padded[:-2, 1:-1]
        - padded[:-2, 2:]
        + padded[2:, :-2]
        + 2.0 * padded[2:, 1:-1]
        + padded[2:, 2:]
    )
    return gx / 4.0, gy / 4.0


def block_color_histogram(
    frame: np.ndarray, blocks: int = 4, bins: int = 8
) -> np.ndarray:
    """Block-wise per-channel color histogram, L1 normalized per block.

    Returns a float vector of length ``blocks * blocks * 3 * bins``.
    """
    img = np.asarray(frame, dtype=np.float64)
    height, width = img.shape[:2]
    edges = np.linspace(0.0, 256.0, bins + 1)
    hist_parts: list[np.ndarray] = []
    for by in range(blocks):
        y0 = int(by * height / blocks)
        y1 = int((by + 1) * height / blocks)
        for bx in range(blocks):
            x0 = int(bx * width / blocks)
            x1 = int((bx + 1) * width / blocks)
            block = img[y0:y1, x0:x1, :]
            for channel in range(3):
                counts, _ = np.histogram(block[..., channel], bins=edges)
                total = counts.sum()
                if total > 0:
                    counts = counts.astype(np.float64) / total
                hist_parts.append(counts.astype(np.float64))
    return np.concatenate(hist_parts)


def gradient_orientation_histogram(
    frame: np.ndarray, blocks: int = 4, bins: int = 8
) -> np.ndarray:
    """Block-wise magnitude-weighted gradient orientation histogram (HOG-like).

    Returns a float vector of length ``blocks * blocks * bins``, L1 normalized
    per spatial block.
    """
    gray = to_gray(frame) if np.asarray(frame).ndim == 3 else np.asarray(frame, dtype=np.float64)
    gx, gy = sobel_gradients(gray)
    magnitude = np.hypot(gx, gy)
    orientation = np.arctan2(gy, gx)  # [-pi, pi]
    orientation = np.mod(orientation, 2.0 * np.pi)
    bin_index = np.floor(orientation / (2.0 * np.pi) * bins).astype(np.int64)
    bin_index = np.clip(bin_index, 0, bins - 1)

    height, width = gray.shape
    parts: list[np.ndarray] = []
    for by in range(blocks):
        y0 = int(by * height / blocks)
        y1 = int((by + 1) * height / blocks)
        for bx in range(blocks):
            x0 = int(bx * width / blocks)
            x1 = int((bx + 1) * width / blocks)
            idx = bin_index[y0:y1, x0:x1]
            mag = magnitude[y0:y1, x0:x1]
            hist = np.bincount(idx.ravel(), weights=mag.ravel(), minlength=bins).astype(
                np.float64
            )
            total = hist.sum()
            if total > 0:
                hist /= total
            parts.append(hist)
    return np.concatenate(parts)


def appearance_descriptor(frame: np.ndarray) -> np.ndarray:
    """Concatenated appearance descriptor: block color hist + gradient orientation."""
    color = block_color_histogram(frame, blocks=4, bins=8)
    orientation = gradient_orientation_histogram(frame, blocks=4, bins=8)
    return np.concatenate([color, orientation])


def texture_signature(frame: np.ndarray) -> np.ndarray:
    """Compact texture signature used by the continuity scorer."""
    gray = to_gray(frame) if np.asarray(frame).ndim == 3 else np.asarray(frame, dtype=np.float64)
    gx, gy = sobel_gradients(gray)
    magnitude = np.hypot(gx, gy)
    response = laplacian_response(gray)
    orientation = np.mod(np.arctan2(gy, gx), 2.0 * np.pi)
    bins = 8
    idx = np.clip(
        np.floor(orientation / (2.0 * np.pi) * bins).astype(np.int64), 0, bins - 1
    )
    ori_hist = np.bincount(idx.ravel(), weights=magnitude.ravel(), minlength=bins)
    ori_hist = ori_hist / max(ori_hist.sum(), 1e-12)
    stats = np.array(
        [
            np.log1p(float(np.var(response))),
            float(np.mean(np.abs(response))) / 64.0,
            float(np.mean(magnitude)) / 64.0,
            float(np.std(magnitude)) / 64.0,
        ],
        dtype=np.float64,
    )
    return np.concatenate([ori_hist, stats])


def texture_distance(frame_a: np.ndarray, frame_b: np.ndarray) -> float:
    """Normalized texture discontinuity distance in roughly [0, 1]."""
    sig_a = texture_signature(frame_a)
    sig_b = texture_signature(frame_b)
    ori_a, stat_a = sig_a[:8], sig_a[8:]
    ori_b, stat_b = sig_b[:8], sig_b[8:]
    d_ori = float(np.sum(np.abs(ori_a - ori_b)) / 2.0)
    log_lap_a, abs_lap_a, grad_mean_a, grad_std_a = stat_a
    log_lap_b, abs_lap_b, grad_mean_b, grad_std_b = stat_b
    d_lap = abs(log_lap_a - log_lap_b) / (abs(log_lap_a) + abs(log_lap_b) + 1e-6)
    d_abs_lap = abs(abs_lap_a - abs_lap_b) / (abs(abs_lap_a) + abs(abs_lap_b) + 1e-6)
    d_grad = abs(grad_mean_a - grad_mean_b) / (grad_mean_a + grad_mean_b + 1e-6)
    d_grad_std = abs(grad_std_a - grad_std_b) / (grad_std_a + grad_std_b + 1e-6)
    distance = (
        0.45 * d_ori
        + 0.20 * d_lap
        + 0.10 * d_abs_lap
        + 0.15 * d_grad
        + 0.10 * d_grad_std
    )
    return float(np.clip(distance, 0.0, 1.0))


def temporal_median_background(frames: np.ndarray) -> np.ndarray:
    """Robust static background estimate from intact frames (N,H,W,3)."""
    return np.median(np.asarray(frames), axis=0).astype(np.float64)


def foreground_mask(
    frame: np.ndarray, background: np.ndarray, color_dist: float = 38.0
) -> np.ndarray:
    """Per-pixel foreground mask via max-channel color distance to background."""
    diff = np.max(np.abs(frame.astype(np.float64) - background), axis=2)
    return diff > color_dist


def connected_components(mask: np.ndarray, min_area: int = 24) -> list[dict]:
    """Label 4-connected components with iterative flood fill.

    Returns a list of dicts with ``area``, ``bbox`` (y0,x0,y1,x1 exclusive),
    ``center`` (cy, cx) and ``pixels`` (list of (y, x)).
    """
    binary = np.asarray(mask, dtype=bool)
    height, width = binary.shape
    visited = np.zeros_like(binary, dtype=bool)
    components: list[dict] = []
    neighbors = ((1, 0), (-1, 0), (0, 1), (0, -1))
    for start_y in range(height):
        for start_x in range(width):
            if not binary[start_y, start_x] or visited[start_y, start_x]:
                continue
            queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
            visited[start_y, start_x] = True
            pixels: list[tuple[int, int]] = []
            while queue:
                y, x = queue.popleft()
                pixels.append((y, x))
                for dy, dx in neighbors:
                    ny, nx = y + dy, x + dx
                    if (
                        0 <= ny < height
                        and 0 <= nx < width
                        and binary[ny, nx]
                        and not visited[ny, nx]
                    ):
                        visited[ny, nx] = True
                        queue.append((ny, nx))
            area = len(pixels)
            if area < min_area:
                continue
            ys = [p[0] for p in pixels]
            xs = [p[1] for p in pixels]
            y0, y1 = min(ys), max(ys) + 1
            x0, x1 = min(xs), max(xs) + 1
            components.append(
                {
                    "area": area,
                    "bbox": (y0, x0, y1, x1),
                    "center": (float(np.mean(ys)), float(np.mean(xs))),
                    "pixels": pixels,
                }
            )
    components.sort(key=lambda comp: comp["area"], reverse=True)
    return components


def angle_between_vectors(vec_a: np.ndarray | tuple[float, float], vec_b: np.ndarray | tuple[float, float]) -> float:
    """Unsigned angle between two 2D vectors in degrees, in [0, 180]."""
    a = np.asarray(vec_a, dtype=np.float64).reshape(-1)[:2]
    b = np.asarray(vec_b, dtype=np.float64).reshape(-1)[:2]
    norm_a = float(np.hypot(a[0], a[1]))
    norm_b = float(np.hypot(b[0], b[1]))
    if norm_a < 1e-9 or norm_b < 1e-9:
        return 180.0 if (norm_a < 1e-9) != (norm_b < 1e-9) else 0.0
    cosine = float(np.dot(a, b) / (norm_a * norm_b))
    cosine = float(np.clip(cosine, -1.0, 1.0))
    return float(np.degrees(np.arccos(cosine)))
