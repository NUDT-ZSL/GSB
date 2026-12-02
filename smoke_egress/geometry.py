"""Patch geometry, form-factor matrix and analytic view-factor references.

Conventions
-----------
A patch is an axis-aligned rectangle (all corridor surfaces / fixtures in this
scene have edges parallel to the world axes) described by center ``c``, front
normal ``n`` and a right-handed in-plane frame ``(u, v)`` with ``u x v = n``
and half extents ``half_u`` / ``half_v``.  Area ``A = 4*half_u*half_v``.

The form factor ``F[i, j]`` is the fraction of power leaving patch ``i`` that
directly reaches patch ``j`` (``i -> j``).  Reciprocity is ``A_i F[i,j] =
A_j F[j,i]`` and a closed enclosure has row sums ``sum_j F[i,j] = 1``.

Accurate shared-edge pairs (the kernel is singular on common edges) are
evaluated by Gauss-Legendre quadrature over the SOURCE patch only, while the
integral over the target rectangle is evaluated by an exact closed form
(differential area -> rectangle, derived with the 2-D divergence theorem).
Viewpoint differential couplings use clipped high-order GL over the target.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

import numpy as np


# ---------------------------------------------------------------------------
# Patch data model
# ---------------------------------------------------------------------------


@dataclass
class Patch:
    patch_id: str
    role: str                       # floor | ceiling | wall | opening | light
    center: tuple[float, float, float]
    normal: tuple[float, float, float]
    u: tuple[float, float, float]
    half_u: float
    half_v: float
    reflectance: float = 0.0
    emission: float = 0.0           # Lambertian luminous exitance [lm/m^2]
    zone: str = ""
    light_id: str | None = None
    analytic_pair: dict[str, Any] | None = None

    @property
    def area(self) -> float:
        return 4.0 * self.half_u * self.half_v

    def center_arr(self) -> np.ndarray:
        return np.asarray(self.center, dtype=float)

    def normal_arr(self) -> np.ndarray:
        return np.asarray(self.normal, dtype=float)

    def u_arr(self) -> np.ndarray:
        return np.asarray(self.u, dtype=float)

    def v_arr(self) -> np.ndarray:
        v = np.cross(self.normal_arr(), self.u_arr())
        return v / np.linalg.norm(v)

    def corners(self) -> np.ndarray:
        c = self.center_arr()
        u = self.u_arr() * self.half_u
        v = self.v_arr() * self.half_v
        return np.array([
            c - u - v, c + u - v, c + u + v, c - u + v,
        ])

    def to_dict(self) -> dict[str, Any]:
        return {
            "patch_id": self.patch_id,
            "role": self.role,
            "zone": self.zone,
            "center": [float(x) for x in self.center],
            "normal": [float(x) for x in self.normal],
            "u": [float(x) for x in self.u],
            "v": [float(x) for x in self.v_arr()],
            "half_u": float(self.half_u),
            "half_v": float(self.half_v),
            "area": float(self.area),
            "reflectance": float(self.reflectance),
            "emission": float(self.emission),
            "light_id": self.light_id,
            "analytic_pair": self.analytic_pair,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Patch":
        normal = np.asarray(data["normal"], dtype=float)
        u = np.asarray(data["u"], dtype=float)
        u = u - normal * float(u @ normal)
        u /= np.linalg.norm(u)
        return cls(
            patch_id=str(data["patch_id"]),
            role=str(data["role"]),
            center=tuple(float(x) for x in data["center"]),  # type: ignore[arg-type]
            normal=tuple(float(x) for x in normal),  # type: ignore[arg-type]
            u=tuple(float(x) for x in u),  # type: ignore[arg-type]
            half_u=float(data["half_u"]),
            half_v=float(data["half_v"]),
            reflectance=float(data.get("reflectance", 0.0)),
            emission=float(data.get("emission", 0.0)),
            zone=str(data.get("zone", "")),
            light_id=data.get("light_id"),
            analytic_pair=data.get("analytic_pair"),
        )


def make_patch(patch_id: str, role: str, center: Sequence[float],
               normal: Sequence[float], axis_u: Sequence[float],
               half_u: float, half_v: float, *,
               reflectance: float = 0.0, emission: float = 0.0,
               zone: str = "", light_id: str | None = None,
               analytic_pair: dict[str, Any] | None = None) -> Patch:
    """Construct a patch with an orthonormal right-handed frame (u x v = n)."""
    n = np.asarray(normal, dtype=float)
    n /= np.linalg.norm(n)
    u = np.asarray(axis_u, dtype=float)
    u = u - n * float(u @ n)
    if np.linalg.norm(u) < 1e-12:
        raise ValueError(f"patch {patch_id}: axis_u is parallel to normal")
    u /= np.linalg.norm(u)
    v = np.cross(n, u)
    v /= np.linalg.norm(v)
    return Patch(
        patch_id=patch_id, role=role,
        center=tuple(float(x) for x in center),  # type: ignore[arg-type]
        normal=tuple(float(x) for x in n),  # type: ignore[arg-type]
        u=tuple(float(x) for x in u),  # type: ignore[arg-type]
        half_u=float(half_u), half_v=float(half_v),
        reflectance=float(reflectance), emission=float(emission),
        zone=zone, light_id=light_id, analytic_pair=analytic_pair,
    )


def patch_arrays(patches: Sequence[Patch]) -> dict[str, np.ndarray]:
    return {
        "ids": np.array([p.patch_id for p in patches]),
        "roles": np.array([p.role for p in patches]),
        "centers": np.array([p.center for p in patches], dtype=float),
        "normals": np.array([p.normal for p in patches], dtype=float),
        "us": np.array([p.u_arr() for p in patches], dtype=float),
        "vs": np.array([p.v_arr() for p in patches], dtype=float),
        "half_u": np.array([p.half_u for p in patches], dtype=float),
        "half_v": np.array([p.half_v for p in patches], dtype=float),
        "areas": np.array([p.area for p in patches], dtype=float),
        "rho": np.array([p.reflectance for p in patches], dtype=float),
        "emission": np.array([p.emission for p in patches], dtype=float),
    }


# ---------------------------------------------------------------------------
# Quadrature
# ---------------------------------------------------------------------------


def gl_nodes01(order: int) -> tuple[np.ndarray, np.ndarray]:
    """Gauss-Legendre nodes/weights mapped from [-1,1] to [0,1]; weights sum 1."""
    if order < 1:
        raise ValueError("quadrature order must be >= 1")
    nodes, weights = np.polynomial.legendre.leggauss(int(order))
    return (nodes + 1.0) / 2.0, weights / 2.0


def patch_node_samples(patch: Patch, order: int) -> tuple[np.ndarray, np.ndarray]:
    """Return 2-D GL sample points (o*o,3) and normalized area weights (o*o,).

    The weights are normalized tensor-product weights summing to 1; the area
    quadrature is ``integral = A * sum(alpha * f)``.
    """
    nodes, weights = gl_nodes01(order)
    su = 2.0 * nodes - 1.0  # mapped to [-1, 1] for the half-extent parametrization
    alpha_axis = weights
    points = np.empty((order * order, 3), dtype=float)
    alpha = np.empty(order * order, dtype=float)
    c = patch.center_arr()
    u = patch.u_arr() * patch.half_u
    v = patch.v_arr() * patch.half_v
    k = 0
    for iu in range(order):
        for iv in range(order):
            points[k] = c + u * su[iu] + v * su[iv]
            alpha[k] = alpha_axis[iu] * alpha_axis[iv]
            k += 1
    return points, alpha


# ---------------------------------------------------------------------------
# Exact differential-area -> rectangle view factor (closed form)
# ---------------------------------------------------------------------------


def diff_view_rect(points: np.ndarray, normal: np.ndarray,
                   target: Patch) -> np.ndarray | float:
    """Signed differential view factor from point(s) with normal to a rectangle.

    Evaluates the exact integral of the cosine kernel over the target rectangle
    (no quadrature over the target).  The cosine at the differential element is
    NOT clipped here; callers gate orientation or use
    :func:`diff_view_point_to_patch` for clipped evaluation.

    Derivation: with ``P`` the differential point and the target frame
    ``(e1,e2,nR)``, set ``w=P-C``, ``h=w.nR`` (constant target-plane distance),
    shift coordinates ``u=s-w.e1``, ``v=t-w.e2`` so that ``r^2=u^2+v^2+h^2``
    and the numerator ``n.(Q-P) = -c h + a u + b v`` with ``c=n.nR``,
    ``a=n.e1``, ``b=n.e2``.  The three resulting integrals over the rectangle
    have elementary antiderivatives; the constant term uses the 2-D divergence
    theorem ``div((u,v)/D) = 2 h^2 / D^2``.
    """
    pts = np.asarray(points, dtype=float)
    single = pts.ndim == 1
    if single:
        pts = pts[None, :]
    n = np.asarray(normal, dtype=float)
    n = n / np.linalg.norm(n)

    ctr = target.center_arr()
    n_r = target.normal_arr()
    e1 = target.u_arr()
    e2 = target.v_arr()

    rel = pts - ctr
    h = rel @ n_r
    p = rel @ e1
    q = rel @ e2

    c = float(n @ n_r)
    a = float(n @ e1)
    b = float(n @ e2)

    u0 = -target.half_u - p
    u1 = target.half_u - p
    v0 = -target.half_v - q
    v1 = target.half_v - q
    h2 = h * h

    with np.errstate(divide="ignore", invalid="ignore"):
        ku0 = np.sqrt(u0 * u0 + h2)
        ku1 = np.sqrt(u1 * u1 + h2)
        kv0 = np.sqrt(v0 * v0 + h2)
        kv1 = np.sqrt(v1 * v1 + h2)

        edge_u1 = (u1 / ku1) * (np.arctan(v1 / ku1) - np.arctan(v0 / ku1))
        edge_u0 = (u0 / ku0) * (np.arctan(v1 / ku0) - np.arctan(v0 / ku0))
        edge_v1 = (v1 / kv1) * (np.arctan(u1 / kv1) - np.arctan(u0 / kv1))
        edge_v0 = (v0 / kv0) * (np.arctan(u1 / kv0) - np.arctan(u0 / kv0))
        t0 = (edge_u1 - edge_u0 + edge_v1 - edge_v0) / (2.0 * h2)

        fu_u0_v0 = np.arctan(v0 / ku0) / ku0
        fu_u0_v1 = np.arctan(v1 / ku0) / ku0
        fu_u1_v0 = np.arctan(v0 / ku1) / ku1
        fu_u1_v1 = np.arctan(v1 / ku1) / ku1
        t_u = 0.5 * ((fu_u0_v1 - fu_u0_v0) - (fu_u1_v1 - fu_u1_v0))

        fv_v0_u0 = np.arctan(u0 / kv0) / kv0
        fv_v0_u1 = np.arctan(u1 / kv0) / kv0
        fv_v1_u0 = np.arctan(u0 / kv1) / kv1
        fv_v1_u1 = np.arctan(u1 / kv1) / kv1
        t_v = 0.5 * ((fv_v0_u1 - fv_v0_u0) - (fv_v1_u1 - fv_v1_u0))

        integral = (-c * h) * t0 + a * t_u + b * t_v
        f_d = (h / math.pi) * integral
        f_d = np.nan_to_num(f_d, nan=0.0, posinf=0.0, neginf=0.0)
    if single:
        return float(f_d[0])
    return f_d


def diff_view_point_to_patch(point: Sequence[float], normal: Sequence[float],
                             target: Patch, order: int = 16) -> float:
    """Clipped differential view factor from a point sensor to a patch.

    Uses high-order GL over the target with both cosine factors clipped at
    zero (back-facing contributions rejected), which is robust for arbitrary
    sensor orientation / height.
    """
    p = np.asarray(point, dtype=float)
    n = np.asarray(normal, dtype=float)
    n /= np.linalg.norm(n)
    qpts, alpha = patch_node_samples(target, order)
    delta = qpts - p[None, :]
    dist = np.linalg.norm(delta, axis=1)
    dirs = delta / dist[:, None]
    cos_p = np.clip(dirs @ n, 0.0, None)
    cos_t = np.clip(-(dirs @ target.normal_arr()), 0.0, None)
    kernel = cos_p * cos_t / (math.pi * dist * dist)
    return float(target.area * np.sum(alpha * kernel))


def clipped_diff_batch(points: np.ndarray, normal: np.ndarray, target: Patch,
                       order: int = 16) -> np.ndarray:
    """Vectorized clipped differential view factor for many source points."""
    pts = np.asarray(points, dtype=float)
    if pts.ndim == 1:
        pts = pts[None, :]
    n = np.asarray(normal, dtype=float)
    n = n / np.linalg.norm(n)
    qpts, qalpha = patch_node_samples(target, order)
    delta = qpts[None, :, :] - pts[:, None, :]
    dist = np.linalg.norm(delta, axis=-1)
    dirs = delta / dist[..., None]
    cos_p = np.clip(dirs @ n, 0.0, None)
    cos_t = np.clip(-(dirs @ target.normal_arr()), 0.0, None)
    kernel = cos_p * cos_t / (math.pi * dist * dist)
    return target.area * np.sum(kernel * qalpha[None, :], axis=1)


def view_factor_from_samples(source: Patch, target: Patch,
                             pts: np.ndarray, alpha: np.ndarray,
                             order: int = 12) -> float:
    """Area-to-area ``F[source -> target]`` from precomputed source GL samples.

    One-sided GL over the source patch with the exact target inner integral.
    Source nodes whose orientation is not front-facing (target plane behind
    the source normal, or the target crosses the source cosine horizon) use a
    vectorized clipped double-GL fallback.
    """
    f_exact = diff_view_rect(pts, source.normal_arr(), target)

    c_t = target.center_arr()
    n_t = target.normal_arr()
    h_plane = (pts - c_t) @ n_t

    corners_t = target.corners()
    corner_cos = (corners_t[None, :, :] - pts[:, None, :]) @ source.normal_arr()
    min_corner_cos = corner_cos.min(axis=1)

    exact_ok = (h_plane > 1e-9) & (min_corner_cos >= -1e-7)
    values = np.where(exact_ok, f_exact, 0.0)

    bad = np.where(~exact_ok)[0]
    if bad.size:
        values[bad] = clipped_diff_batch(
            pts[bad], source.normal_arr(), target, order=max(16, order))
    return float(np.sum(alpha * values))


def view_factor_patch_pair(source: Patch, target: Patch,
                           order: int = 12) -> float:
    """Area-to-area view factor ``F[source -> target]``."""
    pts, alpha = patch_node_samples(source, order)
    return view_factor_from_samples(source, target, pts, alpha, order)


def visible_double_view_factor(source: Patch, target: Patch,
                                boxes: Sequence["Box"], order: int = 12) -> float:
    """View factor with per-node-pair line-of-sight occlusion against the
    corridor volume union.  Used for pairs across the non-convex bend whose
    straight paths leave the corridor air volume (these pairs are far apart,
    so moderate GL order is accurate for the smooth kernel)."""
    pts_a, alpha_a = patch_node_samples(source, order)
    pts_b, alpha_b = patch_node_samples(target, order)
    qa = pts_a.shape[0]
    qb = pts_b.shape[0]
    delta = pts_b[None, :, :] - pts_a[:, None, :]
    dist = np.linalg.norm(delta, axis=-1)
    dirs = delta / dist[..., None]
    cos_a = np.clip(dirs @ source.normal_arr(), 0.0, None)
    cos_b = np.clip(-(dirs @ target.normal_arr()), 0.0, None)
    kernel = cos_a * cos_b / (math.pi * dist * dist)

    a_flat = np.repeat(pts_a, qb, axis=0)
    b_flat = np.tile(pts_b, (qa, 1))
    visible = segments_inside_union(a_flat, b_flat, boxes).reshape(qa, qb)
    weighted = kernel * visible
    return float(target.area * np.sum(alpha_a[:, None] * alpha_b[None, :] * weighted))


def form_factor_matrix(patches: Sequence[Patch], order: int = 12,
                       progress: bool = False,
                       occlusion_boxes: Sequence["Box"] | None = None
                       ) -> tuple[np.ndarray, list[tuple[int, int]]]:
    """Assemble the full ``N x N`` view-factor matrix (rows = source patch).

    Pairs whose centre segment leaves the corridor volume are re-evaluated
    with the occlusion-masked double quadrature so the non-convex L-bend does
    not leak light across the wall notch.  Returns ``(F, corrected_pairs)``.
    """
    n_patches = len(patches)
    f_matrix = np.zeros((n_patches, n_patches), dtype=float)
    source_samples = [patch_node_samples(patch, order) for patch in patches]
    for i, source in enumerate(patches):
        pts_i, alpha_i = source_samples[i]
        for j, target in enumerate(patches):
            if i == j:
                f_matrix[i, j] = 0.0  # a flat patch cannot see itself
                continue
            f_matrix[i, j] = view_factor_from_samples(
                source, target, pts_i, alpha_i, order)
        if progress and (i + 1) % 10 == 0:
            print(f"  form factors {i + 1}/{n_patches} patches", flush=True)

    corrected: list[tuple[int, int]] = []
    if occlusion_boxes is not None:
        active = np.argwhere(f_matrix > 1e-6)
        if active.size:
            centers = np.array([p.center for p in patches], dtype=float)
            a_pts = centers[active[:, 0]]
            b_pts = centers[active[:, 1]]
            visible_center = segments_inside_union(a_pts, b_pts, occlusion_boxes)
            blocked = active[~visible_center]
            for i, j in blocked:
                f_matrix[int(i), int(j)] = visible_double_view_factor(
                    patches[int(i)], patches[int(j)], occlusion_boxes, order=12)
                corrected.append((int(i), int(j)))
    return f_matrix, corrected
    return f_matrix


def reciprocity_errors(f_matrix: np.ndarray, areas: np.ndarray) -> dict[str, float]:
    """Return reciprocity diagnostics ``A_i F_ij ~ A_j F_ji``."""
    n = f_matrix.shape[0]
    lhs = areas[:, None] * f_matrix
    rhs = areas[None, :] * f_matrix.T
    abs_err = np.abs(lhs - rhs)
    scale = np.maximum(np.abs(lhs), np.abs(rhs))
    rel = np.where(scale > 1e-12, abs_err / np.maximum(scale, 1e-30), 0.0)
    np.fill_diagonal(rel, 0.0)
    significant = scale > 1e-10
    return {
        "max_abs_flux_error": float(abs_err.max()),
        "max_rel_reciprocity_error": float(rel.max()),
        "max_rel_over_significant": float(rel[significant].max()) if significant.any() else 0.0,
        "mean_abs_flux_error": float(abs_err.mean()),
    }


def row_sum_diagnostics(f_matrix: np.ndarray) -> dict[str, Any]:
    rows = f_matrix.sum(axis=1)
    return {
        "row_sums": rows.tolist(),
        "min": float(rows.min()),
        "max": float(rows.max()),
        "mean": float(rows.mean()),
        "max_abs_deviation_from_one": float(np.max(np.abs(rows - 1.0))),
        "rows_below_0_999": int(np.sum(rows < 0.999)),
        "rows_above_1_001": int(np.sum(rows > 1.001)),
    }


# ---------------------------------------------------------------------------
# Analytic closed-form view factors (independent reference values)
# ---------------------------------------------------------------------------


def vf_parallel_opposed(a: float, b: float, c: float) -> float:
    """View factor between two equal, aligned, parallel opposed rectangles.

    ``a``, ``b`` are the full side lengths, ``c`` the separation.
    """
    if c <= 0:
        raise ValueError("separation c must be > 0")
    x = a / c
    y = b / c
    log_arg = (1.0 + x * x) * (1.0 + y * y) / (1.0 + x * x + y * y)
    return (2.0 / (math.pi * x * y)) * (
        math.log(math.sqrt(log_arg))
        + x * math.sqrt(1.0 + y * y) * math.atan(x / math.sqrt(1.0 + y * y))
        + y * math.sqrt(1.0 + x * x) * math.atan(y / math.sqrt(1.0 + x * x))
        - x * math.atan(x)
        - y * math.atan(y)
    )


def vf_perpendicular_shared_edge(a: float, b: float, c: float) -> float:
    """View factor from rectangle 1 to rectangle 2 for two perpendicular
    rectangles sharing a common edge of full length ``c``.

    Rectangle 1 extends ``a`` away from the shared edge; rectangle 2 extends
    ``b``.  The formula is the closed form obtained by exact reduction of the
    four-dimensional cosine integral (see module derivation notes).  It is
    reciprocity consistent: ``a*c*F12 = b*c*F21``.
    """
    if c <= 0 or a <= 0 or b <= 0:
        raise ValueError("a, b, c must be positive")
    A = a / c
    B = b / c
    R = math.hypot(A, B)

    def l_dim(k: float) -> float:
        if k <= 0.0:
            return 0.0
        return 0.5 * k * k * math.log(k) - 0.25 * (k * k + 1.0) * math.log(k * k + 1.0)

    angle_part = (
        A * math.atan(1.0 / A)
        + B * math.atan(1.0 / B)
        - R * math.atan(1.0 / R)
    )
    q_arg = (1.0 + A * A) * (1.0 + B * B) / (1.0 + R * R)
    log_part = 0.5 * math.log(q_arg)
    edge_log_part = l_dim(A) + l_dim(B) - l_dim(R)
    bracket = angle_part + log_part + edge_log_part
    return bracket / (A * math.pi)


# ---------------------------------------------------------------------------
# Corridor volume / visibility (orthogonal L-shaped extrusion)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class Box:
    xmin: float
    xmax: float
    ymin: float
    ymax: float
    zmin: float = 0.0
    zmax: float = 3.0


def segments_inside_union(a: np.ndarray, b: np.ndarray,
                          boxes: Sequence[Box], tol: float = 1e-9) -> np.ndarray:
    """Boolean mask: does every point of each segment lie inside the union of
    axis-aligned boxes?  Uses slab intervals and interval-union coverage of
    the parameter range ``[0, 1]``.  Vectorized over segments (M,3)."""
    a = np.asarray(a, dtype=float)
    b = np.asarray(b, dtype=float)
    if a.ndim == 1:
        a = a[None, :]
        b = b[None, :]
    m = a.shape[0]
    intervals: list[tuple[np.ndarray, np.ndarray]] = []
    for box in boxes:
        lo = np.zeros(m)
        hi = np.ones(m)
        valid = np.ones(m, dtype=bool)
        bounds = ((box.xmin, box.xmax), (box.ymin, box.ymax),
                  (box.zmin, box.zmax))
        for dim, (dmin, dmax) in enumerate(bounds):
            delta = b[:, dim] - a[:, dim]
            parallel = np.abs(delta) < 1e-14
            inside_parallel = (a[:, dim] >= dmin - tol) & (a[:, dim] <= dmax + tol)
            valid &= np.where(parallel, inside_parallel, True)
            denom = np.where(parallel, 1.0, delta)
            t1 = (dmin - a[:, dim]) / denom
            t2 = (dmax - a[:, dim]) / denom
            tl = np.minimum(t1, t2)
            th = np.maximum(t1, t2)
            lo = np.where(parallel, lo, np.maximum(lo, tl))
            hi = np.where(parallel, hi, np.minimum(hi, th))
        ok = valid & (lo <= hi + 1e-12)
        lo_c = np.where(ok, np.clip(lo, 0.0, 1.0), np.inf)
        hi_c = np.where(ok, np.clip(hi, 0.0, 1.0), -np.inf)
        intervals.append((lo_c, hi_c))

    covered = np.zeros(m, dtype=bool)
    for lo, hi in intervals:
        covered |= (lo <= tol) & (hi >= 1.0 - tol)
    for i in range(len(intervals)):
        for j in range(i + 1, len(intervals)):
            l1, h1 = intervals[i]
            l2, h2 = intervals[j]
            covered |= ((l1 <= tol) & (h2 >= 1.0 - tol) & (h1 >= l2 - tol))
            covered |= ((l2 <= tol) & (h1 >= 1.0 - tol) & (h2 >= l1 - tol))
    return covered


def corridor_boxes(lx: float, ly: float, half_width: float,
                   height: float) -> list[Box]:
    """L-shaped corridor as the union of two overlapping axis-aligned bars:
    horizontal bar ``x in [0, lx+h]`` (centerline corner at x=lx) and
    vertical bar ``x in [lx-h, lx+h], y in [-h, ly]``."""
    h = half_width
    return [
        Box(0.0, lx + h, -h, h, 0.0, height),
        Box(lx - h, lx + h, -h, ly, 0.0, height),
    ]
