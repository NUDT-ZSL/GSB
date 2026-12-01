"""Gesture phase segmentation and activity timeline.

The active hand trajectory is lightly smoothed; frame velocities are
classified into four motion sectors (right / down / left / up) plus a
low-speed ``hold`` state using the configured speed gate. A mode filter and
short-run merging remove tracker jitter; sector-run changes give candidate
switch frames which are locally refined with the direction-turn score.
Each phase is then labeled by its net displacement direction and mean speed,
and summarized as an observed activity event.
"""

from __future__ import annotations

from typing import Any

import numpy as np

DIRECTION_ORDER = ["right", "down", "left", "up"]
DIRECTION_ACTIVITY = {
    "hold": ("idle_hold", "原地待命/手部放松"),
    "up": ("raise_hand_up", "举手示意"),
    "left": ("sweep_to_left", "手部向左横扫"),
    "right": ("sweep_to_right", "手部向右横扫"),
    "down": ("point_down_forward", "前下方指示"),
}


def smooth_positions(points: np.ndarray, taps: int = 3) -> np.ndarray:
    p = np.asarray(points, dtype=np.float64)
    if taps != 3 or len(p) < 3:
        return p.copy()
    kernel = np.array([0.25, 0.5, 0.25])
    out = p.copy()
    out[1:-1] = (kernel[0] * p[:-2] + kernel[1] * p[1:-1]
                 + kernel[2] * p[2:])
    return out


def direction_sector(dx: float, dy: float) -> str:
    angle = float(np.degrees(np.arctan2(dy, dx)))  # y-down image coords
    if -45.0 <= angle < 45.0:
        return "right"
    if 45.0 <= angle < 135.0:
        return "down"
    if angle >= 135.0 or angle < -135.0:
        return "left"
    return "up"  # -135 <= angle < -45


def _mode_filter_sectors(sec: list[str], window: int = 3) -> list[str]:
    half = window // 2
    out = list(sec)
    for i in range(len(sec)):
        lo, hi = max(0, i - half), min(len(sec), i + half + 1)
        counts: dict[str, int] = {}
        for s in sec[lo:hi]:
            counts[s] = counts.get(s, 0) + 1
        out[i] = max(counts, key=lambda k: (counts[k], -DIRECTION_ORDER.index(k)
                                           if k in DIRECTION_ORDER else 99))
    return out


def _turn_scores(vel: np.ndarray) -> np.ndarray:
    n = len(vel)
    score = np.zeros(n, dtype=np.float64)
    for t in range(1, n - 1):
        d0, d1 = vel[t - 1], vel[t]
        n0 = float(np.hypot(d0[0], d0[1]))
        n1 = float(np.hypot(d1[0], d1[1]))
        if n0 < 1e-6 or n1 < 1e-6:
            continue
        cross = abs(float(d0[0] * d1[1] - d0[1] * d1[0]))
        dot = float(d0 @ d1)
        score[t] = np.degrees(np.arctan2(cross, dot))
    return score


def segment_gesture(points: np.ndarray, params: dict[str, Any],
                    active_joint: str = "wrist_L",
                    truth_switches: list[int] | None = None,
                    tolerance: int | None = None
                    ) -> dict[str, Any]:
    gp = dict(params.get("gesture", {}))
    hold_eps = float(gp.get("hold_speed_px", 0.8))
    min_sep = int(gp.get("min_switch_separation", 8))
    min_phase = int(gp.get("min_phase_frames", 6))
    turn_thr = float(gp.get("turn_threshold_deg", 34.0))
    tol = int(gp.get("switch_tolerance", 2) if tolerance is None else tolerance)

    p = smooth_positions(points)
    n = len(p)
    vel = np.diff(p, axis=0)  # (N-1, 2), velocity index i = pair (i, i+1)
    speeds = np.hypot(vel[:, 0], vel[:, 1])

    sectors = []
    for i in range(len(vel)):
        if speeds[i] < hold_eps:
            sectors.append("hold")
        else:
            sectors.append(direction_sector(vel[i, 0], vel[i, 1]))
    sectors_sm = _mode_filter_sectors(sectors, window=3)

    # Compress into runs over velocity indices; a change between index i and
    # i+1 corresponds to a new phase starting at frame i+1.
    runs: list[dict[str, int]] = []
    start = 0
    for i in range(1, len(sectors_sm) + 1):
        if i == len(sectors_sm) or sectors_sm[i] != sectors_sm[start]:
            runs.append({"sector": sectors_sm[start],
                         "v_start": start, "v_end": i - 1})
            start = i

    # Merge runs shorter than min_phase velocity indices into the neighbor
    # with the longer run (iteratively).
    changed = True
    while changed and len(runs) > 1:
        changed = False
        for k, run in enumerate(runs):
            length = run["v_end"] - run["v_start"] + 1
            if length >= min_phase:
                continue
            left = runs[k - 1] if k > 0 else None
            right = runs[k + 1] if k + 1 < len(runs) else None
            candidates = []
            if left is not None:
                candidates.append((left["v_end"] - left["v_start"] + 1, "left"))
            if right is not None:
                candidates.append((right["v_end"] - right["v_start"] + 1, "right"))
            if not candidates:
                continue
            target = max(candidates, key=lambda c: c[0])[1]
            if target is left:
                left["v_end"] = run["v_end"]
            else:
                right["v_start"] = run["v_start"]
            del runs[k]
            changed = True
            break

    # Boundary frames from sector runs (change between v index i and i+1).
    switch_frames: list[int] = []
    for k in range(len(runs) - 1):
        boundary_frame = runs[k]["v_end"] + 1
        switch_frames.append(int(np.clip(boundary_frame, 1, n - 1)))

    # Local refinement with the turn score around each boundary.
    turn = _turn_scores(vel)
    refined = []
    for b in switch_frames:
        lo, hi = max(1, b - 3), min(n - 2, b + 3)
        best = max(range(lo, hi + 1), key=lambda t: turn[t])
        if turn[best] >= float(gp.get("min_turn_score_deg", 28.0)) or \
                abs(best - b) <= 1:
            refined.append(int(best))
        else:
            refined.append(b)
    # NMS / minimum separation (keep strongest turn).
    refined.sort(key=lambda b: -turn[min(max(b, 1), n - 2)])
    kept: list[int] = []
    for b in refined:
        if all(abs(b - k) >= min_sep for k in kept):
            kept.append(b)
    switch_frames = sorted(kept)

    bounds = [0] + switch_frames + [n]
    phases = []
    phase_sequence = np.zeros(n, dtype=np.int64)
    events = []
    for k in range(len(bounds) - 1):
        start_f = bounds[k]
        end_f = bounds[k + 1] - 1
        if end_f < start_f:
            continue
        end_for_disp = min(end_f + 1, n - 1)
        disp = p[end_for_disp] - p[start_f]
        span = max(1, end_f - start_f + 1)
        mean_speed = float(np.hypot(disp[0], disp[1]) / span)
        if mean_speed < hold_eps:
            direction = "hold"
            angle = 0.0
        else:
            angle = float(np.degrees(np.arctan2(disp[1], disp[0])))
            direction = direction_sector(disp[0], disp[1])
        event_type, activity = DIRECTION_ACTIVITY[direction]
        phase_id = len(phases)
        phase = {
            "phase_id": phase_id,
            "name": event_type,
            "activity": activity,
            "start_frame": int(start_f),
            "end_frame": int(end_f),
            "dominant_direction": direction,
            "direction_angle_deg": round(angle, 1),
            "mean_speed_px_per_frame": round(mean_speed, 3),
            "motion_evidence": {
                "active_joint": active_joint,
                "net_displacement_px": [round(float(disp[0]), 2),
                                         round(float(disp[1]), 2)],
            },
        }
        phases.append(phase)
        phase_sequence[start_f:end_f + 1] = phase_id
        events.append({
            "event_id": f"evt_{phase_id:02d}",
            "phase_id": phase_id,
            "event_type": event_type,
            "activity": activity,
            "start_frame": int(start_f),
            "end_frame": int(end_f),
            "dominant_direction": direction,
            "mean_speed_px_per_frame": round(mean_speed, 3),
        })

    switch_matches = []
    all_matched = True
    if truth_switches:
        used_det: set[int] = set()
        for tf in truth_switches:
            candidates = [(abs(df - tf), i, df)
                          for i, df in enumerate(switch_frames)
                          if i not in used_det]
            if candidates:
                offset, idx, df = min(candidates, key=lambda c: c[0])
                matched = offset <= tol
                used_det.add(idx)
                all_matched &= matched
                switch_matches.append({
                    "truth_frame": int(tf),
                    "detected_frame": int(df),
                    "offset_frames": int(df - tf),
                    "abs_offset": int(offset),
                    "matched_within_tolerance": bool(matched),
                })
            else:
                all_matched = False
                switch_matches.append({
                    "truth_frame": int(tf), "detected_frame": None,
                    "offset_frames": None, "abs_offset": None,
                    "matched_within_tolerance": False,
                })
        extra = [df for i, df in enumerate(switch_frames) if i not in used_det]
    else:
        extra = list(switch_frames)

    return {
        "active_joint": active_joint,
        "phases": phases,
        "phase_sequence": phase_sequence.tolist(),
        "switch_frames": switch_frames,
        "events": events,
        "switch_matches": switch_matches,
        "all_truth_switches_matched": bool(all_matched) if truth_switches else None,
        "extra_switch_frames": [int(x) for x in extra],
        "sector_sequence": sectors_sm,
    }
