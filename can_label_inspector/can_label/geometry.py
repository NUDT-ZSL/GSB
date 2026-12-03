"""Curve math, quadratic baseline fitting and quadrilateral warping.

All coordinates are image coordinates (x right, y down).  The "up" normal of a
horizontal left-to-right tangent T=(1,0) is ``(0,-1)`` (visually above the
baseline), which is ``up = (T.y, -T.x)``.
"""
from __future__ import annotations

import numpy as np

EPS = 1e-9


def quad_bezier(p0, p1, p2, t):
    p0 = np.asarray(p0, dtype=float)
    p1 = np.asarray(p1, dtype=float)
    p2 = np.asarray(p2, dtype=float)
    t = np.asarray(t, dtype=float)[..., None]
    return (1 - t) ** 2 * p0 + 2 * (1 - t) * t * p1 + t ** 2 * p2


def quad_bezier_tangent(p0, p1, p2, t):
    p0 = np.asarray(p0, dtype=float)
    p1 = np.asarray(p1, dtype=float)
    p2 = np.asarray(p2, dtype=float)
    t = np.asarray(t, dtype=float)[..., None]
    return 2 * (1 - t) * (p1 - p0) + 2 * t * (p2 - p1)


def normalize_vecs(v):
    n = np.linalg.norm(v, axis=-1, keepdims=True)
    return v / np.maximum(n, EPS)


class Curve:
    """Arc-length parameterized curve made of one or more quadratic segments."""

    def __init__(self, segments, sample_step: float = 1.0):
        self.segments = [np.asarray(s, dtype=float).reshape(3, 2) for s in segments]
        points = []
        tangents = []
        for seg_index, (p0, p1, p2) in enumerate(self.segments):
            control_len = np.linalg.norm(p1 - p0) + np.linalg.norm(p2 - p1)
            count = max(16, int(np.ceil(control_len / sample_step)) + 1)
            ts = np.linspace(0.0, 1.0, count)
            pts = quad_bezier(p0, p1, p2, ts)
            tan = normalize_vecs(quad_bezier_tangent(p0, p1, p2, ts))
            if seg_index > 0:
                pts = pts[1:]
                tan = tan[1:]
            points.append(pts)
            tangents.append(tan)
        self.pts = np.vstack(points)
        self.tangents = np.vstack(tangents)
        step_lengths = np.linalg.norm(np.diff(self.pts, axis=0), axis=1)
        self.cum = np.concatenate([[0.0], np.cumsum(step_lengths)])
        self.length = float(self.cum[-1])

    def frame_at_arc(self, s):
        """Return point P, unit tangent T and visual-up normal U at arc s."""
        scalar = np.isscalar(s) or isinstance(s, (int, float, np.floating))
        s_arr = np.atleast_1d(np.asarray(s, dtype=float))
        sx = np.clip(s_arr, 0.0, self.length)
        px = np.interp(sx, self.cum, self.pts[:, 0])
        py = np.interp(sx, self.cum, self.pts[:, 1])
        tx = np.interp(sx, self.cum, self.tangents[:, 0])
        ty = np.interp(sx, self.cum, self.tangents[:, 1])
        t = normalize_vecs(np.stack([tx, ty], axis=1))
        p = np.stack([px, py], axis=1)
        up = np.stack([t[:, 1], -t[:, 0]], axis=1)
        if scalar:
            return p[0], t[0], up[0]
        return p, t, up

    def nearest(self, points, chunk: int = 8192):
        """Nearest sampled curve point for each query point.

        Returns arc coordinate ``s``, signed normal distance ``d`` (positive
        along the visual-up normal), and the sample index.
        """
        query = np.asarray(points, dtype=float).reshape(-1, 2)
        s_out = np.empty(len(query), dtype=float)
        d_out = np.empty(len(query), dtype=float)
        idx_out = np.empty(len(query), dtype=np.int64)
        for start in range(0, len(query), chunk):
            block = query[start : start + chunk]
            delta = block[:, None, :] - self.pts[None, :, :]
            dist2 = np.sum(delta * delta, axis=2)
            idx = np.argmin(dist2, axis=1)
            idx_out[start : start + len(block)] = idx
            s_out[start : start + len(block)] = self.cum[idx]
            closest = self.pts[idx]
            tan = self.tangents[idx]
            up = np.stack([tan[:, 1], -tan[:, 0]], axis=1)
            d_out[start : start + len(block)] = np.sum((block - closest) * up, axis=1)
        return s_out, d_out, idx_out

    def sample_arcs(self, count: int):
        arcs = np.linspace(0.0, self.length, count)
        p, _, _ = self.frame_at_arc(arcs)
        return arcs, p


def fit_quadratic(points):
    """Least-squares fit y = a*x^2 + b*x + c to 2D points.

    Returns a dict with coefficients, x range, residual stats and a ready
    ``Curve`` whose single quadratic Bezier reproduces the parabola.
    """
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    x = pts[:, 0]
    y = pts[:, 1]
    x0 = float(np.min(x))
    x1 = float(np.max(x))
    if x1 - x0 < 1e-6 or len(pts) < 2:
        ymean = float(np.mean(y)) if len(y) else 0.0
        a = b = 0.0
        c = ymean
        x0 = float(x[0]) - 1.0 if len(x) else 0.0
        x1 = float(x[0]) + 1.0 if len(x) else 1.0
    else:
        design = np.stack([x * x, x, np.ones_like(x)], axis=1)
        coeff, *_ = np.linalg.lstsq(design, y, rcond=None)
        a, b, c = (float(v) for v in coeff)

    def parabola(xx):
        return a * xx * xx + b * xx + c

    length_x = x1 - x0
    curve, control = curve_from_parabola(a, b, c, x0, x1)
    resid = y - parabola(x)
    rms = float(np.sqrt(np.mean(resid * resid))) if len(resid) else 0.0
    max_res = float(np.max(np.abs(resid))) if len(resid) else 0.0
    return {
        "coeffs": [a, b, c],
        "x_range": [x0, x1],
        "control_points": control,
        "curve": curve,
        "residual_rms": rms,
        "residual_max": max_res,
    }


def fit_quadratic_robust(points, iterations=4, huber_k=1.6):
    """Huber-IRLS quadratic fit; downweights detached fragments/outliers."""
    pts = np.asarray(points, dtype=float).reshape(-1, 2)
    x = pts[:, 0]
    y = pts[:, 1]
    x0 = float(np.min(x))
    x1 = float(np.max(x))
    design = np.stack([x * x, x, np.ones_like(x)], axis=1)
    weights = np.ones(len(x))
    coeff = np.linalg.lstsq(design, y, rcond=None)[0]
    for _ in range(iterations):
        residual = y - design @ coeff
        scale = max(1.0, float(np.median(np.abs(residual - np.median(residual))) * 1.4826))
        normalized = np.abs(residual) / scale
        weights = np.where(normalized <= huber_k, 1.0, huber_k / np.maximum(normalized, 1e-9))
        weighted_design = design * weights[:, None]
        coeff = np.linalg.lstsq(weighted_design, y * weights, rcond=None)[0]
    a, b, c = (float(v) for v in coeff)
    curve, control = curve_from_parabola(a, b, c, x0, x1)
    resid = y - (a * x * x + b * x + c)
    inlier = weights >= 0.5
    weighted_rms = float(np.sqrt(
        np.sum(weights * resid * resid) / max(1e-9, np.sum(weights))))
    inlier_max = float(np.max(np.abs(resid[inlier]))) if np.any(inlier) \
        else float(np.max(np.abs(resid)))
    return {
        "coeffs": [a, b, c],
        "x_range": [x0, x1],
        "control_points": control,
        "curve": curve,
        "residual_rms": weighted_rms,
        "residual_max": inlier_max,
        "plain_residual_rms": float(np.sqrt(np.mean(resid * resid))),
        "robust_weights": [round(float(w), 3) for w in weights],
    }


def curve_from_parabola(a, b, c, x0, x1):
    """Build a quadratic-Bezier Curve reproducing y=a*x^2+b*x+c on [x0,x1]."""

    def parabola(xx):
        return a * xx * xx + b * xx + c

    length_x = x1 - x0
    p0 = np.array([x0, parabola(x0)])
    p2 = np.array([x1, parabola(x1)])
    p1x = (x0 + x1) / 2.0
    p1y = parabola(x0) + a * x0 * length_x + 0.5 * b * length_x
    p1 = np.array([p1x, p1y])
    curve = Curve([[p0, p1, p2]])
    control = [[float(p0[0]), float(p0[1])],
               [float(p1[0]), float(p1[1])],
               [float(p2[0]), float(p2[1])]]
    return curve, control


def bilinear_point(u, v, quad):
    """Map normalized (u,v) with u along TL->TR and v along TL->BL."""
    q = np.asarray(quad, dtype=float).reshape(4, 2)
    q00, q10, q11, q01 = q[0], q[1], q[2], q[3]
    u = np.asarray(u, dtype=float)[..., None]
    v = np.asarray(v, dtype=float)[..., None]
    return (
        (1 - u) * (1 - v) * q00
        + u * (1 - v) * q10
        + u * v * q11
        + (1 - u) * v * q01
    )


def warp_patch_to_quad(patch, quad, canvas_shape):
    """Warp a float coverage patch into a canvas-sized array via a quad.

    ``quad`` order is [TL, TR, BR, BL] corresponding to patch corners
    (0,0), (W-1,0), (W-1,H-1), (0,H-1).  Uses vectorized Newton inversion of
    the bilinear map and bilinear patch sampling.  Returns a float array of
    ``canvas_shape`` with sampled coverage (zero outside the quad).
    """
    patch = np.asarray(patch, dtype=float)
    height_p, width_p = patch.shape[:2]
    canvas_h, canvas_w = canvas_shape[:2]
    q = np.asarray(quad, dtype=float).reshape(4, 2)
    xmin = max(0, int(np.floor(q[:, 0].min())) - 1)
    xmax = min(canvas_w - 1, int(np.ceil(q[:, 0].max())) + 1)
    ymin = max(0, int(np.floor(q[:, 1].min())) - 1)
    ymax = min(canvas_h - 1, int(np.ceil(q[:, 1].max())) + 1)
    if xmax < xmin or ymax < ymin:
        return np.zeros((canvas_h, canvas_w), dtype=float)
    xs, ys = np.meshgrid(np.arange(xmin, xmax + 1), np.arange(ymin, ymax + 1))
    target = np.stack([xs.ravel(), ys.ravel()], axis=1).astype(float)
    count = len(target)

    u = np.full(count, 0.5)
    v = np.full(count, 0.5)
    for _ in range(7):
        point = bilinear_point(u, v, q)
        dpu = (1 - v)[:, None] * (q[1] - q[0]) + v[:, None] * (q[2] - q[3])
        dpv = (1 - u)[:, None] * (q[3] - q[0]) + u[:, None] * (q[2] - q[1])
        jac = np.stack([dpu, dpv], axis=2) + 1e-7 * np.eye(2)
        delta = np.linalg.solve(jac, (target - point)[..., None])[:, :, 0]
        u = np.clip(u + delta[:, 0], -0.5, 1.5)
        v = np.clip(v + delta[:, 1], -0.5, 1.5)

    inside = (u >= -0.03) & (u <= 1.03) & (v >= -0.03) & (v <= 1.03)
    u = np.clip(u, 0.0, 1.0)
    v = np.clip(v, 0.0, 1.0)
    px = u * (width_p - 1)
    py = v * (height_p - 1)
    x0 = np.clip(np.floor(px).astype(np.int64), 0, width_p - 1)
    y0 = np.clip(np.floor(py).astype(np.int64), 0, height_p - 1)
    x1 = np.clip(x0 + 1, 0, width_p - 1)
    y1 = np.clip(y0 + 1, 0, height_p - 1)
    fx = (px - x0).reshape(-1)
    fy = (py - y0).reshape(-1)
    values = (
        patch[y0, x0] * (1 - fx) * (1 - fy)
        + patch[y0, x1] * fx * (1 - fy)
        + patch[y1, x0] * (1 - fx) * fy
        + patch[y1, x1] * fx * fy
    )
    values = np.where(inside, values, 0.0)
    out = np.zeros((canvas_h, canvas_w), dtype=float)
    out[ys.ravel(), xs.ravel()] = values
    return out


def map_patch_rect_to_quad(rect, quad, patch_width, patch_height):
    """Map a patch pixel rect (x0,y0,x1,y1) through the same bilinear quad."""
    x0, y0, x1, y1 = rect
    corners = np.array([
        [x0 / max(1, patch_width - 1), y0 / max(1, patch_height - 1)],
        [x1 / max(1, patch_width - 1), y0 / max(1, patch_height - 1)],
        [x1 / max(1, patch_width - 1), y1 / max(1, patch_height - 1)],
        [x0 / max(1, patch_width - 1), y1 / max(1, patch_height - 1)],
    ])
    mapped = []
    for u, v in corners:
        mapped.append(bilinear_point(float(u), float(v), quad))
    return np.asarray(mapped, dtype=float)


def quad_center(quad):
    return np.asarray(quad, dtype=float).reshape(4, 2).mean(axis=0)


def quad_bbox(quad):
    q = np.asarray(quad, dtype=float).reshape(4, 2)
    return [float(q[:, 0].min()), float(q[:, 1].min()),
            float(q[:, 0].max()), float(q[:, 1].max())]


def quad_width_height(quad):
    q = np.asarray(quad, dtype=float).reshape(4, 2)
    top_width = float(np.linalg.norm(q[1] - q[0]))
    bottom_width = float(np.linalg.norm(q[2] - q[3]))
    left_height = float(np.linalg.norm(q[3] - q[0]))
    right_height = float(np.linalg.norm(q[2] - q[1]))
    return 0.5 * (top_width + bottom_width), 0.5 * (left_height + right_height)
