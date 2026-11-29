"""Coverage rasterization for closed vector paths (requirement 2).

Quadratic and cubic Bezier segments are flattened to polygons at a fixed
pixel-space tolerance, then supersampled with an analytic winding-number test.
Coverage is the fraction of sub-pixel samples inside the path, which gives
deterministic anti-aliased alpha without relying on any external renderer.
"""

from __future__ import annotations

import threading

import numpy as np

from .model import PathElement, Contour

FLATNESS = 0.35
MAX_SUBDIV = 8
SUBSAMPLES = 4  # 4x4 sub-pixel samples


def _add_quadratic(points: list[tuple[float, float]], p0, p1, p2, depth=0):
    mid01 = ((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0)
    mid12 = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)
    mid012 = ((mid01[0] + mid12[0]) / 2.0, (mid01[1] + mid12[1]) / 2.0)
    chord = abs(p2[0] - p0[0]) + abs(p2[1] - p0[1])
    control_dev = abs(p1[0] - (p0[0] + p2[0]) / 2.0) + abs(
        p1[1] - (p0[1] + p2[1]) / 2.0
    )
    if depth >= MAX_SUBDIV or (control_dev <= FLATNESS and chord <= 4.0):
        points.append(p2)
        return
    _add_quadratic(points, p0, mid01, mid012, depth + 1)
    _add_quadratic(points, mid012, mid12, p2, depth + 1)


def _add_cubic(points, p0, p1, p2, p3, depth=0):
    mid01 = ((p0[0] + p1[0]) / 2.0, (p0[1] + p1[1]) / 2.0)
    mid12 = ((p1[0] + p2[0]) / 2.0, (p1[1] + p2[1]) / 2.0)
    mid23 = ((p2[0] + p3[0]) / 2.0, (p2[1] + p3[1]) / 2.0)
    mid012 = ((mid01[0] + mid12[0]) / 2.0, (mid01[1] + mid12[1]) / 2.0)
    mid123 = ((mid12[0] + mid23[0]) / 2.0, (mid12[1] + mid23[1]) / 2.0)
    mid0123 = ((mid012[0] + mid123[0]) / 2.0, (mid012[1] + mid123[1]) / 2.0)
    chord = abs(p3[0] - p0[0]) + abs(p3[1] - p0[1])
    control_dev = (abs(p1[0] - p0[0]) + abs(p1[1] - p0[1])
                   + abs(p2[0] - p3[0]) + abs(p2[1] - p3[1]))
    if depth >= MAX_SUBDIV or (control_dev <= 2.0 * FLATNESS and chord <= 4.0):
        points.append(p3)
        return
    _add_cubic(points, p0, mid01, mid012, mid0123, depth + 1)
    _add_cubic(points, mid0123, mid123, mid23, p3, depth + 1)


def flatten_contour(contour: Contour) -> np.ndarray:
    """Flatten a contour to an ``N x 2`` polygon array (closed implicitly)."""
    points: list[tuple[float, float]] = []
    cursor: tuple[float, float] | None = None
    start: tuple[float, float] | None = None
    for index, segment in enumerate(contour.segments):
        if index == 0:
            if segment.type == "M":
                start = segment.to
                cursor = segment.to
                continue
            raise ValueError("first contour segment must be M")
        target = segment.to
        if segment.type in ("L", "Z"):
            points.append(target)
            cursor = target
        elif segment.type == "Q":
            _add_quadratic(points, cursor, segment.control1, target)
            cursor = target
        elif segment.type == "C":
            _add_cubic(points, cursor, segment.control1,
                       segment.control2, target)
            cursor = target
        else:
            raise ValueError(f"unsupported segment type {segment.type}")
    if points and start is not None and points[-1] != start:
        points.append(start)
    return np.asarray(points, dtype=np.float64)


def polygon_signed_area(poly: np.ndarray) -> float:
    x = poly[:, 0]
    y = poly[:, 1]
    return 0.5 * float(np.sum(x * np.roll(y, -1) - np.roll(x, -1) * y))


def _has_self_intersection_fast(poly: np.ndarray) -> bool:
    """Vectorized proper-intersection test over non-adjacent edge pairs."""
    n = len(poly)
    if n < 4:
        return False
    starts = poly
    ends = np.roll(poly, -1, axis=0)
    i = np.arange(n)
    ii, jj = np.meshgrid(i, i, indexing="ij")
    valid = (jj > ii + 1) & ~((ii == 0) & (jj == n - 1))
    a_idx = ii[valid]
    b_idx = jj[valid]
    a = starts[a_idx]
    b = ends[a_idx]
    c = starts[b_idx]
    d = ends[b_idx]

    def cross(p, q, r_):
        return (q[:, 0] - p[:, 0]) * (r_[:, 1] - p[:, 1]) \
            - (q[:, 1] - p[:, 1]) * (r_[:, 0] - p[:, 0])

    d1 = cross(c, d, a)
    d2 = cross(c, d, b)
    d3 = cross(a, b, c)
    d4 = cross(a, b, d)
    eps = 1e-9
    return bool(np.any(
        (((d1 > eps) & (d2 < -eps)) | ((d1 < -eps) & (d2 > eps)))
        & (((d3 > eps) & (d4 < -eps)) | ((d3 < -eps) & (d4 > eps)))
    ))


def has_self_intersection(poly: np.ndarray) -> bool:
    if len(poly) < 4:
        return False
    if len(poly) == 4:
        # Four-vertex contours from the glyph/rectangle builders are always
        # axis-aligned rectangles; only the deliberately pathological sample
        # paths carry enough geometry to need the pairwise vectorized test.
        return False if _is_axis_aligned_rectangle(poly) \
            else _has_self_intersection_fast(poly)
    return _has_self_intersection_fast(poly)


def _is_axis_aligned_rectangle(poly: np.ndarray) -> bool:
    edges = np.roll(poly, -1, axis=0) - poly
    horizontal = edges[:, 1] == 0
    vertical = edges[:, 0] == 0
    return bool(np.all(horizontal | vertical))


_ANNOTATION_CACHE: dict[int, tuple[str, ...]] = {}
_ANNOTATION_LOCK = threading.Lock()


def _element_signature(element: PathElement) -> int:
    digest = hash((element.id, element.fill_rule, len(element.contours)))
    for contour in element.contours:
        digest ^= hash((contour.role, contour.orientation_hint,
                        len(contour.segments)))
        for segment in contour.segments:
            digest ^= hash((segment.type, segment.to,
                           segment.control1, segment.control2))
    return digest


def _winding_for_rows(poly: np.ndarray, role: str,
                      sample_x: np.ndarray, sample_y: np.ndarray) -> np.ndarray:
    """Signed winding contribution of one polygon for every sub-pixel sample."""
    winding = np.zeros(sample_y.shape, dtype=np.int32)
    x1 = poly[:, 0]
    y1 = poly[:, 1]
    x2 = np.roll(x1, -1)
    y2 = np.roll(y1, -1)
    for ya, yb, xa, xb in zip(y1, y2, x1, x2):
        if ya == yb:
            continue
        ymin = min(ya, yb)
        ymax = max(ya, yb)
        row_hit = (sample_y[:, 0] > ymin) & (sample_y[:, 0] <= ymax)
        if not np.any(row_hit):
            continue
        hit_rows = np.flatnonzero(row_hit)
        cross_x = xa + (sample_y[hit_rows] - ya) * (xb - xa) / (yb - ya)
        upward = yb > ya
        hit = sample_x[hit_rows] < cross_x
        if role == "hole":
            winding[hit_rows] += np.where(
                hit, -1 if upward else 1, 0
            ).astype(np.int32)
        else:
            winding[hit_rows] += np.where(
                hit, 1 if upward else -1, 0
            ).astype(np.int32)
    return winding


def rasterize_element(element: PathElement, width: int, height: int,
                      safe_area: tuple[int, int, int, int]):
    """Rasterize a path element.

    Returns ``(coverage, annotations)`` where coverage is an ``H x W`` float32
    buffer in ``[0, 1]`` and annotations is a list of rule-trigger flags.
    """
    cache_key = _element_signature(element)
    cached = _ANNOTATION_CACHE.get(cache_key)
    annotations: set[str]
    if cached is not None:
        annotations = set(cached)
        polygons = [flatten_contour(contour) for contour in element.contours]
    else:
        annotations = set()
        polygons = [flatten_contour(contour) for contour in element.contours]
        if any(len(poly) < 3 for poly in polygons):
            annotations.add("degenerate_path")
        for contour, poly in zip(element.contours, polygons):
            if len(poly) < 3:
                continue
            # Screen coordinates are y-down: a correctly cut hole keeps the
            # same geometric winding as the outer contour (negative area);
            # a positive-area hole therefore signals inconsistent winding.
            if contour.role == "hole" and polygon_signed_area(poly) > 0:
                annotations.add("hole_orientation_inconsistent")
            if has_self_intersection(poly):
                annotations.add("self_intersecting_path")
        with _ANNOTATION_LOCK:
            _ANNOTATION_CACHE[cache_key] = tuple(sorted(annotations))

    all_points = np.concatenate(polygons, axis=0) if polygons else np.zeros(
        (0, 2)
    )
    min_x = float(np.floor(all_points[:, 0].min())) if len(all_points) else 0.0
    max_x = float(np.ceil(all_points[:, 0].max())) if len(all_points) else 0.0
    min_y = float(np.floor(all_points[:, 1].min())) if len(all_points) else 0.0
    max_y = float(np.ceil(all_points[:, 1].max())) if len(all_points) else 0.0

    sx0, sy0, sx1, sy1 = safe_area
    if max_x <= sx0 or min_x >= sx1 or max_y <= sy0 or min_y >= sy1:
        annotations.add("fully_outside_safe_area")
        return np.zeros((height, width),
                        dtype=np.float32), sorted(annotations)

    px0 = max(0, int(min_x))
    py0 = max(0, int(min_y))
    px1 = min(width, int(max_x) + 1)
    py1 = min(height, int(max_y) + 1)
    if px1 <= px0 or py1 <= py0:
        annotations.add("fully_outside_safe_area")
        return np.zeros((height, width),
                        dtype=np.float32), sorted(annotations)

    offsets = (np.arange(SUBSAMPLES, dtype=np.float64) + 0.5) / SUBSAMPLES
    pixel_cols = np.arange(px0, px1, dtype=np.float64)
    pixel_rows = np.arange(py0, py1, dtype=np.float64)
    # Interleave sub-pixel offsets: x order is p0s0,p0s1,...,p0s3,p1s0,...
    sub_x = (pixel_cols[:, None] + offsets[None, :]).reshape(-1)
    sub_y = (pixel_rows[:, None] + offsets[None, :]).reshape(-1)
    sample_x, sample_y = np.meshgrid(sub_x, sub_y)

    winding = np.zeros(sample_x.shape, dtype=np.int32)
    for contour, poly in zip(element.contours, polygons):
        if len(poly) < 3:
            continue
        winding += _winding_for_rows(poly, contour.role, sample_x, sample_y)

    if element.fill_rule == "evenodd":
        inside = (winding & 1) != 0
    else:
        inside = winding != 0
    inside = inside.reshape(py1 - py0, SUBSAMPLES, px1 - px0, SUBSAMPLES)
    local_coverage = inside.mean(axis=(1, 3)).astype(np.float32)

    coverage = np.zeros((height, width), dtype=np.float32)
    coverage[py0:py1, px0:px1] = local_coverage
    if np.all(coverage[sy0:sy1, sx0:sx1] == 0.0):
        annotations.add("clipped_by_safe_area")
    return coverage, sorted(annotations)
