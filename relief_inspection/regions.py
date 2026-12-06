"""Alignment to baseline geometry and per-region bulge/spalling analysis."""

import numpy as np


def rigid_align(current, reference):
    """Kabsch rigid alignment of current points (n,3) onto reference (n,3)."""
    cc = current.mean(axis=0)
    cr = reference.mean(axis=0)
    x = current - cc
    y = reference - cr
    h = x.T @ y
    u, _, vt = np.linalg.svd(h)
    r = vt.T @ u.T
    if np.linalg.det(r) < 0:
        vt[-1, :] *= -1.0
        r = vt.T @ u.T
    t = cr - r @ cc
    aligned = (r @ current.T).T + t
    rms = float(np.sqrt(np.mean(np.sum((aligned - reference) ** 2, axis=1))))
    return r, t, rms


def align_keypoints(measured, baseline_3d):
    """Align measured metric keypoints to baseline via common keypoints."""
    common = sorted(pid for pid in measured if pid in baseline_3d)
    if len(common) < 3:
        return {
            "status": "skipped",
            "reason": f"only {len(common)} common keypoints, need >= 3",
            "common_ids": common,
        }
    cur = np.array([[measured[p]["x"], measured[p]["y"], measured[p]["z"]] for p in common])
    ref = np.array([baseline_3d[p] for p in common], dtype=np.float64)
    r, t, rms = rigid_align(cur, ref)
    aligned = {}
    for pid, row in zip(common, (r @ cur.T).T + t):
        dev = row - np.array(baseline_3d[pid], dtype=np.float64)
        aligned[pid] = {
            "aligned_xyz": [float(v) for v in row],
            "deviation_after_align": [float(v) for v in dev],
            "deviation_norm": float(np.linalg.norm(dev)),
        }
    return {
        "status": "ok",
        "common_ids": common,
        "rms": rms,
        "R": [[float(v) for v in row] for row in r],
        "t": [float(v) for v in t],
        "points": aligned,
    }


def analyze_regions(regions, rel_depth, scale_factor, baseline_depth, intr, scale_ref):
    """Per-region normal displacement between current metric depth and baseline."""
    z_cur = scale_factor * rel_depth
    out = []
    for region in sorted(regions, key=lambda r: r["region_id"]):
        u0, v0, u1, v1 = [int(x) for x in region["rect"]]
        tol = float(region["tolerance_m"])
        cur_patch = z_cur[v0:v1, u0:u1]
        base_patch = baseline_depth[v0:v1, u0:u1]
        diff = cur_patch - base_patch
        mean_disp = float(np.mean(diff))
        exceed = np.abs(diff) > tol
        z_mean = float(np.mean(base_patch))
        pixel_area = (z_mean / intr["fx"]) * (z_mean / intr["fy"])
        area = float(exceed.sum()) * pixel_area
        if mean_disp > tol:
            kind = "bulge"
        elif mean_disp < -tol:
            kind = "spalling"
        else:
            kind = "ok"
        out.append(
            {
                "region_id": region["region_id"],
                "kind": kind,
                "exceeded": bool(kind != "ok"),
                "mean_displacement_m": mean_disp,
                "thickness_m": abs(mean_disp),
                "area_m2": area if kind != "ok" else 0.0,
                "tolerance_m": tol,
                "exceed_pixels": int(exceed.sum()),
                "scale_factor": scale_factor,
                "reference_pair_ids": scale_ref["pair_ids"],
                "reference_point_ids": scale_ref["point_ids"],
            }
        )
    return out
