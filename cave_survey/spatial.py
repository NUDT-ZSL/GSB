"""Small NumPy spatial helpers (connected components, Euclidean distance)."""

from __future__ import annotations

from collections import deque

import numpy as np


def label_components_8(mask: np.ndarray) -> tuple[np.ndarray, list[list[tuple[int, int]]]]:
    """Label 8-connected True pixels.

    Returns ``(labels, components)`` where labels is int32 HxW with 0 for
    background and component ids starting at 1, and components is a list of
    ``[(y, x), ...]`` in label order.
    """
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    components: list[list[tuple[int, int]]] = []
    visited = np.zeros((h, w), dtype=bool)
    ys, xs = np.nonzero(mask)
    for start_y, start_x in zip(ys.tolist(), xs.tolist()):
        if visited[start_y, start_x]:
            continue
        cid = len(components) + 1
        queue: deque[tuple[int, int]] = deque([(start_y, start_x)])
        visited[start_y, start_x] = True
        pixels: list[tuple[int, int]] = []
        while queue:
            y, x = queue.popleft()
            labels[y, x] = cid
            pixels.append((y, x))
            for dy in (-1, 0, 1):
                for dx in (-1, 0, 1):
                    if dy == 0 and dx == 0:
                        continue
                    ny, nx = y + dy, x + dx
                    if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and not visited[ny, nx]:
                        visited[ny, nx] = True
                        queue.append((ny, nx))
        components.append(pixels)
    return labels, components


def distance_to_mask(source_mask: np.ndarray) -> np.ndarray:
    """Exact-ish squared-Euclidean distance (pixels) to the nearest True pixel.

    Uses the two-stage 1D parabolic envelope distance transform on squared
    distances, then takes the square root.  Pure NumPy.
    """
    h, w = source_mask.shape
    inf = 1e18
    f = np.where(source_mask, 0.0, inf).astype(np.float64)

    def dt1d(line: np.ndarray) -> np.ndarray:
        n = len(line)
        v = np.zeros(n, dtype=np.int64)
        z = np.zeros(n + 1, dtype=np.float64)
        z[0] = -np.inf
        z[1] = np.inf
        k = 0
        for q in range(1, n):
            s = ((line[q] + q * q) - (line[v[k]] + v[k] ** 2)) / (2.0 * q - 2.0 * v[k])
            while s <= z[k]:
                k -= 1
                s = ((line[q] + q * q) - (line[v[k]] + v[k] ** 2)) / (2.0 * q - 2.0 * v[k])
            k += 1
            v[k] = q
            z[k] = s
            z[k + 1] = np.inf
        out = np.zeros(n, dtype=np.float64)
        k = 0
        for q in range(n):
            while z[k + 1] < q:
                k += 1
            dq = q - v[k]
            out[q] = dq * dq + line[v[k]]
        return out

    # Transform along rows (x axis).
    for y in range(h):
        f[y, :] = dt1d(f[y, :])
    # Transform along columns (y axis).
    for x in range(w):
        f[:, x] = dt1d(f[:, x])
    return np.sqrt(np.maximum(f, 0.0))


def dilate_mask(mask: np.ndarray, radius: int) -> np.ndarray:
    """Dilate a boolean mask by a square/Chebyshev radius via shifted ORs."""
    if radius <= 0:
        return mask.copy()
    out = mask.copy()
    h, w = mask.shape
    for _ in range(radius):
        grown = out.copy()
        grown[1:, :] |= out[:-1, :]
        grown[:-1, :] |= out[1:, :]
        grown[:, 1:] |= out[:, :-1]
        grown[:, :-1] |= out[:, 1:]
        grown[1:, 1:] |= out[:-1, :-1]
        grown[1:, :-1] |= out[:-1, 1:]
        grown[:-1, 1:] |= out[1:, :-1]
        grown[:-1, :-1] |= out[1:, 1:]
        out = grown
    return out


def bbox_of_pixels(pixels: list[tuple[int, int]]) -> list[int]:
    ys = [p[0] for p in pixels]
    xs = [p[1] for p in pixels]
    return [min(xs), min(ys), max(xs), max(ys)]  # x0,y0,x1,y1


def polyline_length_px(pixels: list[tuple[int, int]]) -> float:
    """Sum of 8-neighbour step lengths for an ordered-ish pixel set via its
    sorted scan order is not a true polyline; instead use component pixel count
    as span and PCA major-axis extent as geometric span."""
    if len(pixels) < 2:
        return 0.0
    arr = np.asarray(pixels, dtype=np.float64)  # (y,x)
    centered = arr - arr.mean(axis=0)
    cov = np.cov(centered.T)
    eig = np.linalg.eigvalsh(cov)
    major = float(np.sqrt(max(eig[-1], 0.0)) * 4.0)  # ~2 sigma each side
    return major
