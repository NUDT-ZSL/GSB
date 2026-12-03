"""Geometry primitives: arc-length resampling, curvature, shape context.

All descriptors are invariant to translation and to uniform scale:

* resampling works in normalized arc-length parameter;
* curvature is reported dimensionless (``kappa * length``);
* shape-context radial distances are normalized by the median pairwise
  distance and angular bins are measured relative to the local tangent
  (which also makes the descriptor tolerant to in-plane rotation).
"""

from __future__ import annotations

import math

import numpy as np
from PIL import Image, ImageDraw


EPS = 1e-12


# ---------------------------------------------------------------------------
# Polygon / polyline basics
# ---------------------------------------------------------------------------

def as_points(value) -> np.ndarray:
    arr = np.asarray(value, dtype=float)
    if arr.ndim != 2 or arr.shape[1] != 2:
        raise ValueError(f"expected Nx2 point array, got shape {arr.shape}")
    if not np.all(np.isfinite(arr)):
        raise ValueError("point coordinates contain NaN/Inf")
    return arr


def remove_duplicate_points(points: np.ndarray, tol: float = 1e-6) -> np.ndarray:
    if len(points) <= 1:
        return points
    keep = [0]
    for i in range(1, len(points)):
        if np.linalg.norm(points[i] - points[keep[-1]]) > tol:
            keep.append(i)
    return points[np.asarray(keep)]


def polyline_length(points: np.ndarray, closed: bool = False) -> float:
    pts = np.asarray(points, dtype=float)
    if len(pts) < 2:
        return 0.0
    seg = np.diff(pts, axis=0)
    total = float(np.sum(np.hypot(seg[:, 0], seg[:, 1])))
    if closed:
        total += float(np.hypot(*(pts[0] - pts[-1])))
    return total


def polygon_area(points: np.ndarray) -> float:
    pts = np.asarray(points, dtype=float)
    if len(pts) < 3:
        return 0.0
    x = pts[:, 0]
    y = pts[:, 1]
    return float(0.5 * abs(np.dot(x, np.roll(y, -1)) - np.dot(y, np.roll(x, -1))))


def _interp_along(points: np.ndarray, targets: np.ndarray, closed: bool):
    """Interpolate ``points`` at arc-length targets (array)."""
    pts = np.asarray(points, dtype=float)
    if closed:
        chain = np.vstack([pts, pts[:1]])
    else:
        chain = pts
    seg = np.diff(chain, axis=0)
    seg_len = np.hypot(seg[:, 0], seg[:, 1])
    cum = np.concatenate([[0.0], np.cumsum(seg_len)])
    total = float(cum[-1])
    if total <= EPS:
        raise ValueError("degenerate zero-length polyline")
    targets = np.asarray(targets, dtype=float)
    targets = np.clip(targets, 0.0, total if not closed else total - EPS)
    seg_idx = np.searchsorted(cum, targets, side="right") - 1
    seg_idx = np.clip(seg_idx, 0, len(seg_len) - 1)
    t0 = cum[seg_idx]
    t1 = cum[seg_idx + 1]
    alpha = np.where(t1 - t0 > EPS, (targets - t0) / np.maximum(t1 - t0, EPS), 0.0)
    out = chain[seg_idx] + alpha[:, None] * (chain[seg_idx + 1] - chain[seg_idx])
    return out, total


def resample_closed(polygon, n: int):
    """Equal-arc-length resampling of a closed polygon -> (n,2) plus perimeter."""
    pts = remove_duplicate_points(as_points(polygon))
    if len(pts) < 3:
        raise ValueError("closed polygon needs at least 3 distinct points")
    total = polyline_length(pts, closed=True)
    targets = np.linspace(0.0, total, n, endpoint=False)
    out, _ = _interp_along(pts, targets, closed=True)
    return out, total


def resample_open(polyline, n: int):
    """Equal-arc-length resampling of an open polyline -> (n,2) plus length."""
    pts = remove_duplicate_points(as_points(polyline))
    if len(pts) < 2:
        raise ValueError("open polyline needs at least 2 distinct points")
    total = polyline_length(pts, closed=False)
    targets = np.linspace(0.0, total, n, endpoint=True)
    out, _ = _interp_along(pts, targets, closed=False)
    return out, total


# ---------------------------------------------------------------------------
# Tangents / normals / curvature
# ---------------------------------------------------------------------------

def tangent_angles(points: np.ndarray, closed: bool = False) -> np.ndarray:
    pts = np.asarray(points, dtype=float)
    if closed:
        prev = np.roll(pts, 1, axis=0)
        nxt = np.roll(pts, -1, axis=0)
    else:
        prev = np.vstack([pts[0:1], pts[:-1]])
        nxt = np.vstack([pts[1:], pts[-1:]])
    vec = nxt - prev
    return np.arctan2(vec[:, 1], vec[:, 0])


def gaussian_smooth_1d(x: np.ndarray, sigma: float, periodic: bool = False) -> np.ndarray:
    if sigma <= 0:
        return np.asarray(x, dtype=float)
    radius = max(1, int(round(3.0 * sigma)))
    t = np.arange(-radius, radius + 1, dtype=float)
    kernel = np.exp(-(t ** 2) / (2.0 * sigma ** 2))
    kernel /= kernel.sum()
    x = np.asarray(x, dtype=float)
    if periodic:
        padded = np.pad(x, radius, mode="wrap")
    else:
        padded = np.pad(x, radius, mode="edge")
    return np.convolve(padded, kernel, mode="valid")


def curvature_profile(points: np.ndarray, closed: bool, smooth_sigma: float = 2.0):
    """Dimensionless curvature sequence ``kappa * length``.

    For equal-arc resampled points this approximates ``d(theta)/d(t)`` with
    ``t`` the normalized arc parameter, so it is invariant to uniform scale.
    Returns ``(curv_norm, tangent_angles)``.
    """
    pts = np.asarray(points, dtype=float)
    n = len(pts)
    length = polyline_length(pts, closed=closed)
    if closed:
        ds = length / n
    else:
        ds = length / max(n - 1, 1)
    ang = tangent_angles(pts, closed=closed)
    unwrapped = np.unwrap(ang)
    kappa = np.gradient(unwrapped, ds)
    kappa = gaussian_smooth_1d(kappa, smooth_sigma, periodic=closed)
    curv_norm = kappa * length
    return curv_norm, ang


def normal_angles(points: np.ndarray, closed: bool = False) -> np.ndarray:
    """Outward-ish normal angle = tangent rotated by +90 deg (convention)."""
    return tangent_angles(points, closed=closed) + math.pi / 2.0


def wrap_angle_diff(diff: np.ndarray | float) -> np.ndarray:
    return (np.asarray(diff, dtype=float) + math.pi) % (2.0 * math.pi) - math.pi


def circular_mean_angle(angles: np.ndarray, weights: np.ndarray | None = None) -> float:
    ang = np.asarray(angles, dtype=float)
    if weights is None:
        weights = np.ones_like(ang)
    w = np.asarray(weights, dtype=float)
    sx = float(np.sum(w * np.sin(ang)))
    cx = float(np.sum(w * np.cos(ang)))
    return math.atan2(sx, cx)


# ---------------------------------------------------------------------------
# Shape context (translation + scale + rotation tolerant via tangent frames)
# ---------------------------------------------------------------------------

def shape_context(points: np.ndarray, radial_bins: int = 5, angular_bins: int = 12,
                  radial_min: float = 0.06, radial_max: float = 2.2) -> np.ndarray:
    """Return shape-context histograms of shape ``(N, radial_bins*angular_bins)``.

    Radial coordinates are normalized by the median pairwise distance
    (scale invariance).  Angular coordinates are relative to the local
    contour tangent (rotation invariance).  Each row is L1-normalized.
    """
    pts = np.asarray(points, dtype=float)
    n = len(pts)
    diff = pts[:, None, :] - pts[None, :, :]
    dist = np.hypot(diff[:, :, 0], diff[:, :, 1])
    positive = dist[dist > EPS]
    scale = float(np.median(positive)) if positive.size else 1.0
    if scale <= EPS:
        scale = 1.0
    dist_norm = dist / scale

    vector_angle = np.arctan2(diff[:, :, 1], diff[:, :, 0])
    tan = tangent_angles(pts, closed=True)
    rel_angle = (vector_angle - tan[:, None]) % (2.0 * math.pi)

    radial_edges = np.geomspace(radial_min, radial_max, radial_bins + 1)
    hist = np.zeros((n, radial_bins * angular_bins), dtype=float)
    ang_bin_width = 2.0 * math.pi / angular_bins
    for i in range(n):
        for j in range(n):
            if i == j:
                continue
            r = dist_norm[i, j]
            rb = int(np.searchsorted(radial_edges, r, side="right") - 1)
            rb = min(max(rb, 0), radial_bins - 1)
            ab = int(rel_angle[i, j] / ang_bin_width)
            ab = min(max(ab, 0), angular_bins - 1)
            hist[i, rb * angular_bins + ab] += 1.0
    row_sum = hist.sum(axis=1, keepdims=True)
    hist /= np.maximum(row_sum, EPS)
    return hist


def shape_context_distance(hist_a: np.ndarray, hist_b: np.ndarray):
    """Best cyclic-shift histogram-intersection distance in ``[0, 1]``.

    Returns ``(distance, best_shift)`` where shift aligns sample ``i`` of A
    with sample ``(i + shift) mod N`` of B.
    """
    ha = np.asarray(hist_a, dtype=float)
    hb = np.asarray(hist_b, dtype=float)
    n = ha.shape[0]
    intersection = np.minimum(ha[:, None, :], hb[None, :, :]).sum(axis=2)
    cost = 1.0 - intersection  # (N, N), cost[i, j]
    arange = np.arange(n)
    best_dist = float("inf")
    best_shift = 0
    for shift in range(n):
        aligned = cost[arange, (arange + shift) % n]
        mean_cost = float(aligned.mean())
        if mean_cost < best_dist:
            best_dist = mean_cost
            best_shift = shift
    return float(np.clip(best_dist, 0.0, 1.0)), int(best_shift)


def cyclic_profile_distance(seq_a: np.ndarray, seq_b: np.ndarray,
                             allow_reverse: bool = False):
    """Correlation-based cyclic distance for 1-D curvature profiles.

    ``d = clip((1 - max_corr) / 2, 0, 1)`` over cyclic shifts (and optional
    reversal).  Returns ``(distance, best_corr, best_shift, reversed_flag)``.
    """
    a = np.asarray(seq_a, dtype=float)
    b = np.asarray(seq_b, dtype=float)
    n = min(len(a), len(b))
    a = a[:n]
    b = b[:n]
    a_z = (a - a.mean()) / (a.std() + EPS)
    candidates = [("forward", b)]
    if allow_reverse:
        candidates.append(("reverse", b[::-1]))
    best_corr = -2.0
    best_shift = 0
    best_rev = False
    best_b = b
    for rev_flag, bb in candidates:
        b_z = (bb - bb.mean()) / (bb.std() + EPS)
        for shift in range(n):
            shifted = np.roll(b_z, shift)
            corr = float(np.mean(a_z * shifted))
            if corr > best_corr:
                best_corr = corr
                best_shift = shift
                best_rev = rev_flag == "reverse"
                best_b = bb
    dist = float(np.clip((1.0 - best_corr) / 2.0, 0.0, 1.0))
    return dist, float(best_corr), int(best_shift), bool(best_rev)


# ---------------------------------------------------------------------------
# Image-level contour extraction and mask utilities
# ---------------------------------------------------------------------------

def polygon_mask(image_shape, polygon) -> np.ndarray:
    """Rasterize a polygon into a boolean mask via Pillow."""
    h, w = image_shape[:2]
    mask_img = Image.new("L", (w, h), 0)
    draw = ImageDraw.Draw(mask_img)
    poly = [(float(x), float(y)) for x, y in np.asarray(polygon, dtype=float)]
    draw.polygon(poly, fill=255)
    return np.asarray(mask_img) > 0


def mask_iou(mask_a: np.ndarray, mask_b: np.ndarray) -> float:
    a = mask_a.astype(bool)
    b = mask_b.astype(bool)
    inter = float(np.logical_and(a, b).sum())
    union = float(np.logical_or(a, b).sum())
    return inter / union if union > 0 else 0.0


def otsu_threshold(gray: np.ndarray) -> float:
    """Otsu's method for a uint8/float grayscale image."""
    arr = np.asarray(gray, dtype=float)
    hist, edges = np.histogram(arr, bins=256, range=(0, 256))
    centers = (edges[:-1] + edges[1:]) / 2.0
    total = arr.size
    weight_bg = np.cumsum(hist)
    weight_fg = total - np.cumsum(hist)
    mean_bg = np.cumsum(hist * centers) / np.maximum(weight_bg, 1)
    mean_fg = (np.cumsum(hist * centers)[-1] - np.cumsum(hist * centers)) / np.maximum(weight_fg, 1)
    between = weight_bg[:-1] * weight_fg[:-1] * (mean_bg[:-1] - mean_fg[:-1]) ** 2
    idx = int(np.argmax(between))
    return float(centers[idx])


def trace_outer_contour(mask: np.ndarray) -> np.ndarray:
    """Trace the outer boundary of the largest foreground blob.

    Moore-neighbor boundary tracing.  Returns ordered ``(x, y)`` points
    (image coordinates) or an empty array when no blob exists.
    """
    m = np.asarray(mask, dtype=bool)
    if not m.any():
        return np.empty((0, 2), dtype=float)
    ys, xs = np.where(m)
    top_row = int(ys.min())
    row_xs = xs[ys == top_row]
    start_x = int(row_xs.min())
    start = (top_row, start_x)  # (row=y, col=x)

    h, w = m.shape
    # 8-neighborhood offsets clockwise starting from west of the current pixel.
    neighbors = [(-1, -1), (-1, 0), (-1, 1), (0, 1), (1, 1), (1, 0), (1, -1), (0, -1)]

    def is_fg(r, c):
        return 0 <= r < h and 0 <= c < w and m[r, c]

    boundary = [start]
    current = start
    # Previous boundary pixel (used to start neighbor search behind).
    prev = (start[0], start[1] - 1)
    max_steps = int(m.sum() * 4 + 64)
    steps = 0
    while steps < max_steps:
        steps += 1
        # Find index of prev in neighbor list relative to current.
        pr, pc = prev
        try:
            start_idx = neighbors.index((pr - current[0], pc - current[1]))
        except ValueError:
            start_idx = 7
        found = None
        for k in range(1, 9):
            dr, dc = neighbors[(start_idx + k) % 8]
            nr, nc = current[0] + dr, current[1] + dc
            if is_fg(nr, nc):
                found = (nr, nc)
                break
        if found is None:
            break
        prev = current
        current = found
        if current == start:
            break
        boundary.append(current)
    pts = np.array([(c, r) for (r, c) in boundary], dtype=float)
    return pts


def extract_image_contour(gray: np.ndarray):
    """Segment the fragment from its grayscale image and trace the contour.

    Returns ``(points_xy, iou_with_annotation_unavailable)``; callers compare
    against the annotation polygon mask themselves.  Never raises for an
    empty segmentation.
    """
    arr = np.asarray(gray)
    if arr.ndim == 3:  # defensive: convert RGB-ish to gray
        arr = arr[..., :3].mean(axis=2)
    if arr.dtype != np.uint8:
        arr = np.clip(arr, 0, 255).astype(np.uint8)
    threshold = otsu_threshold(arr)
    mask = arr > threshold
    # Keep the largest connected component via a simple flood fill on a
    # downsampled-free label pass (data sizes are small).
    labels = _largest_component_mask(mask)
    if labels is None or not labels.any():
        return np.empty((0, 2), dtype=float), threshold
    pts = trace_outer_contour(labels)
    return pts, threshold


def _largest_component_mask(mask: np.ndarray) -> np.ndarray | None:
    """Label 4-connected components with iterative BFS and keep largest."""
    m = np.asarray(mask, dtype=bool)
    h, w = m.shape
    visited = np.zeros_like(m, dtype=bool)
    best = None
    best_size = 0
    for sr in range(h):
        for sc in range(w):
            if not m[sr, sc] or visited[sr, sc]:
                continue
            stack = [(sr, sc)]
            visited[sr, sc] = True
            comp = []
            while stack:
                r, c = stack.pop()
                comp.append((r, c))
                for dr, dc in ((1, 0), (-1, 0), (0, 1), (0, -1)):
                    nr, nc = r + dr, c + dc
                    if 0 <= nr < h and 0 <= nc < w and m[nr, nc] and not visited[nr, nc]:
                        visited[nr, nc] = True
                        stack.append((nr, nc))
            if len(comp) > best_size:
                best_size = len(comp)
                best = comp
    if best is None:
        return None
    out = np.zeros_like(m, dtype=bool)
    for r, c in best:
        out[r, c] = True
    return out
