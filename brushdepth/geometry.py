"""NumPy-only geometry and morphology primitives.

Coordinates everywhere in this module are pixel coordinates ``(x, y)`` where
``x`` indexes columns and ``y`` indexes rows (origin at top-left).  Image
arrays keep the usual ``[row, col] = [y, x]`` layout.
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np


@dataclass
class PolylineDistance:
    """Distance field and nearest-segment information for one polyline."""

    distance: np.ndarray          # (H, W) float, Euclidean distance to polyline
    segment_index: np.ndarray     # (H, W) int, nearest segment index
    tangent_x: np.ndarray         # (H, W) float, unit tangent x of nearest segment
    tangent_y: np.ndarray         # (H, W) float, unit tangent y of nearest segment


def grid_coordinates(height: int, width: int) -> tuple[np.ndarray, np.ndarray]:
    """Return ``(xs, ys)`` coordinate grids with ``xs`` shape (H, W)."""
    return np.meshgrid(np.arange(width, dtype=np.float64),
                       np.arange(height, dtype=np.float64))


def polyline_distance_field(
    xs: np.ndarray,
    ys: np.ndarray,
    polyline: np.ndarray | list[tuple[float, float]],
) -> PolylineDistance:
    """Exact Euclidean distance from every grid cell centre to a polyline.

    Also reports the nearest segment index and that segment's unit tangent,
    which is used as the local stroke-flow orientation.
    """
    pts = np.asarray(polyline, dtype=np.float64).reshape(-1, 2)
    if pts.shape[0] < 2:
        raise ValueError("polyline needs at least two points")
    height, width = xs.shape
    flat_x = xs.reshape(-1)
    flat_y = ys.reshape(-1)
    count = flat_x.size

    best_dist = np.full(count, np.inf, dtype=np.float64)
    best_seg = np.zeros(count, dtype=np.int64)
    best_tx = np.zeros(count, dtype=np.float64)
    best_ty = np.zeros(count, dtype=np.float64)

    for seg in range(pts.shape[0] - 1):
        ax, ay = pts[seg]
        bx, by = pts[seg + 1]
        dx, dy = bx - ax, by - ay
        length_sq = dx * dx + dy * dy
        if length_sq <= 0.0:
            continue
        tx, ty = dx / np.sqrt(length_sq), dy / np.sqrt(length_sq)
        t = ((flat_x - ax) * dx + (flat_y - ay) * dy) / length_sq
        np.clip(t, 0.0, 1.0, out=t)
        closest_x = ax + t * dx
        closest_y = ay + t * dy
        dist_sq = (flat_x - closest_x) ** 2 + (flat_y - closest_y) ** 2
        update = dist_sq < best_dist
        if np.any(update):
            best_dist[update] = dist_sq[update]
            best_seg[update] = seg
            best_tx[update] = tx
            best_ty[update] = ty

    return PolylineDistance(
        distance=np.sqrt(best_dist).reshape(height, width),
        segment_index=best_seg.reshape(height, width),
        tangent_x=best_tx.reshape(height, width),
        tangent_y=best_ty.reshape(height, width),
    )


def rasterize_polyline(
    polyline: np.ndarray | list[tuple[float, float]],
    shape: tuple[int, int],
    *,
    step: float = 0.35,
    radius: float = 0.0,
) -> np.ndarray:
    """Rasterize a polyline into a boolean ``(H, W)`` mask.

    Segments are sampled densely so diagonal/steep lines leave no gaps.
    ``radius > 0`` thickens the result with a square neighbourhood.
    """
    height, width = shape
    mask = np.zeros((height, width), dtype=bool)
    pts = np.asarray(polyline, dtype=np.float64).reshape(-1, 2)
    for start, end in zip(pts[:-1], pts[1:]):
        length = float(np.hypot(end[0] - start[0], end[1] - start[1]))
        samples = max(2, int(np.ceil(length / step)) + 1)
        ts = np.linspace(0.0, 1.0, samples)
        px = start[0] + (end[0] - start[0]) * ts
        py = start[1] + (end[1] - start[1]) * ts
        ix = np.rint(px).astype(np.int64)
        iy = np.rint(py).astype(np.int64)
        valid = (ix >= 0) & (ix < width) & (iy >= 0) & (iy < height)
        mask[iy[valid], ix[valid]] = True
    if radius > 0:
        mask = binary_dilation(mask, int(radius))
    return mask


def connected_components(mask: np.ndarray, *, connectivity: int = 4) -> tuple[np.ndarray, int]:
    """Label boolean foreground regions with a BFS union-free flood fill.

    Returns ``(labels, count)`` with labels in ``1..count`` and ``0`` for
    background.  ``connectivity`` may be 4 or 8.
    """
    if mask.ndim != 2:
        raise ValueError("connected_components expects a 2D mask")
    height, width = mask.shape
    labels = np.zeros((height, width), dtype=np.int32)
    neighbors = ((-1, 0), (1, 0), (0, -1), (0, 1))
    if connectivity == 8:
        neighbors += ((-1, -1), (-1, 1), (1, -1), (1, 1))
    count = 0
    for start_y, start_x in zip(*np.nonzero(mask)):
        start_y, start_x = int(start_y), int(start_x)
        if labels[start_y, start_x] != 0:
            continue
        count += 1
        queue: deque[tuple[int, int]] = deque([(int(start_y), int(start_x))])
        labels[start_y, start_x] = count
        while queue:
            y, x = queue.popleft()
            for dy, dx in neighbors:
                ny, nx = y + dy, x + dx
                if 0 <= ny < height and 0 <= nx < width:
                    if mask[ny, nx] and labels[ny, nx] == 0:
                        labels[ny, nx] = count
                        queue.append((ny, nx))
    return labels, count


def shift_array(a: np.ndarray, dy: int, dx: int, fill: float = 0.0) -> np.ndarray:
    """Return ``out[y, x] = a[y + dy, x + dx]`` (neighbour shift).

    Out-of-bounds destinations are filled with ``fill``.  With ``dy=1`` the
    result at row ``y`` is the original row ``y+1`` (the neighbour below).
    """
    out = np.full_like(a, fill, dtype=np.result_type(a, np.float64))
    h, w = a.shape
    y_src0 = max(0, dy)
    y_src1 = min(h, h + dy)
    x_src0 = max(0, dx)
    x_src1 = min(w, w + dx)
    y_dst0 = max(0, -dy)
    y_dst1 = y_dst0 + (y_src1 - y_src0)
    x_dst0 = max(0, -dx)
    x_dst1 = x_dst0 + (x_src1 - x_src0)
    if y_src1 > y_src0 and x_src1 > x_src0:
        out[y_dst0:y_dst1, x_dst0:x_dst1] = a[y_src0:y_src1, x_src0:x_src1]
    return out


def binary_dilation(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    """Square-structuring-element dilation (radius in pixels)."""
    result = mask.astype(bool).copy()
    for _ in range(max(0, int(radius))):
        acc = result.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                acc |= shift_array(result, dy, dx, fill=False).astype(bool)
        result = acc
    return result


def binary_erosion(mask: np.ndarray, radius: int = 1) -> np.ndarray:
    """Square-structuring-element erosion (radius in pixels)."""
    result = mask.astype(bool).copy()
    for _ in range(max(0, int(radius))):
        acc = result.copy()
        for dy in (-1, 0, 1):
            for dx in (-1, 0, 1):
                if dy == 0 and dx == 0:
                    continue
                acc &= shift_array(result, dy, dx, fill=True).astype(bool)
        result = acc
    return result


def sobel_gradients(field: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Sobel gradients ``(gx, gy)`` with ``gx`` along columns (x)."""
    a = field.astype(np.float64)
    kx = np.array([[-1.0, 0.0, 1.0], [-2.0, 0.0, 2.0], [-1.0, 0.0, 1.0]])
    ky = kx.T

    def convolve(kernel: np.ndarray) -> np.ndarray:
        acc = np.zeros_like(a)
        for ky_i in range(3):
            for kx_i in range(3):
                weight = kernel[ky_i, kx_i]
                if weight == 0.0:
                    continue
                dy = ky_i - 1
                dx = kx_i - 1
                acc += weight * shift_array(a, dy, dx, fill=0.0)
        return acc

    return convolve(kx) / 8.0, convolve(ky) / 8.0


def box_blur(field: np.ndarray, radius: int = 2) -> np.ndarray:
    """Separable box blur with a square window of half-width ``radius``."""
    a = field.astype(np.float64)
    r = max(0, int(radius))
    for _ in range(2):
        acc = np.zeros_like(a)
        width = 2 * r + 1
        for offset in range(-r, r + 1):
            acc += shift_array(a, 0, offset, fill=0.0) if _ == 0 else shift_array(
                a, offset, 0, fill=0.0
            )
        a = acc / width
    return a


def normalize_vectors(vx: np.ndarray, vy: np.ndarray, eps: float = 1e-12):
    """Normalize vector components, returning unit vectors and magnitudes."""
    mag = np.hypot(vx, vy)
    safe = np.maximum(mag, eps)
    return vx / safe, vy / safe, mag


def angle_deg(vx: float, vy: float) -> float:
    """Orientation angle of vector ``(vx, vy)`` in degrees, in ``[0, 180)``."""
    return float(np.degrees(np.arctan2(vy, vx)) % 180.0)


def angular_distance_deg(a: float, b: float) -> float:
    """Smallest distance between two unoriented line angles in ``[0, 90]``."""
    diff = abs((a - b) % 180.0)
    return min(diff, 180.0 - diff)
