"""Fracture-edge local geometric consistency validation.

For a candidate fragment pair we align every combination of their annotated
fracture edge segments under arc-length parameterization (normalized, hence
scale invariant), trying both traversal directions and small arc shifts.
For the best alignment we compare:

* normal-angle residuals after estimating the global rotation between the
  two image frames;
* signed curvature trend (correlation + normalized RMSE, sign allowed);
* direction continuity (stable tangent mapping along the whole edge and
  monotonic arc correspondence).

Pairs whose best edge alignment violates the configured tolerances are
rejected and every violated geometric condition is recorded.
"""

from __future__ import annotations

import numpy as np

from .errors import GeomViolation
from .geometry import wrap_angle_diff, circular_mean_angle


def _edge_arrays(edge: dict):
    pts = np.asarray(edge["resampled_points"], dtype=float)
    ang = np.unwrap(np.asarray(edge["tangent_angle"], dtype=float))
    curv = np.asarray(edge["curvature"], dtype=float)
    t_grid = np.linspace(0.0, 1.0, len(pts))
    return pts, t_grid, ang, curv


def _pearson(x: np.ndarray, y: np.ndarray) -> float:
    if len(x) < 3:
        return 0.0
    xc = x - x.mean()
    yc = y - y.mean()
    denom = float(np.sqrt((xc ** 2).sum() * (yc ** 2).sum()))
    if denom < 1e-12:
        return 0.0
    return float((xc * yc).sum() / denom)


def align_and_measure(edge_a: dict, edge_b: dict, fcfg: dict) -> dict:
    """Best arc-length alignment of two edges and its geometric metrics."""
    _, t_grid_a, ang_a_raw, curv_a = _edge_arrays(edge_a)
    _, t_grid_b, ang_b_raw, curv_b = _edge_arrays(edge_b)
    m = len(t_grid_a)
    t_a = t_grid_a

    max_shift = float(fcfg.get("max_shift_fraction", 0.18))
    shift_steps = int(fcfg.get("shift_steps", 13))
    min_overlap = float(fcfg.get("min_overlap", 0.70))
    tol_deg = float(fcfg.get("direction_tol_deg", 22.0))

    shifts = np.linspace(-max_shift, max_shift, shift_steps)
    best = None

    for reverse in (False, True):
        for delta in shifts:
            if reverse:
                u = 1.0 - (t_a + delta)
            else:
                u = t_a + delta
            valid = (u >= 0.0) & (u <= 1.0)
            overlap = float(valid.mean())
            if overlap < min_overlap:
                continue

            ui = u[valid]
            ai_ang = ang_a_raw[valid]
            ai_curv = curv_a[valid]
            ang_b_mapped = np.interp(ui, t_grid_b, ang_b_raw)
            curv_b_mapped = np.interp(ui, t_grid_b, curv_b)

            diff_ang = wrap_angle_diff(ang_b_mapped - ai_ang)
            rotation_offset = circular_mean_angle(diff_ang)
            residual = wrap_angle_diff(diff_ang - rotation_offset)
            normal_rmse = float(np.degrees(np.sqrt((residual ** 2).mean())))

            within_tol = float((np.abs(np.degrees(residual)) <= tol_deg).mean())
            # Monotonic arc correspondence is required for a sane alignment.
            monotonic = bool(np.all(np.diff(ui) * (1 if not reverse else -1) > -1e-9))
            direction_continuity = float(0.75 * within_tol + 0.25 * (1.0 if monotonic else 0.0))

            corr_raw = _pearson(ai_curv, curv_b_mapped)
            if corr_raw >= 0.0:
                curv_sign = 1.0
                curv_corr = corr_raw
            else:
                # Opposite traversal flips signed curvature; allow that.
                curv_sign = -1.0
                curv_corr = -corr_raw
            curv_aligned = curv_sign * curv_b_mapped
            scale_denom = float(ai_curv.std() + curv_aligned.std() + 1e-9)
            curv_rmse_norm = float(np.sqrt(((ai_curv - curv_aligned) ** 2).mean()) / scale_denom)

            cost = (
                normal_rmse / 30.0
                + max(0.0, 1.0 - curv_corr)
                + (1.0 - direction_continuity)
                + (1.0 - overlap)
            )
            candidate = {
                "cost": float(cost),
                "normal_angle_rmse_deg": round(normal_rmse, 4),
                "curvature_corr": round(curv_corr, 4),
                "curvature_rmse_norm": round(curv_rmse_norm, 4),
                "direction_continuity": round(direction_continuity, 4),
                "overlap_fraction": round(overlap, 4),
                "orientation": "reversed" if reverse else "forward",
                "shift_fraction": round(float(delta), 4),
                "rotation_offset_deg": round(float(np.degrees(rotation_offset)), 3),
                "curvature_sign": curv_sign,
                "direction_within_tol": round(within_tol, 4),
            }
            if best is None or candidate["cost"] < best["cost"]:
                best = candidate
    if best is None:
        # Extremely short / weird edges: report a failed alignment.
        best = {
            "cost": 9.9,
            "normal_angle_rmse_deg": 180.0,
            "curvature_corr": -1.0,
            "curvature_rmse_norm": 9.9,
            "direction_continuity": 0.0,
            "overlap_fraction": 0.0,
            "orientation": "unknown",
            "shift_fraction": 0.0,
            "rotation_offset_deg": 0.0,
            "curvature_sign": 1.0,
            "direction_within_tol": 0.0,
        }
    return best


def evaluate_edge_alignment(edge_a: dict, edge_b: dict, fcfg: dict) -> dict:
    """Measure + threshold one edge pair and attach violation records."""
    m = align_and_measure(edge_a, edge_b, fcfg)
    violations = []

    if m["overlap_fraction"] < float(fcfg.get("min_overlap", 0.70)):
        violations.append({
            "code": GeomViolation.ALIGNMENT_OVERLAP_LOW,
            "condition": "aligned arc overlap below minimum",
            "value": m["overlap_fraction"],
            "threshold": float(fcfg.get("min_overlap", 0.70)),
            "message": f"弧长对齐重叠率 {m['overlap_fraction']:.2f} < "
                       f"{fcfg.get('min_overlap', 0.70):.2f}",
        })

    if m["normal_angle_rmse_deg"] > float(fcfg.get("max_normal_rmse_deg", 16.0)):
        violations.append({
            "code": GeomViolation.NORMAL_ANGLE_MISMATCH,
            "condition": "normal angle residual RMS after rotation alignment",
            "value": m["normal_angle_rmse_deg"],
            "threshold": float(fcfg.get("max_normal_rmse_deg", 16.0)),
            "message": f"法向夹角残差 RMS {m['normal_angle_rmse_deg']:.1f}° > "
                       f"{fcfg.get('max_normal_rmse_deg', 16.0):.1f}°",
        })

    if m["curvature_corr"] < float(fcfg.get("min_curvature_corr", 0.70)) or \
            m["curvature_rmse_norm"] > float(fcfg.get("max_curv_rmse_norm", 0.75)):
        violations.append({
            "code": GeomViolation.CURVATURE_TREND_MISMATCH,
            "condition": "curvature profile correlation / normalized RMSE",
            "value": {"corr": m["curvature_corr"], "rmse_norm": m["curvature_rmse_norm"]},
            "threshold": {
                "min_corr": float(fcfg.get("min_curvature_corr", 0.70)),
                "max_rmse_norm": float(fcfg.get("max_curv_rmse_norm", 0.75)),
            },
            "message": f"曲率走势不一致: corr={m['curvature_corr']:.2f} "
                       f"(>= {fcfg.get('min_curvature_corr', 0.70):.2f}), "
                       f"rmse_norm={m['curvature_rmse_norm']:.2f} "
                       f"(<= {fcfg.get('max_curv_rmse_norm', 0.75):.2f})",
        })

    if m["direction_continuity"] < float(fcfg.get("min_direction_continuity", 0.82)):
        violations.append({
            "code": GeomViolation.DIRECTION_DISCONTINUITY,
            "condition": "direction continuity along aligned arc",
            "value": m["direction_continuity"],
            "threshold": float(fcfg.get("min_direction_continuity", 0.82)),
            "message": f"方向连续性 {m['direction_continuity']:.2f} < "
                       f"{fcfg.get('min_direction_continuity', 0.82):.2f}",
        })

    return {
        "passed": len(violations) == 0,
        "edge_a_id": edge_a["edge_id"],
        "edge_b_id": edge_b["edge_id"],
        **m,
        "violations": violations,
    }


def best_pair_alignment(rep_a: dict, rep_b: dict, fcfg: dict) -> dict:
    """Evaluate all edge combinations; return the best edge-pair verdict.

    ``best`` is the lowest-cost alignment.  If any edge combination passes,
    the best passing combination is returned with ``pair_passed=True``.
    """
    edges_a = rep_a.get("edges", [])
    edges_b = rep_b.get("edges", [])
    if not edges_a or not edges_b:
        return {
            "pair_passed": False,
            "has_edges": False,
            "best": None,
            "combinations": 0,
            "violations": [{
                "code": GeomViolation.ALIGNMENT_OVERLAP_LOW,
                "condition": "both fragments need annotated fracture edges",
                "value": 0,
                "threshold": 1,
                "message": "配对双方缺少可用断裂边标注，无法做几何验证",
            }],
        }

    results = []
    for ea in edges_a:
        for eb in edges_b:
            results.append(evaluate_edge_alignment(ea, eb, fcfg))

    passed = [r for r in results if r["passed"]]
    if passed:
        chosen = min(passed, key=lambda r: r["cost"])
        return {
            "pair_passed": True,
            "has_edges": True,
            "best": chosen,
            "combinations": len(results),
            "all_results_summary": [
                {
                    "edge_a": r["edge_a_id"],
                    "edge_b": r["edge_b_id"],
                    "passed": r["passed"],
                    "cost": r["cost"],
                    "normal_angle_rmse_deg": r["normal_angle_rmse_deg"],
                    "curvature_corr": r["curvature_corr"],
                    "direction_continuity": r["direction_continuity"],
                    "violation_codes": [v["code"] for v in r["violations"]],
                }
                for r in results
            ],
            "violations": [],
        }

    chosen = min(results, key=lambda r: r["cost"])
    # Merge violation codes from the chosen best combination.
    return {
        "pair_passed": False,
        "has_edges": True,
        "best": chosen,
        "combinations": len(results),
        "all_results_summary": [
            {
                "edge_a": r["edge_a_id"],
                "edge_b": r["edge_b_id"],
                "passed": r["passed"],
                "cost": r["cost"],
                "normal_angle_rmse_deg": r["normal_angle_rmse_deg"],
                "curvature_corr": r["curvature_corr"],
                "direction_continuity": r["direction_continuity"],
                "violation_codes": [v["code"] for v in r["violations"]],
            }
            for r in results
        ],
        "violations": chosen["violations"],
    }


def edge_curvature_distance(rep_a: dict, rep_b: dict, fcfg: dict) -> float:
    """Coarse fracture-edge shape distance used inside the shape score."""
    outcome = best_pair_alignment(rep_a, rep_b, fcfg)
    best = outcome.get("best")
    if best is None:
        return 1.0
    d_normal = min(best["normal_angle_rmse_deg"] / 25.0, 1.0)
    d_curv = float(np.clip((1.0 - best["curvature_corr"]) / 2.0, 0.0, 1.0))
    d_dir = 1.0 - best["direction_continuity"]
    return float(np.clip(0.45 * d_normal + 0.40 * d_curv + 0.15 * d_dir, 0.0, 1.0))


# ---------------------------------------------------------------------------
# Similarity transform estimation from aligned edge correspondences
# ---------------------------------------------------------------------------

def _correspondence_points(edge_a: dict, edge_b: dict, orientation: str,
                           shift: float):
    """Return matched image-coordinate points ``(pts_a, pts_b)``.

    Uses the same arc parameter mapping as :func:`align_and_measure` for the
    chosen alignment hypothesis.  ``pts_b`` is interpolated on B's resampled
    polyline at the mapped parameters.
    """
    pts_a, t_a, _, _ = _edge_arrays(edge_a)
    pts_b, t_b, _, _ = _edge_arrays(edge_b)
    t = t_a
    if orientation == "reversed":
        u = 1.0 - (t + float(shift))
    else:
        u = t + float(shift)
    valid = (u >= 0.0) & (u <= 1.0)
    if int(valid.sum()) < 8:
        return None
    ui = u[valid]
    pa = pts_a[valid]
    pb_x = np.interp(ui, t_b, pts_b[:, 0])
    pb_y = np.interp(ui, t_b, pts_b[:, 1])
    pb = np.column_stack([pb_x, pb_y])
    return pa, pb


def fit_similarity_transform(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    """Fit ``dst ≈ c R src + t`` (uniform scale + rotation + translation).

    Returns a 3x3 homogeneous affine matrix mapping ``src`` -> ``dst``.
    """
    src = np.asarray(src, dtype=float)
    dst = np.asarray(dst, dtype=float)
    cs = src.mean(axis=0)
    cd = dst.mean(axis=0)
    s0 = src - cs
    d0 = dst - cd
    h = s0.T @ d0
    u, singular, vt = np.linalg.svd(h)
    rotation = vt.T @ u.T
    if np.linalg.det(rotation) < 0.0:
        vt[-1, :] *= -1.0
        rotation = vt.T @ u.T
    denom = float((s0 ** 2).sum())
    # Optimal similarity scale: c = tr(R H) / ||src_centered||^2 where
    # H = src_centered^T @ dst_centered and R = V U^T is the Kabsch rotation.
    scale = float(np.trace(rotation @ h) / max(denom, 1e-12))
    scale = max(scale, 1e-6)
    translation = cd - scale * (rotation @ cs)
    matrix = np.eye(3)
    matrix[:2, :2] = scale * rotation
    matrix[:2, 2] = translation
    return matrix


def estimate_pair_transform(rep_a: dict, rep_b: dict, verification: dict) -> np.ndarray | None:
    """Estimate the similarity transform mapping fragment B into A's frame.

    Uses the edge combination / alignment recorded in a verification record.
    Returns a 3x3 matrix or ``None`` when correspondences are unavailable.
    """
    best = verification.get("best") or {}
    edge_a_id = best.get("edge_a_id")
    edge_b_id = best.get("edge_b_id")
    edge_a = next((e for e in rep_a.get("edges", []) if e["edge_id"] == edge_a_id), None)
    edge_b = next((e for e in rep_b.get("edges", []) if e["edge_id"] == edge_b_id), None)
    if edge_a is None or edge_b is None:
        return None
    corr = _correspondence_points(
        edge_a, edge_b,
        orientation=str(best.get("orientation", "forward")),
        shift=float(best.get("shift_fraction", 0.0)),
    )
    if corr is None:
        return None
    pts_a, pts_b = corr
    return fit_similarity_transform(pts_b, pts_a)
