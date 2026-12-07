"""Boolean mask geometry helpers shared by compositing and drift checks."""

from __future__ import annotations

import numpy as np


def _pad_false(mask: np.ndarray, pad: int = 1) -> np.ndarray:
    return np.pad(mask.astype(bool), pad, mode="constant", constant_values=False)


def erode1(mask: np.ndarray) -> np.ndarray:
    """4-connected one-pixel erosion with an implicit false border."""

    m = mask.astype(bool)
    p = _pad_false(m, 1)
    h, w = m.shape
    return (
        m
        & p[0:h, 1 : w + 1]
        & p[2 : h + 2, 1 : w + 1]
        & p[1 : h + 1, 0:w]
        & p[1 : h + 1, 2 : w + 2]
    )


def dilate1(mask: np.ndarray) -> np.ndarray:
    """4-connected one-pixel dilation."""

    m = mask.astype(bool)
    p = _pad_false(m, 1)
    h, w = m.shape
    return (
        m
        | p[0:h, 1 : w + 1]
        | p[2 : h + 2, 1 : w + 1]
        | p[1 : h + 1, 0:w]
        | p[1 : h + 1, 2 : w + 2]
    )


def erode(mask: np.ndarray, iterations: int) -> np.ndarray:
    out = mask.astype(bool)
    for _ in range(int(iterations)):
        out = erode1(out)
    return out


def dilate(mask: np.ndarray, iterations: int) -> np.ndarray:
    out = mask.astype(bool)
    for _ in range(int(iterations)):
        out = dilate1(out)
    return out


def boundary_mask(mask: np.ndarray) -> np.ndarray:
    """Pixels inside the mask with at least one 4-connected outside neighbor."""

    m = mask.astype(bool)
    return m & ~erode1(m)


def boundary_coords(mask: np.ndarray) -> list[list[int]]:
    """Boundary coordinates as ``[x, y]`` in deterministic row-major order."""

    ys, xs = np.nonzero(boundary_mask(mask))
    return [[int(x), int(y)] for y, x in zip(ys, xs)]


def inside_band_distance(mask: np.ndarray, width: int) -> np.ndarray:
    """Distance (1..width) from the mask edge for inside pixels; 0 elsewhere."""

    m = mask.astype(bool)
    dist = np.zeros(m.shape, dtype=np.int16)
    current = m.copy()
    for d in range(1, int(width) + 1):
        edge = current & ~erode1(current)
        if not edge.any():
            break
        dist[edge] = d
        current = erode1(current)
    interior = m & (dist == 0)
    dist[interior] = int(width)
    return dist


def bbox(mask: np.ndarray) -> tuple[int, int, int, int] | None:
    ys, xs = np.nonzero(mask.astype(bool))
    if ys.size == 0:
        return None
    return int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1


def centroid(mask: np.ndarray) -> tuple[float, float] | None:
    ys, xs = np.nonzero(mask.astype(bool))
    if ys.size == 0:
        return None
    return float(xs.mean()), float(ys.mean())


def nearest_distances(
    points: np.ndarray, references: np.ndarray
) -> tuple[np.ndarray, float, float]:
    """Return nearest reference distance for each point plus mean/max."""

    if len(points) == 0 or len(references) == 0:
        return np.zeros((0,), dtype=np.float64), 0.0, 0.0
    p = np.asarray(points, dtype=np.float64).reshape(-1, 2)
    r = np.asarray(references, dtype=np.float64).reshape(-1, 2)
    d2 = ((p[:, None, :] - r[None, :, :]) ** 2).sum(axis=2)
    d = np.sqrt(d2.min(axis=1))
    return d, float(d.mean()), float(d.max())


def boundary_points_array(mask: np.ndarray) -> np.ndarray:
    ys, xs = np.nonzero(boundary_mask(mask))
    return np.stack([xs, ys], axis=1).astype(np.float64)
