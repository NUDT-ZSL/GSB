"""NumPy raster primitives used by the generator and the analysis stages.

Everything here is deterministic and dependency-free (NumPy only):
anti-aliased discs / tapered capsules with coverage, connected components,
small morphological helpers, hole filling and an exact squared Euclidean
distance transform (Felzenszwalb-style 1-D envelope).
"""

from __future__ import annotations

import numpy as np


def coordinate_grid(height: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    ys, xs = np.mgrid[0:height, 0:width].astype(np.float64)
    return ys, xs


def disc_coverage(ys: np.ndarray, xs: np.ndarray, cx: float, cy: float,
                  radius: float, soft: bool = False,
                  sigma: float | None = None) -> np.ndarray:
    """Coverage in [0,1] of a disc centered at (cx, cy) (x=column, y=row)."""
    dist = np.hypot(xs - cx, ys - cy)
    if soft:
        sig = radius if sigma is None else sigma
        return np.exp(-(dist * dist) / (2.0 * sig * sig))
    return np.clip(radius + 0.5 - dist, 0.0, 1.0)


def capsule_geometry(ys: np.ndarray, xs: np.ndarray,
                     p: tuple[float, float], q: tuple[float, float],
                     r0: float, r1: float | None = None
                     ) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """Tapered capsule coverage plus material coordinates.

    Returns ``(coverage, along, perp_signed)`` where ``along`` is the clamped
    projection parameter in [0,1] (0 at p, 1 at q) and ``perp_signed`` is the
    signed perpendicular distance in pixels.
    """
    if r1 is None:
        r1 = r0
    px, py = p
    qx, qy = q
    vx, vy = qx - px, qy - py
    length2 = vx * vx + vy * vy
    if length2 < 1e-12:
        dist = np.hypot(xs - px, ys - py)
        cov = np.clip(r0 + 0.5 - dist, 0.0, 1.0)
        return cov, np.zeros_like(dist), np.zeros_like(dist)
    raw_t = ((xs - px) * vx + (ys - py) * vy) / length2
    along = np.clip(raw_t, 0.0, 1.0)
    proj_x = px + along * vx
    proj_y = py + along * vy
    dist = np.hypot(xs - proj_x, ys - proj_y)
    radius = r0 + (r1 - r0) * along
    coverage = np.clip(radius + 0.5 - dist, 0.0, 1.0)
    perp_signed = ((xs - px) * (-vy) + (ys - py) * vx) / np.sqrt(length2)
    return coverage, along, perp_signed


def paint_color(image: np.ndarray, color: np.ndarray | tuple[float, ...],
                coverage: np.ndarray, alpha: float = 1.0) -> None:
    """Alpha-composite ``color`` over float ``image`` in place."""
    amount = np.clip(coverage * alpha, 0.0, 1.0)[..., None]
    col = np.asarray(color, dtype=np.float64).reshape(1, 1, 3)
    image[:] = image * (1.0 - amount) + col * amount


def own_label(labels: np.ndarray, coverage: np.ndarray, layer_id: int,
              threshold: float = 0.5) -> None:
    """Assign ``layer_id`` where the primitive covers at least ``threshold``."""
    labels[coverage >= threshold] = layer_id


def label_components(mask: np.ndarray, connectivity: int = 8
                    ) -> tuple[np.ndarray, int]:
    """Label connected components of a boolean mask (iterative flood fill)."""
    h, w = mask.shape
    lab = np.zeros((h, w), dtype=np.int32)
    if not mask.any():
        return lab, 0
    if connectivity == 8:
        neighbors = ((-1, -1), (-1, 0), (-1, 1), (0, -1),
                     (0, 1), (1, -1), (1, 0), (1, 1))
    else:
        neighbors = ((-1, 0), (0, -1), (0, 1), (1, 0))
    foreground = np.argwhere(mask)
    next_id = 0
    for start in foreground:
        sy, sx = int(start[0]), int(start[1])
        if lab[sy, sx] != 0:
            continue
        next_id += 1
        lab[sy, sx] = next_id
        stack = [(sy, sx)]
        while stack:
            y, x = stack.pop()
            for dy, dx in neighbors:
                ny, nx = y + dy, x + dx
                if 0 <= ny < h and 0 <= nx < w and mask[ny, nx] and lab[ny, nx] == 0:
                    lab[ny, nx] = next_id
                    stack.append((ny, nx))
    return lab, next_id


def component_sizes(lab: np.ndarray, num: int) -> np.ndarray:
    if num == 0:
        return np.zeros(1, dtype=np.int64)
    return np.bincount(lab.ravel(), minlength=num + 1)


def dilate_square(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    """Dilation with a square structuring element of given radius."""
    out = mask.astype(bool).copy()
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


def erode_square(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    return ~dilate_square(~mask, radius)


def fill_holes(mask: np.ndarray) -> np.ndarray:
    """Fill background regions not connected to the image border."""
    h, w = mask.shape
    background = ~mask
    reached = np.zeros_like(background)
    stack: list[tuple[int, int]] = []
    for x in range(w):
        for y in (0, h - 1):
            if background[y, x] and not reached[y, x]:
                reached[y, x] = True
                stack.append((y, x))
    for y in range(h):
        for x in (0, w - 1):
            if background[y, x] and not reached[y, x]:
                reached[y, x] = True
                stack.append((y, x))
    while stack:
        y, x = stack.pop()
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            ny, nx = y + dy, x + dx
            if 0 <= ny < h and 0 <= nx < w and background[ny, nx] and not reached[ny, nx]:
                reached[ny, nx] = True
                stack.append((ny, nx))
    return mask | (~reached & background)


def _dt1d(f: np.ndarray) -> np.ndarray:
    """1-D squared distance transform of a function with INF markers."""
    n = f.shape[0]
    d = np.zeros(n, dtype=np.float64)
    v = np.zeros(n, dtype=np.int64)
    z = np.zeros(n + 1, dtype=np.float64)
    k = 0
    v[0] = 0
    z[0] = -np.inf
    z[1] = np.inf
    for q in range(1, n):
        s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2.0 * q - 2.0 * v[k])
        while s <= z[k]:
            k -= 1
            s = ((f[q] + q * q) - (f[v[k]] + v[k] * v[k])) / (2.0 * q - 2.0 * v[k])
        k += 1
        v[k] = q
        z[k] = s
        z[k + 1] = np.inf
    k = 0
    for q in range(n):
        while z[k + 1] < q:
            k += 1
        d[q] = (q - v[k]) ** 2 + f[v[k]]
    return d


def distance_to_background(mask: np.ndarray) -> np.ndarray:
    """Euclidean distance from every foreground pixel to the nearest zero.

    Background pixels get distance 0. Exact squared EDT via two 1-D passes.
    """
    h, w = mask.shape
    inf = 1e18
    f = np.where(mask, inf, 0.0).astype(np.float64)
    # Transform along rows (x axis) for each y line.
    mid = np.empty_like(f)
    for y in range(h):
        mid[y, :] = _dt1d(f[y, :])
    out = np.empty_like(mid)
    for x in range(w):
        out[:, x] = _dt1d(mid[:, x])
    return np.sqrt(np.maximum(out, 0.0))


def box_sum(x: np.ndarray, radius: int) -> np.ndarray:
    """Sum of ``x`` over the clipped square window of half-width ``radius``."""
    h, w = x.shape
    integral = np.zeros((h + 1, w + 1), dtype=np.float64)
    integral[1:, 1:] = np.cumsum(np.cumsum(x, axis=0), axis=1)
    ys0 = np.clip(np.arange(h) - radius, 0, h)
    ys1 = np.clip(np.arange(h) + radius + 1, 0, h)
    xs0 = np.clip(np.arange(w) - radius, 0, w)
    xs1 = np.clip(np.arange(w) + radius + 1, 0, w)
    y0 = ys0[:, None]
    y1 = ys1[:, None]
    x0 = xs0[None, :]
    x1 = xs1[None, :]
    return (integral[y1, x1] - integral[y0, x1]
            - integral[y1, x0] + integral[y0, x0])


def box_mean(x: np.ndarray, radius: int) -> np.ndarray:
    h, w = x.shape
    area = ((np.clip(np.arange(h) + radius + 1, 0, h)
             - np.clip(np.arange(h) - radius, 0, h))[:, None]
            * (np.clip(np.arange(w) + radius + 1, 0, w)
               - np.clip(np.arange(w) - radius, 0, w))[None, :])
    return box_sum(x, radius) / area


def shift_clamped(image: np.ndarray, dy: int, dx: int) -> np.ndarray:
    """Shift image by (dy, dx) with edge replication (source index clamp)."""
    h, w = image.shape[-2:]
    sy = np.clip(np.arange(h) + dy, 0, h - 1)
    sx = np.clip(np.arange(w) + dx, 0, w - 1)
    if image.ndim == 2:
        return image[sy[:, None], sx[None, :]]
    return image[:, sy[:, None], sx[None, :]]
