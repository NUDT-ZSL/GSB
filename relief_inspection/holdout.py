"""Independent verification with holdout keypoints excluded from the scale solve."""

import numpy as np

from .common import E_HOLDOUT, HOLDOUT_BIAS_THRESHOLD, HOLDOUT_RMS_THRESHOLD


def verify_holdout(measured, holdout_pairs):
    """Recompute holdout pair distances with the solved scale and compare."""
    pair_reports = []
    rel_errors = []
    point_errors = {}
    for pair in sorted(holdout_pairs, key=lambda p: p["pair_id"]):
        a, b = pair["a"], pair["b"]
        if a not in measured or b not in measured:
            pair_reports.append(
                {
                    "pair_id": pair["pair_id"],
                    "a": a,
                    "b": b,
                    "status": "rejected",
                    "reason": "endpoint rejected or missing",
                }
            )
            continue
        pa = np.array([measured[a]["x"], measured[a]["y"], measured[a]["z"]])
        pb = np.array([measured[b]["x"], measured[b]["y"], measured[b]["z"]])
        dist = float(np.linalg.norm(pa - pb))
        known = float(pair["distance_m"])
        rel = (dist - known) / max(known, 1e-30)
        rel_errors.append(rel)
        for pid in (a, b):
            point_errors.setdefault(pid, []).append(abs(rel))
        pair_reports.append(
            {
                "pair_id": pair["pair_id"],
                "a": a,
                "b": b,
                "status": "ok",
                "measured_m": dist,
                "known_m": known,
                "rel_error": float(rel),
            }
        )

    if not rel_errors:
        return {
            "status": "failed",
            "usable": False,
            "reasons": [{"code": E_HOLDOUT, "reason": "no valid holdout pairs"}],
            "pairs": pair_reports,
            "points": {},
        }

    rel_arr = np.array(rel_errors)
    bias = float(np.mean(rel_arr))
    rms = float(np.sqrt(np.mean(rel_arr**2)))
    max_abs = float(np.max(np.abs(rel_arr)))
    point_stats = {
        pid: {
            "max_abs_rel_error": float(np.max(vals)),
            "mean_abs_rel_error": float(np.mean(vals)),
        }
        for pid, vals in sorted(point_errors.items())
    }

    reasons = []
    if abs(bias) > HOLDOUT_BIAS_THRESHOLD:
        reasons.append(
            {
                "code": E_HOLDOUT,
                "reason": f"scale bias {bias:.4f} exceeds {HOLDOUT_BIAS_THRESHOLD:.4f}",
            }
        )
    if rms > HOLDOUT_RMS_THRESHOLD:
        reasons.append(
            {
                "code": E_HOLDOUT,
                "reason": f"holdout rms rel error {rms:.4f} exceeds {HOLDOUT_RMS_THRESHOLD:.4f}",
            }
        )
    return {
        "status": "ok" if not reasons else "failed",
        "usable": not reasons,
        "bias": bias,
        "rms_rel_error": rms,
        "max_abs_rel_error": max_abs,
        "reasons": reasons,
        "pairs": pair_reports,
        "points": point_stats,
    }
