"""Metric keypoint measurement: back-projection, uncertainties, baseline deviation."""

import numpy as np

from .common import E_DEPTH
from .scale import backproject, bilinear_sample, point_sigma

RESIDUAL_WINDOW = 2


def _local_residual_rms(residual, u, v):
    iu = int(round(u))
    iv = int(round(v))
    r = RESIDUAL_WINDOW
    y0, y1 = max(iv - r, 0), min(iv + r + 1, residual.shape[0])
    x0, x1 = max(iu - r, 0), min(iu + r + 1, residual.shape[1])
    window = residual[y0:y1, x0:x1]
    return float(np.sqrt(np.mean(window * window))) if window.size else 0.0


def measure_keypoints(keypoints, rel_depth, residual, low_texture, scale_result, intr, baseline_3d):
    """Measure metric 3D coordinates; keypoints is {pid: {"u","v","kind"}}."""
    s = scale_result["factor"]
    sigma_s = scale_result["sigma"]
    measured = {}
    rejected = {}
    for pid in sorted(keypoints):
        kp = keypoints[pid]
        u, v = float(kp["u"]), float(kp["v"])
        h, w = rel_depth.shape
        if not (0.0 <= u <= w - 1 and 0.0 <= v <= h - 1):
            rejected[pid] = {
                "code": E_DEPTH,
                "reason": f"reprojection_out_of_bounds u={u} v={v} image={w}x{h}",
            }
            continue
        d = float(bilinear_sample(rel_depth, u, v))
        z = s * d
        if z <= 0.0:
            rejected[pid] = {"code": E_DEPTH, "reason": f"negative_depth z={z:.6f}"}
            continue
        point = backproject(u, v, z, intr)
        sigma_d = point_sigma(u, v, d, low_texture) + _local_residual_rms(residual, u, v)
        sigma_z = abs(z) * float(np.sqrt((sigma_s / max(abs(s), 1e-30)) ** 2 + (sigma_d / max(abs(d), 1e-30)) ** 2))
        report = {
            "id": pid,
            "kind": kp.get("kind", "annotated"),
            "u": u,
            "v": v,
            "x": float(point[0]),
            "y": float(point[1]),
            "z": float(point[2]),
            "uncertainty": sigma_z,
            "low_texture": bool(low_texture[min(max(int(round(v)), 0), h - 1), min(max(int(round(u)), 0), w - 1)]),
            "status": "ok",
        }
        if pid in baseline_3d:
            base = np.array(baseline_3d[pid], dtype=np.float64)
            dev = point - base
            report["baseline_deviation"] = [float(x) for x in dev]
            report["baseline_deviation_norm"] = float(np.linalg.norm(dev))
        measured[pid] = report
    return measured, rejected


def measure_pairs(measured, pair_list):
    """Metric distances for adjacent keypoint pairs."""
    out = []
    for pair in sorted(pair_list, key=lambda p: p["pair_id"]):
        a, b = pair["a"], pair["b"]
        if a not in measured or b not in measured:
            out.append(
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
        unc = float(np.sqrt(measured[a]["uncertainty"] ** 2 + measured[b]["uncertainty"] ** 2))
        out.append(
            {
                "pair_id": pair["pair_id"],
                "a": a,
                "b": b,
                "status": "ok",
                "distance_m": dist,
                "uncertainty": unc,
            }
        )
    return out
