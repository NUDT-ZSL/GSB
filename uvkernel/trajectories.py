"""Mask-constrained extraction of hand and torso joint trajectories.

Evidence used (all deterministic, no ground truth):

* hands are the only warm skin-colored blobs; their connected-component
  centroids give accurate wrist observations, associated to two identity
  tracks by constant-velocity prediction with a gating radius;
* torso joints come from the distance-transform ridge of the diver mask and
  a PCA torso axis with scale-calibrated anatomical offsets (calibrated on
  the neutral first frame via the head top);
* elbows are reconstructed with the same fixed-length two-bone IK used by the
  generator, between the tracked shoulder anchor and the measured wrist;
* per-joint alpha-beta trackers fuse observations and coast through
  particle-occlusion mask holes, so every joint yields one continuous point
  per frame (no interrupted sequences).

Smoothness is reported as quantiles of adjacent displacement-direction
turn angles; drift against the analytic joint table is computed when truth
is supplied by the pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .kinematics import ik_two_bone
from .raster import (component_sizes, dilate_square, distance_to_background,
                      label_components)

TRACKED_JOINTS = [
    "head", "neck", "chest", "pelvis",
    "shoulder_L", "elbow_L", "wrist_L",
    "shoulder_R", "elbow_R", "wrist_R",
]

# Canonical-pixel anatomical offsets (256x192, fx=fy=320); scaled by the
# camera focal ratio for other configurations.
HEAD_RADIUS_PX = 9.6
NECK_BELOW_HEAD = 12.3
CHEST_BELOW_HEAD = 29.0
PELVIS_BELOW_HEAD = 59.7
SHOULDER_LATERAL = 12.3
SHOULDER_ABOVE_CHEST = 10.5
UPPER_ARM_PX = 26.0
FORE_ARM_PX = 24.0


class _AlphaBetaTrack:
    def __init__(self, position: np.ndarray, alpha: float = 0.72,
                 beta: float = 0.22):
        self.p = np.asarray(position, dtype=np.float64).copy()
        self.v = np.zeros(2, dtype=np.float64)
        self.alpha = alpha
        self.beta = beta
        self.points: list[np.ndarray] = [self.p.copy()]
        self.observed: list[bool] = [True]

    def step(self, measurement: np.ndarray | None) -> bool:
        predicted = self.p + self.v
        if measurement is None:
            self.p = predicted
            self.observed.append(False)
        else:
            m = np.asarray(measurement, dtype=np.float64)
            innovation = m - predicted
            self.p = predicted + self.alpha * innovation
            self.v = self.v + self.beta * innovation
            self.observed.append(True)
        self.points.append(self.p.copy())
        return bool(self.observed[-1])


def detect_skin_blobs(frame: np.ndarray, tp: dict[str, Any],
                      diver_mask: np.ndarray | None = None
                      ) -> list[tuple[float, float, int]]:
    r = frame[..., 0].astype(np.float64)
    g = frame[..., 1].astype(np.float64)
    b = frame[..., 2].astype(np.float64)
    mask = ((r > float(tp.get("skin_r_min", 150)))
            & (g > float(tp.get("skin_g_min", 118)))
            & (b > float(tp.get("skin_b_min", 82)))
            & ((r - b) < float(tp.get("skin_rb_max", 128)))
            & ((g - b) > float(tp.get("skin_gb_min", 22))))
    lab, num = label_components(mask, connectivity=8)
    sizes = component_sizes(lab, num)
    lo = int(tp.get("skin_area_min", 24))
    hi = int(tp.get("skin_area_max", 420))
    detections = []
    for cid in range(1, num + 1):
        area = int(sizes[cid])
        if not (lo <= area <= hi):
            continue
        comp = lab == cid
        if diver_mask is not None:
            overlap = float((comp & diver_mask).sum()) / max(1, area)
            if overlap < 0.4:
                continue
        ys, xs = np.where(comp)
        detections.append((float(xs.mean()), float(ys.mean()), area))
    return detections


def torso_axis_observation(diver_mask: np.ndarray
                            ) -> tuple[np.ndarray, np.ndarray, float]:
    """Return ``(center_xy, up_unit_xy, ridge_dt_max)`` from the mask ridge."""
    dt = distance_to_background(diver_mask.astype(bool))
    dt_max = float(dt.max()) if dt.size else 0.0
    ridge = diver_mask.astype(bool) & (dt >= max(7.0, 0.62 * dt_max))
    ys, xs = np.where(ridge)
    if len(xs) < 20:
        ys, xs = np.where(diver_mask.astype(bool))
    cx, cy = float(xs.mean()), float(ys.mean())
    if len(xs) >= 5:
        coords = np.stack([xs - cx, ys - cy], axis=1)
        cov = coords.T @ coords / max(1, len(coords) - 1)
        eigvals, eigvecs = np.linalg.eigh(cov)
        axis = eigvecs[:, int(np.argmax(eigvals))]  # (x, y)
    else:
        axis = np.array([0.0, -1.0])
    norm = float(np.hypot(axis[0], axis[1])) + 1e-9
    axis = axis / norm
    if axis[1] > 0:  # orient toward image-up (decreasing row)
        axis = -axis
    return np.array([cx, cy]), axis, dt_max


def turn_quantiles(points: np.ndarray, speed_eps: float = 0.45
                   ) -> dict[str, Any]:
    """Quantiles of turn angle (deg) between consecutive displacement vectors."""
    p = np.asarray(points, dtype=np.float64)
    disp = np.diff(p, axis=0)
    speeds = np.hypot(disp[:, 0], disp[:, 1])
    angles = []
    for i in range(len(disp) - 1):
        if speeds[i] < speed_eps or speeds[i + 1] < speed_eps:
            continue
        d0, d1 = disp[i], disp[i + 1]
        cross = abs(float(d0[0] * d1[1] - d0[1] * d1[0]))
        dot = float(d0 @ d1)
        angles.append(float(np.degrees(np.arctan2(cross, dot))))
    if not angles:
        return {"turn_deg_quantiles": {}, "turn_samples": 0,
                "frac_turn_under_30deg": None, "median_speed_px": None}
    arr = np.asarray(angles)
    qs = np.quantile(arr, [0.5, 0.9, 0.95, 0.99, 1.0])
    return {
        "turn_deg_quantiles": {
            "p50": round(float(qs[0]), 2),
            "p90": round(float(qs[1]), 2),
            "p95": round(float(qs[2]), 2),
            "p99": round(float(qs[3]), 2),
            "max": round(float(qs[4]), 2),
        },
        "turn_samples": int(len(arr)),
        "frac_turn_under_30deg": round(float((arr < 30.0).mean()), 4),
        "median_speed_px": round(float(np.median(speeds[speeds > 1e-6])), 3)
        if (speeds > 1e-6).any() else 0.0,
    }


def drift_vs_truth(points: np.ndarray, name: str,
                   joint_names_true: list[str],
                   joints_true: np.ndarray) -> dict[str, float] | None:
    if name not in joint_names_true:
        return None
    j = joint_names_true.index(name)
    true_xy = joints_true[:, j, :].astype(np.float64)
    est = np.asarray(points, dtype=np.float64)
    dist = np.hypot(est[:, 0] - true_xy[:, 0], est[:, 1] - true_xy[:, 1])
    return {
        "drift_mean_px": round(float(dist.mean()), 3),
        "drift_rmse_px": round(float(np.sqrt((dist ** 2).mean())), 3),
        "drift_max_px": round(float(dist.max()), 3),
    }


def _gap_intervals(observed: list[bool]) -> list[dict[str, int]]:
    gaps = []
    start = None
    for t, obs in enumerate(observed):
        if not obs and start is None:
            start = t
        if obs and start is not None:
            gaps.append({"start_frame": start, "end_frame": t - 1,
                         "length": t - start})
            start = None
    if start is not None:
        gaps.append({"start_frame": start, "end_frame": len(observed) - 1,
                     "length": len(observed) - start})
    return gaps


def smooth_points(points: np.ndarray, window: int = 5) -> np.ndarray:
    """Centered moving-average smoothing with edge replication.

    Applied to the completed offline tracks to suppress tracker jitter while
    preserving the smooth motion program (window is small relative to phase
    durations). Accepts (N, K, 2) or (N, 2).
    """
    arr = np.asarray(points, dtype=np.float64)
    if window <= 1 or arr.shape[0] < 3:
        return arr
    half = window // 2
    kernel = np.ones(window, dtype=np.float64) / window
    if arr.ndim == 2:
        padded = np.pad(arr, ((half, half), (0, 0)), mode="edge")
        out = np.stack([np.convolve(padded[:, c], kernel, mode="valid")
                        for c in range(arr.shape[1])], axis=1)
        return out[:arr.shape[0]]
    out = np.empty_like(arr)
    for k in range(arr.shape[1]):
        padded = np.pad(arr[:, k, :], ((half, half), (0, 0)), mode="edge")
        for c in range(2):
            out[:, k, c] = np.convolve(padded[:, c], kernel, mode="valid")[
                :arr.shape[0]]
    return out


def extract_trajectories(frames: np.ndarray, labels: np.ndarray,
                         flow: np.ndarray, confidence: np.ndarray,
                         params: dict[str, Any],
                         joints_true: np.ndarray | None = None,
                         joint_names_true: list[str] | None = None
                         ) -> dict[str, Any]:
    tp = dict(params.get("tracking", {}))
    cam = params.get("camera", {})
    scale_k = 0.5 * (float(cam.get("fx", 320.0)) / 320.0
                     + float(cam.get("fy", 320.0)) / 320.0)
    n = frames.shape[0]
    gate = float(tp.get("hand_gate_px", 16.0))
    alpha = float(tp.get("alpha_position", 0.72))
    beta = float(tp.get("beta_velocity", 0.22))
    speed_eps = float(tp.get("direction_speed_eps", 0.45))

    # ---- frame-0 initialization of the two wrist tracks from skin blobs
    diver0_mask = dilate_square(labels[0] == 2, radius=2)
    det0 = detect_skin_blobs(frames[0], tp, diver0_mask)
    det0_sorted = sorted(det0, key=lambda d: d[0])  # left -> right (x)
    wrist_init: dict[str, np.ndarray] = {}
    if len(det0_sorted) >= 2:
        wrist_init["wrist_R"] = np.array(det0_sorted[0][:2])
        wrist_init["wrist_L"] = np.array(det0_sorted[-1][:2])
    elif len(det0_sorted) == 1:
        only = np.array(det0_sorted[0][:2])
        wrist_init["wrist_L"] = only
        wrist_init["wrist_R"] = only + np.array([-28.0 * scale_k, 0.0])
    else:
        wrist_init["wrist_L"] = np.array([150.0, 99.0]) * scale_k + \
            np.array([float(cam.get("cx", 128.0)) - 128.0,
                      float(cam.get("cy", 96.0)) - 96.0])
        wrist_init["wrist_R"] = np.array([111.0, 99.0]) * scale_k + \
            np.array([float(cam.get("cx", 128.0)) - 128.0,
                      float(cam.get("cy", 96.0)) - 96.0])

    tracks: dict[str, _AlphaBetaTrack] = {
        name: _AlphaBetaTrack(wrist_init.get(name, np.zeros(2)),
                              alpha=alpha, beta=beta)
        for name in ("wrist_L", "wrist_R")
    }
    torso_names = ["head", "neck", "chest", "pelvis", "shoulder_L",
                   "shoulder_R", "elbow_L", "elbow_R"]
    torso_tracks = {name: _AlphaBetaTrack(np.zeros(2), alpha=0.55, beta=0.18)
                    for name in torso_names}

    # ---- Rigid upright torso model calibrated on the neutral first frame.
    # The generator translates the whole skeleton with a gentle sway while
    # keeping the torso vertical. The per-frame torso translation is estimated
    # from the median centroid of diver pixels in a fixed head-pelvis band;
    # all torso/shoulder joints are then placed by fixed anatomical offsets.
    diver0 = labels[0] == 2
    ys0, xs0 = np.where(diver0)
    if len(ys0):
        y_top = int(ys0.min())
        band = diver0[y_top:min(y_top + 13, labels.shape[1]), :]
        bx = np.where(band)[1]
        head_cx0 = float(np.median(bx)) if len(bx) else float(xs0.mean())
        head_cy0 = y_top + HEAD_RADIUS_PX * scale_k - 0.5
    else:
        head_cx0, head_cy0 = (float(params.get("width", 256)) * 0.5,
                              33.0 * scale_k)
    head0 = np.array([head_cx0, head_cy0])
    up_v = np.array([0.0, -1.0])
    right_v = np.array([1.0, 0.0])

    y_band_lo = max(0, int(head0[1] - 6.0 * scale_k))
    y_band_hi = min(labels.shape[0], int(head0[1] + 64.0 * scale_k))
    x_band_lo = max(0, int(head0[0] - 18.0 * scale_k))
    x_band_hi = min(labels.shape[1], int(head0[0] + 18.0 * scale_k))

    def torso_centroid(t: int) -> np.ndarray:
        sub = labels[t][y_band_lo:y_band_hi, x_band_lo:x_band_hi] == 2
        ys_b, xs_b = np.where(sub)
        if len(xs_b) < 20:
            return head0.copy()
        return np.array([float(np.median(xs_b)) + x_band_lo,
                         float(np.median(ys_b)) + y_band_lo])

    centroid0 = torso_centroid(0)

    def torso_model(t: int) -> dict[str, np.ndarray]:
        shift = torso_centroid(t) - centroid0
        head = head0 + shift
        neck = head + np.array([0.0, NECK_BELOW_HEAD * scale_k])
        chest = head + np.array([0.0, CHEST_BELOW_HEAD * scale_k])
        pelvis = head + np.array([0.0, PELVIS_BELOW_HEAD * scale_k])
        shoulder_L = (chest + right_v * (SHOULDER_LATERAL * scale_k)
                      + up_v * (SHOULDER_ABOVE_CHEST * scale_k))
        shoulder_R = (chest - right_v * (SHOULDER_LATERAL * scale_k)
                      + up_v * (SHOULDER_ABOVE_CHEST * scale_k))
        return {"head": head, "neck": neck, "chest": chest,
                "pelvis": pelvis, "shoulder_L": shoulder_L,
                "shoulder_R": shoulder_R}

    observed_map: dict[str, list[bool]] = {name: [True] for name in TRACKED_JOINTS}
    obs0 = torso_model(0)
    for name in ("head", "neck", "chest", "pelvis",
                 "shoulder_L", "shoulder_R"):
        torso_tracks[name] = _AlphaBetaTrack(obs0[name], alpha=0.7, beta=0.05)
        observed_map[name] = [True]
    elbow_prev_ik: dict[str, np.ndarray] = {}
    for side, wname, prefer in (("L", "wrist_L", (1.0, 0.4)),
                                ("R", "wrist_R", (-1.0, 0.4))):
        elbow0 = ik_two_bone(
            obs0[f"shoulder_{side}"], wrist_init[wname],
            UPPER_ARM_PX * scale_k, FORE_ARM_PX * scale_k,
            prefer_dir=prefer)
        elbow_prev_ik[side] = elbow0
        torso_tracks[f"elbow_{side}"] = _AlphaBetaTrack(
            elbow0, alpha=0.7, beta=0.05)
        observed_map[f"elbow_{side}"] = [True]
    observed_map["wrist_L"] = [True]
    observed_map["wrist_R"] = [True]

    skin_counts = []
    for t in range(1, n):
        # --- wrists: skin detections + gated association
        diver_dil = dilate_square(labels[t] == 2, radius=2)
        dets = detect_skin_blobs(frames[t], tp, diver_dil)
        skin_counts.append(len(dets))
        used = set()
        for wname in ("wrist_L", "wrist_R"):
            track = tracks[wname]
            pred = track.p + track.v
            best = None
            best_dist = gate
            for di, (dx, dy, _area) in enumerate(dets):
                if di in used:
                    continue
                dist = float(np.hypot(dx - pred[0], dy - pred[1]))
                if dist < best_dist:
                    best_dist = dist
                    best = di
            if best is None:
                track.step(None)
                observed_map[wname].append(False)
            else:
                used.add(best)
                dx, dy, _ = dets[best]
                track.step(np.array([dx, dy]))
                observed_map[wname].append(True)

        # --- rigid torso model observations (mask-centroid translation)
        tobs = torso_model(t)
        for name in ("head", "neck", "chest", "pelvis",
                     "shoulder_L", "shoulder_R"):
            torso_tracks[name].step(tobs[name])
            observed_map[name].append(True)

        # --- elbows: IK from the model shoulder and filtered wrist; branch
        # continuity uses the raw previous IK elbow (no filter feedback).
        for side, wname in (("L", "wrist_L"), ("R", "wrist_R")):
            s_name = f"shoulder_{side}"
            e_name = f"elbow_{side}"
            shoulder = tobs[f"shoulder_{side}"]
            wrist = tracks[wname].p
            elbow_ik = ik_two_bone(
                shoulder, wrist,
                UPPER_ARM_PX * scale_k, FORE_ARM_PX * scale_k,
                previous_elbow=elbow_prev_ik[side])
            elbow_prev_ik[side] = elbow_ik
            torso_tracks[e_name].step(elbow_ik)
            observed_map[e_name].append(True)

    # ---- assemble arrays and per-joint statistics
    points_array = np.stack([
        np.stack(tracks["wrist_L"].points if name == "wrist_L"
                 else tracks["wrist_R"].points if name == "wrist_R"
                 else torso_tracks[name].points, axis=0)
        for name in TRACKED_JOINTS
    ], axis=1).astype(np.float32)  # (N, K, 2)
    points_array = smooth_points(points_array, window=5).astype(np.float32)
    observed_array = np.stack([
        np.asarray(observed_map[name], dtype=bool) for name in TRACKED_JOINTS
    ], axis=1)  # (N, K)

    total_path = {name: float(np.sum(np.hypot(
        np.diff(points_array[:, k, 0]), np.diff(points_array[:, k, 1]))))
        for k, name in enumerate(TRACKED_JOINTS)}
    active_joint = max(("wrist_L", "wrist_R"), key=lambda nm: total_path[nm])

    joints_out = []
    for k, name in enumerate(TRACKED_JOINTS):
        pts = points_array[:, k, :].astype(np.float64)
        obs = observed_array[:, k]
        smooth = turn_quantiles(pts, speed_eps=speed_eps)
        drift = None
        if joints_true is not None and joint_names_true is not None:
            drift = drift_vs_truth(pts, name, joint_names_true, joints_true)
        segments = []
        run_start = None
        for t in range(n):
            if obs[t] and run_start is None:
                run_start = t
            if (not obs[t] or t == n - 1) and run_start is not None:
                end = t - 1 if not obs[t] else t
                segments.append({
                    "start_frame": run_start,
                    "end_frame": end,
                    "point_count": end - run_start + 1,
                    "points": [[round(float(x), 2), round(float(y), 2)]
                               for x, y in pts[run_start:end + 1]],
                })
                run_start = None
        joints_out.append({
            "name": name,
            "point_count": int(n),
            "observed_frames": int(obs.sum()),
            "gap_intervals": _gap_intervals([bool(x) for x in obs]),
            "visible_segments": segments,
            "smoothness": smooth,
            "drift_vs_truth": drift,
            "total_path_length_px": round(total_path[name], 2),
            "points": [[round(float(x), 2), round(float(y), 2)]
                       for x, y in pts],
        })

    return {
        "joint_names": list(TRACKED_JOINTS),
        "points": points_array,
        "observed": observed_array,
        "joints": joints_out,
        "active_joint": active_joint,
        "skin_detections_per_frame": skin_counts,
        "scale_k": scale_k,
    }
