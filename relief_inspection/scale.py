"""Metric scale factor from reference keypoint distances (robust WLS + IRLS)."""

import numpy as np

from .common import (
    COND_GEOMETRY_THRESHOLD,
    HUBER_C,
    IRLS_ITERS,
    LEVERAGE_FACTOR,
    OUTLIER_ROBUST_WEIGHT,
    SCALE_REL_UNC_THRESHOLD,
    W_COND,
)

LOW_TEXTURE_SIGMA_FACTOR = 0.05
BASE_SIGMA_FACTOR = 0.003


def bilinear_sample(img, u, v):
    x0 = int(np.floor(u))
    y0 = int(np.floor(v))
    x1 = min(x0 + 1, img.shape[1] - 1)
    y1 = min(y0 + 1, img.shape[0] - 1)
    dx = u - x0
    dy = v - y0
    return (
        img[y0, x0] * (1 - dx) * (1 - dy)
        + img[y0, x1] * dx * (1 - dy)
        + img[y1, x0] * (1 - dx) * dy
        + img[y1, x1] * dx * dy
    )


def backproject(u, v, depth_value, intr):
    z = depth_value
    x = (u - intr["cx"]) * z / intr["fx"]
    y = (v - intr["cy"]) * z / intr["fy"]
    return np.array([x, y, z], dtype=np.float64)


def point_sigma(u, v, depth_value, low_texture_mask):
    iu = min(max(int(round(u)), 0), low_texture_mask.shape[1] - 1)
    iv = min(max(int(round(v)), 0), low_texture_mask.shape[0] - 1)
    factor = LOW_TEXTURE_SIGMA_FACTOR if low_texture_mask[iv, iu] else BASE_SIGMA_FACTOR
    return factor * abs(depth_value)


def solve_scale(ref_points, pairs, rel_depth, intr, low_texture_mask):
    """Solve metric scale s so that s * ||q_a - q_b|| ~= D_ab."""
    unscaled = {}
    sigmas = {}
    for pid in sorted(ref_points):
        u, v = ref_points[pid]
        d = float(bilinear_sample(rel_depth, u, v))
        unscaled[pid] = backproject(u, v, d, intr)
        sigmas[pid] = point_sigma(u, v, d, low_texture_mask)

    rows = []
    for pair in sorted(pairs, key=lambda p: (p["pair_id"],)):
        a, b = pair["a"], pair["b"]
        delta = float(np.linalg.norm(unscaled[a] - unscaled[b]))
        var = sigmas[a] ** 2 + sigmas[b] ** 2
        rows.append(
            {
                "pair_id": pair["pair_id"],
                "a": a,
                "b": b,
                "delta": delta,
                "D": float(pair["distance_m"]),
                "w0": 1.0 / max(var, 1e-18),
            }
        )

    weights = np.array([r["w0"] for r in rows], dtype=np.float64)
    deltas = np.array([r["delta"] for r in rows], dtype=np.float64)
    targets = np.array([r["D"] for r in rows], dtype=np.float64)

    robust = np.ones_like(weights)
    s = 0.0
    residuals = np.zeros_like(deltas)
    for _ in range(IRLS_ITERS):
        w = weights * robust
        normal = float(np.sum(w * deltas * deltas))
        s = float(np.sum(w * deltas * targets)) / max(normal, 1e-30)
        residuals = targets - s * deltas
        med = float(np.median(residuals))
        sigma_r = 1.4826 * float(np.median(np.abs(residuals - med))) + 1e-9
        robust = np.where(
            np.abs(residuals) <= HUBER_C * sigma_r,
            1.0,
            HUBER_C * sigma_r / np.maximum(np.abs(residuals), 1e-30),
        )

    w_final = weights * robust
    normal = float(np.sum(w_final * deltas * deltas))
    m = len(rows)
    dof = max(m - 1, 1)
    chi2 = float(np.sum(w_final * residuals * residuals))
    sigma_s = float(np.sqrt((chi2 / dof) / max(normal, 1e-30)))
    rel_unc = sigma_s / max(abs(s), 1e-30)

    leverages = w_final * deltas * deltas / max(normal, 1e-30)
    point_leverage = {pid: 0.0 for pid in sorted(ref_points)}
    point_count = {pid: 0 for pid in sorted(ref_points)}
    for row, lev in zip(rows, leverages):
        for pid in (row["a"], row["b"]):
            point_leverage[pid] += float(lev)
            point_count[pid] += 1
    for pid in point_leverage:
        if point_count[pid]:
            point_leverage[pid] /= point_count[pid]

    lev_threshold = LEVERAGE_FACTOR / max(m, 1)
    flagged_pairs = []
    pair_reports = []
    for row, lev, res, rw in zip(rows, leverages, residuals, robust):
        flags = []
        if rw < OUTLIER_ROBUST_WEIGHT:
            flags.append("outlier")
        if lev > lev_threshold:
            flags.append("high_leverage")
        if flags:
            flagged_pairs.append(row["pair_id"])
        pair_reports.append(
            {
                "pair_id": row["pair_id"],
                "a": row["a"],
                "b": row["b"],
                "unscaled_distance": row["delta"],
                "metric_distance": row["D"],
                "residual": float(res),
                "leverage": float(lev),
                "robust_weight": float(rw),
                "flags": flags,
            }
        )

    mean_point_lev = float(np.mean(list(point_leverage.values()))) if point_leverage else 0.0
    flagged_points = [
        pid
        for pid in sorted(point_leverage)
        if point_leverage[pid] > LEVERAGE_FACTOR * max(mean_point_lev, 1e-30)
    ]

    design = np.sqrt(w_final).reshape(-1, 1) * deltas.reshape(-1, 1)
    design_sv = np.linalg.svd(design, compute_uv=False)
    cond_normal = float(design_sv.max() / max(design_sv.min(), 1e-30)) ** 2
    coords = np.array([unscaled[pid] for pid in sorted(ref_points)], dtype=np.float64)
    cov = np.cov(coords.T)
    sv = np.linalg.svd(cov, compute_uv=False)
    cond_geometry = float(sv.max() / max(sv.min(), 1e-30))

    warnings = []
    if cond_geometry > COND_GEOMETRY_THRESHOLD:
        warnings.append(
            {"code": W_COND, "reason": f"reference geometry condition {cond_geometry:.3e} exceeds {COND_GEOMETRY_THRESHOLD:.1e}"}
        )
    if rel_unc > SCALE_REL_UNC_THRESHOLD:
        warnings.append(
            {"code": W_COND, "reason": f"scale relative uncertainty {rel_unc:.4f} exceeds {SCALE_REL_UNC_THRESHOLD:.4f}"}
        )

    return {
        "factor": s,
        "sigma": sigma_s,
        "rel_uncertainty": rel_unc,
        "cond_normal_equation": cond_normal,
        "cond_reference_geometry": cond_geometry,
        "pairs": pair_reports,
        "point_leverage": point_leverage,
        "flagged_pairs": sorted(flagged_pairs),
        "flagged_points": flagged_points,
        "reference_point_ids": sorted(ref_points),
        "warnings": warnings,
    }
