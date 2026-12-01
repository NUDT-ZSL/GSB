"""NumPy geometry primitives for closed stroke contours.

Coordinate convention used throughout the project:

* units are points (pt);
* origin is the glyph baseline reference point;
* ``x`` points right, ``y`` points up (font convention);
* a contour ring is an ordered list of vertices and is implicitly closed
  (the segment from the last vertex back to the first is part of the ring).
"""

from __future__ import annotations

from typing import Iterable, Sequence

import numpy as np

PointArray = np.ndarray


def as_points(points: Sequence[Sequence[float]] | np.ndarray) -> PointArray:
    arr = np.asarray(points, dtype=float)
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"expected an Nx2 point sequence, got shape {arr.shape}")
    return arr


def bbox_of(points: Sequence[Sequence[float]] | np.ndarray) -> tuple[float, float, float, float]:
    """Return ``(min_x, min_y, max_x, max_y)``."""
    arr = as_points(points)
    if arr.size == 0:
        raise ValueError("cannot compute bbox of empty contour")
    lo = arr.min(axis=0)
    hi = arr.max(axis=0)
    return float(lo[0]), float(lo[1]), float(hi[0]), float(hi[1])


def bbox_union(bboxes: Iterable[tuple[float, float, float, float]]) -> tuple[float, float, float, float]:
    boxes = list(bboxes)
    if not boxes:
        raise ValueError("empty bbox union")
    return (
        min(b[0] for b in boxes),
        min(b[1] for b in boxes),
        max(b[2] for b in boxes),
        max(b[3] for b in boxes),
    )


def bbox_intersects(
    a: tuple[float, float, float, float],
    b: tuple[float, float, float, float],
    *,
    gap: float = 0.0,
) -> bool:
    """True if the axis-aligned boxes overlap (or are closer than ``gap``)."""
    return not (
        a[2] + gap <= b[0]
        or b[2] + gap <= a[0]
        or a[3] + gap <= b[1]
        or b[3] + gap <= a[1]
    )


def normalize_ring(points: Sequence[Sequence[float]] | np.ndarray, *, tol: float = 1e-7) -> tuple[PointArray, bool]:
    """Return a clean implicit ring.

    If the draft repeats the first vertex at the end (explicit closure), the
    duplicate is removed.  The second return value reports explicit closure in
    the source data.
    """
    arr = as_points(points)
    explicit = bool(len(arr) >= 2 and np.allclose(arr[0], arr[-1], atol=tol))
    if explicit:
        arr = arr[:-1].copy()
    return arr, explicit


def ring_is_closed(points: Sequence[Sequence[float]] | np.ndarray, *, tol: float = 1e-6) -> bool:
    """A ring is closed when it has at least 3 vertices (implicit closure) or
    when an explicit repeated endpoint is present."""
    arr = as_points(points)
    if len(arr) < 3:
        return False
    if np.allclose(arr[0], arr[-1], atol=tol):
        return True
    return True


def ring_segments(points: PointArray, *, closed: bool = True) -> tuple[PointArray, PointArray]:
    arr = as_points(points)
    if closed:
        start = arr
        end = np.roll(arr, -1, axis=0)
    else:
        start = arr[:-1]
        end = arr[1:]
    return start, end


def point_to_segment_distances(
    query: PointArray,
    seg_start: PointArray,
    seg_end: PointArray,
) -> PointArray:
    """Distance from every query point (M,2) to every segment (S,).

    Returns an ``(M, S)`` matrix.
    """
    p = as_points(query)
    a = as_points(seg_start)
    b = as_points(seg_end)
    ab = b - a
    denom = np.einsum("ij,ij->i", ab, ab)
    denom = np.where(denom < 1e-18, 1e-18, denom)
    ap = p[:, None, :] - a[None, :, :]
    t = np.einsum("msj,sj->ms", ap, ab) / denom[None, :]
    t = np.clip(t, 0.0, 1.0)
    closest = a[None, :, :] + t[:, :, None] * ab[None, :, :]
    return np.linalg.norm(p[:, None, :] - closest, axis=2)


def min_distance_between_rings(
    ring_a: Sequence[Sequence[float]] | np.ndarray,
    ring_b: Sequence[Sequence[float]] | np.ndarray,
) -> float:
    """Minimum Euclidean distance between two closed polylines.

    The minimum of two polylines is attained at a vertex/edge pair, so checking
    every vertex of each ring against every segment of the other is exact for
    the polygon distance.
    """
    a = as_points(ring_a)
    b = as_points(ring_b)
    if len(a) < 2 or len(b) < 2:
        return float("inf")
    a0, a1 = ring_segments(a, closed=True)
    b0, b1 = ring_segments(b, closed=True)
    d_ab = point_to_segment_distances(a, b0, b1).min()
    d_ba = point_to_segment_distances(b, a0, a1).min()
    return float(min(d_ab, d_ba))


def polyline_length(points: Sequence[Sequence[float]] | np.ndarray, *, closed: bool = False) -> float:
    arr = as_points(points)
    if len(arr) < 2:
        return 0.0
    seg = np.diff(arr, axis=0)
    total = float(np.linalg.norm(seg, axis=1).sum())
    if closed:
        total += float(np.linalg.norm(arr[0] - arr[-1]))
    return total


def resample_open(points: Sequence[Sequence[float]] | np.ndarray, n: int) -> PointArray:
    """Arc-length resample an open polyline to ``n`` equally spaced points."""
    arr = as_points(points)
    n = int(n)
    if n < 2:
        return arr[:1].copy()
    if len(arr) == 1:
        return np.repeat(arr, n, axis=0)
    seg_len = np.linalg.norm(np.diff(arr, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_len)])
    total = float(cum[-1])
    if total < 1e-12:
        return np.repeat(arr[:1], n, axis=0)
    targets = np.linspace(0.0, total, n)
    out = np.empty((n, 2))
    for coord in range(2):
        out[:, coord] = np.interp(targets, cum, arr[:, coord])
    return out


def resample_closed(points: Sequence[Sequence[float]] | np.ndarray, n: int) -> PointArray:
    """Arc-length resample a closed ring to ``n`` equally spaced vertices."""
    arr = as_points(points)
    n = int(n)
    if n < 3 or len(arr) < 3:
        return resample_open(arr, max(2, n))
    closed = np.vstack([arr, arr[:1]])
    seg_len = np.linalg.norm(np.diff(closed, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg_len)])
    total = float(cum[-1])
    if total < 1e-12:
        return np.repeat(arr[:1], n, axis=0)
    targets = np.linspace(0.0, total, n, endpoint=False)
    out = np.empty((n, 2))
    for coord in range(2):
        out[:, coord] = np.interp(targets, cum, closed[:, coord])
    return out


def catmull_rom_chain(controls: Sequence[Sequence[float]] | np.ndarray, samples_per_seg: int = 10) -> PointArray:
    """Sample a Catmull-Rom spline through the control points."""
    p = as_points(controls)
    if len(p) == 1:
        return p.copy()
    if len(p) == 2:
        return resample_open(p, max(2, samples_per_seg + 1))
    pieces: list[np.ndarray] = []
    count = int(samples_per_seg)
    for i in range(len(p) - 1):
        p0 = p[max(i - 1, 0)]
        p1 = p[i]
        p2 = p[i + 1]
        p3 = p[min(i + 2, len(p) - 1)]
        ts = np.arange(count) / count
        t2 = ts * ts
        t3 = t2 * ts
        q = 0.5 * (
            2.0 * p1[None, :]
            + (-p0 + p2)[None, :] * ts[:, None]
            + (2.0 * p0 - 5.0 * p1 + 4.0 * p2 - p3)[None, :] * t2[:, None]
            + (-p0 + 3.0 * p1 - 3.0 * p2 + p3)[None, :] * t3[:, None]
        )
        pieces.append(q)
    pieces.append(p[-1][None, :])
    return np.vstack(pieces)


def central_tangents(points: PointArray, *, closed: bool = False) -> PointArray:
    arr = as_points(points)
    n = len(arr)
    tangents = np.empty_like(arr)
    if closed:
        prev = np.roll(arr, 1, axis=0)
        nxt = np.roll(arr, -1, axis=0)
    else:
        prev = np.vstack([arr[:1], arr[:-1]])
        nxt = np.vstack([arr[1:], arr[-1:]])
    tangents = nxt - prev
    norms = np.linalg.norm(tangents, axis=1, keepdims=True)
    norms[norms < 1e-12] = 1.0
    return tangents / norms


def turning_angles(points: Sequence[Sequence[float]] | np.ndarray, *, closed: bool = True) -> PointArray:
    """Signed turning angle (radians) at each vertex."""
    arr = as_points(points)
    n = len(arr)
    idx = np.arange(n)
    if closed:
        prev = arr[(idx - 1) % n]
        nxt = arr[(idx + 1) % n]
    else:
        prev = np.vstack([arr[:1], arr[:-1]])
        nxt = np.vstack([arr[1:], arr[-1:]])
    v1 = arr - prev
    v2 = nxt - arr
    cross = v1[:, 0] * v2[:, 1] - v1[:, 1] * v2[:, 0]
    dot = np.einsum("ij,ij->i", v1, v2)
    return np.arctan2(cross, dot)


def curvature_samples(points: Sequence[Sequence[float]] | np.ndarray, *, closed: bool = True) -> PointArray:
    """Physical curvature magnitude (1/pt) at each vertex.

    Uses the signed turning angle divided by the mean adjacent edge length,
    which is approximately sampling-density independent.
    """
    arr = as_points(points)
    theta = turning_angles(arr, closed=closed)
    n = len(arr)
    if closed:
        edge_prev = np.linalg.norm(arr - np.roll(arr, 1, axis=0), axis=1)
        edge_next = np.linalg.norm(np.roll(arr, -1, axis=0) - arr, axis=1)
    else:
        edge_prev = np.concatenate([[np.linalg.norm(arr[1] - arr[0])], np.linalg.norm(np.diff(arr, axis=0), axis=1)])
        edge_next = np.concatenate([np.linalg.norm(np.diff(arr, axis=0), axis=1), [np.linalg.norm(arr[-1] - arr[-2])]])
    mean_edge = 0.5 * (edge_prev + edge_next)
    mean_edge = np.where(mean_edge < 1e-9, 1e-9, mean_edge)
    return np.abs(theta) / mean_edge


def curvature_jump_max(points: Sequence[Sequence[float]] | np.ndarray, *, closed: bool = True) -> float:
    """Maximum frame-to-frame change of turning angle (radians).

    A small value means the curvature varies smoothly at the sampling step.
    """
    theta = turning_angles(points, closed=closed)
    if closed and len(theta) > 1:
        cyclic = np.concatenate([theta, theta[:1]])
    else:
        cyclic = theta
    if len(cyclic) < 2:
        return 0.0
    return float(np.max(np.abs(np.diff(cyclic))))


def width_samples_from_ring(points: Sequence[Sequence[float]] | np.ndarray) -> PointArray:
    """Estimate local stroke width at every ring vertex.

    For a vertex on one boundary chain, the minimum distance to any
    non-incident ring segment approximates the distance to the opposite
    boundary, i.e. the local stroke thickness.
    """
    ring = as_points(points)
    m = len(ring)
    if m < 4:
        return np.full(m, np.nan)
    seg_start, seg_end = ring_segments(ring, closed=True)
    dist = point_to_segment_distances(ring, seg_start, seg_end)  # (M, M)
    idx = np.arange(m)
    dist[idx, idx] = np.inf  # incident outgoing segment
    dist[idx, (idx - 1) % m] = np.inf  # incident incoming segment
    return dist.min(axis=1)


def recover_spine_and_width(
    ring: Sequence[Sequence[float]] | np.ndarray,
    n_samples: int,
) -> tuple[PointArray, PointArray]:
    """Recover a centre spine and half-width profile from a stroke ring.

    The two farthest ring vertices are taken as the two stroke tips; the two
    ring arcs between them are the two boundary chains.  Both chains are
    arc-length resampled to ``n_samples`` and averaged.
    """
    p = as_points(ring)
    m = len(p)
    if m < 4:
        spine = resample_open(p, n_samples)
        return spine, np.zeros(n_samples)
    dmat = np.linalg.norm(p[:, None, :] - p[None, :, :], axis=2)
    i, j = np.unravel_index(int(np.argmax(dmat)), dmat.shape)
    ei, ej = int(i), int(j)
    a, b = sorted((ei, ej))
    chain_a = p[a : b + 1]
    chain_other_ba = np.vstack([p[b:], p[: a + 1]])
    chain_other_ab = chain_other_ba[::-1]
    c1 = resample_open(chain_a, n_samples)
    c2 = resample_open(chain_other_ab, n_samples)
    spine = 0.5 * (c1 + c2)
    half_width = 0.5 * np.linalg.norm(c1 - c2, axis=1)
    # Canonical orientation: the sharper / more pointed cap is placed at the
    # last spine sample, where the generator applies tip semantics (sharpness,
    # lift).  Cap sharpness is measured by the distance between the two ring
    # neighbours of each diameter endpoint.
    def _cap_width(idx: int) -> float:
        m = len(p)
        return float(np.linalg.norm(p[(idx + 1) % m] - p[(idx - 1) % m]))

    if _cap_width(a) < _cap_width(b):
        spine = spine[::-1].copy()
        half_width = half_width[::-1].copy()
    return spine, half_width


def smooth_1d(values: Sequence[float] | np.ndarray, window: int = 5) -> PointArray:
    """Edge-preserving moving-average smoothing with edge padding."""
    x = np.asarray(values, dtype=float)
    w = max(1, int(window))
    if w % 2 == 0:
        w += 1
    if len(x) < 3 or w <= 1:
        return x.copy()
    pad = w // 2
    padded = np.pad(x, pad, mode="edge")
    kernel = np.ones(w, dtype=float) / w
    return np.convolve(padded, kernel, mode="valid")[: len(x)]


def smooth_points(points: Sequence[Sequence[float]] | np.ndarray, window: int = 5) -> PointArray:
    arr = as_points(points)
    out = arr.copy()
    for coord in range(2):
        out[:, coord] = smooth_1d(arr[:, coord], window)
    return out


def smoothstep(t: Sequence[float] | np.ndarray) -> PointArray:
    x = np.clip(np.asarray(t, dtype=float), 0.0, 1.0)
    return x * x * (3.0 - 2.0 * x)


def quantile_stats(samples: Sequence[float] | np.ndarray) -> dict[str, float]:
    arr = np.asarray(samples, dtype=float)
    arr = arr[np.isfinite(arr)]
    if arr.size == 0:
        return {"count": 0, "mean": 0.0, "std": 0.0, "median": 0.0,
                "q05": 0.0, "q25": 0.0, "q75": 0.0, "q95": 0.0,
                "min": 0.0, "max": 0.0}
    q = np.quantile(arr, [0.0, 0.05, 0.25, 0.5, 0.75, 0.95, 1.0])
    return {
        "count": int(arr.size),
        "mean": float(np.mean(arr)),
        "std": float(np.std(arr)),
        "median": float(q[3]),
        "q05": float(q[1]),
        "q25": float(q[2]),
        "q75": float(q[4]),
        "q95": float(q[5]),
        "min": float(q[0]),
        "max": float(q[6]),
    }


def robust_z(value: float, reference_values: Sequence[float] | np.ndarray) -> float:
    """Robust z-score against a reference distribution (median + MAD)."""
    ref = np.asarray(reference_values, dtype=float)
    ref = ref[np.isfinite(ref)]
    if ref.size == 0:
        return 0.0
    med = float(np.median(ref))
    mad = float(np.median(np.abs(ref - med)))
    scale = 1.4826 * mad
    if scale < 1e-9:
        scale = float(np.std(ref))
    if scale < 1e-9:
        return 0.0 if abs(value - med) < 1e-9 else float(np.sign(value - med) * 9.9)
    return float((value - med) / scale)
