"""Energy binning, pan/jump detection and focus-consistency analysis."""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .config import RenderConfig
from .geometry import circular_delta_deg, unwrap_deg, wrap_deg


@dataclass
class AnalysisResult:
    bin_edges_deg: np.ndarray
    bin_centers_deg: np.ndarray
    bin_energy: np.ndarray  # (N, B)
    bin_fraction: np.ndarray  # (N, B)
    bin_total_energy: np.ndarray  # (B,)
    pan_az_deg: np.ndarray  # (N,) circular energy-weighted centroid
    pan_el_deg: np.ndarray  # (N,)
    dom_pan_az_deg: np.ndarray  # (N,) azimuth of the dominant energy source
    dominant_index: np.ndarray  # (N,)
    dominant_share: np.ndarray  # (N,)
    source_total_energy: np.ndarray  # (S,)
    azimuth_jump_events: list[dict[str, Any]] = field(default_factory=list)
    pan_jump_events: list[dict[str, Any]] = field(default_factory=list)
    focus_switch_events: list[dict[str, Any]] = field(default_factory=list)
    consistency_rows: list[dict[str, Any]] = field(default_factory=list)
    inconsistent_segments: list[dict[str, Any]] = field(default_factory=list)
    zone_mutations: list[dict[str, Any]] = field(default_factory=list)


def compute_azimuth_bins(
    az_deg: np.ndarray,
    energy: np.ndarray,
    bin_count: int,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray]:
    """Bin per-source energy by horizontal head-frame azimuth.

    Returns edges (B+1,), centers (B,), bin_energy (N, B), fraction (N, B).
    """
    width = 360.0 / bin_count
    edges = np.linspace(-180.0, 180.0, bin_count + 1)
    centers = edges[:-1] + width / 2.0
    n_frames = az_deg.shape[0]
    bin_energy = np.zeros((n_frames, bin_count), dtype=float)
    shifted = (az_deg + 180.0) % 360.0  # [0, 360)
    bin_idx = np.clip(np.floor(shifted / width).astype(int), 0, bin_count - 1)
    for s in range(az_deg.shape[1]):
        np.add.at(bin_energy, (np.arange(n_frames), bin_idx[:, s]), energy[:, s])
    total = bin_energy.sum(axis=1, keepdims=True)
    fraction = np.divide(bin_energy, np.maximum(total, 1e-300))
    return edges, centers, bin_energy, fraction


def energy_weighted_pan(az_deg: np.ndarray, el_deg: np.ndarray, energy: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Circular energy-weighted pan azimuth and weighted elevation per frame."""
    az_rad = np.radians(az_deg)
    weights = energy
    sum_w = weights.sum(axis=1)
    sin_sum = (weights * np.sin(az_rad)).sum(axis=1)
    cos_sum = (weights * np.cos(az_rad)).sum(axis=1)
    pan_az = np.degrees(np.atan2(sin_sum, cos_sum))
    pan_el = (weights * el_deg).sum(axis=1) / np.maximum(sum_w, 1e-300)
    return pan_az, pan_el


def cluster_jump_frames(
    delta_series: np.ndarray,
    threshold: float,
    t_s: np.ndarray,
    gap_frames: int = 2,
) -> list[dict[str, Any]]:
    """Cluster frame-to-frame jump indices (transition i -> i+1) into events."""
    jump_idx = np.where(np.abs(delta_series) > threshold)[0]
    clusters: list[list[int]] = []
    for idx in jump_idx:
        idx = int(idx)
        if clusters and idx - clusters[-1][-1] <= gap_frames:
            clusters[-1].append(idx)
        else:
            clusters.append([idx])
    events: list[dict[str, Any]] = []
    for cluster in clusters:
        deltas = delta_series[np.asarray(cluster)]
        peak_local = int(np.argmax(np.abs(deltas)))
        peak_transition = cluster[peak_local]
        peak_frame = peak_transition + 1
        first_frame = cluster[0] + 1
        last_frame = cluster[-1] + 1
        events.append(
            {
                "first_frame": first_frame,
                "last_frame": last_frame,
                "peak_frame": peak_frame,
                "first_t_s": float(t_s[first_frame]),
                "last_t_s": float(t_s[min(last_frame, len(t_s) - 1)]),
                "peak_t_s": float(t_s[peak_frame]),
                "max_frame_delta_deg": float(np.abs(deltas[peak_local])),
                "signed_peak_delta_deg": float(deltas[peak_local]),
                "frame_span": last_frame - first_frame + 1,
            }
        )
    return events


def detect_azimuth_mutations(
    az_deg: np.ndarray,
    t_s: np.ndarray,
    source_ids: list[str],
    config: RenderConfig,
) -> list[dict[str, Any]]:
    """Detect frames where any source azimuth jumps sharply in the head frame."""
    unwrapped = np.apply_along_axis(unwrap_deg, 0, az_deg)  # (N, S)
    deltas = np.diff(unwrapped, axis=0)  # (N-1, S)
    max_delta = np.max(np.abs(deltas), axis=1)
    events = cluster_jump_frames(
        max_delta, config.az_jump_deg_per_frame, t_s, config.jump_cluster_gap_frames
    )
    for event in events:
        peak_transition = event["peak_frame"] - 1
        per_source = np.abs(deltas[peak_transition])
        top = np.argsort(per_source)[::-1][:3]
        event["top_sources"] = [
            {
                "specimen_id": source_ids[int(s)],
                "az_delta_deg": float(deltas[peak_transition, int(s)]),
                "abs_az_delta_deg": float(per_source[int(s)]),
            }
            for s in top
        ]
        event["located_specimen_id"] = event["top_sources"][0]["specimen_id"]
    return events


def detect_pan_jumps(
    pan_az_deg: np.ndarray,
    t_s: np.ndarray,
    config: RenderConfig,
    dominant_index: np.ndarray | None = None,
    source_ids: list[str] | None = None,
) -> list[dict[str, Any]]:
    """Detect abrupt pan moves on a (robust) dominant-source azimuth series."""
    pan_unwrapped = unwrap_deg(pan_az_deg)
    delta = np.diff(pan_unwrapped)
    events = cluster_jump_frames(
        delta, config.pan_jump_deg_per_frame, t_s, config.jump_cluster_gap_frames
    )
    for event in events:
        f0 = max(event["first_frame"] - 1, 0)
        f1 = min(event["last_frame"], len(pan_unwrapped) - 1)
        event["pan_before_deg"] = float(wrap_deg(pan_az_deg[f0]))
        event["pan_after_deg"] = float(wrap_deg(pan_az_deg[f1]))
        event["total_swing_deg"] = float(abs(circular_delta_deg(
            float(wrap_deg(pan_az_deg[f0])), float(wrap_deg(pan_az_deg[f1]))
        )))
        if dominant_index is not None and source_ids is not None:
            event["dominant_before_specimen_id"] = source_ids[int(dominant_index[f0])]
            event["dominant_after_specimen_id"] = source_ids[int(dominant_index[f1])]
            event["located_specimen_id"] = event["dominant_after_specimen_id"]
    return events


def _nearest_event(events: list[dict[str, Any]], frame: int, key: str = "peak_frame") -> dict[str, Any] | None:
    if not events:
        return None
    return min(events, key=lambda e: abs(int(e[key]) - frame))


def build_focus_switch_events(
    narration: list[dict[str, Any]],
    track,
    dom_pan_az_deg: np.ndarray,
    dominant_index: np.ndarray,
    source_ids: list[str],
    pan_jump_events: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """One switch event per narration boundary, located to the new specimen."""
    events: list[dict[str, Any]] = []
    t_s = track.t_s
    for j in range(1, len(narration)):
        prev = narration[j - 1]
        cur = narration[j]
        boundary_frame = int(cur["start_frame"])
        prev_stable_frame = max(int(prev["end_frame"]) - 1, int(prev["settle_frame"]))
        new_stable_frame = int(cur["settle_frame"])
        nearest_jump = _nearest_event(pan_jump_events, boundary_frame)
        jump_distance = abs(int(nearest_jump["peak_frame"]) - boundary_frame) if nearest_jump else 10**9
        events.append(
            {
                "switch_index": j,
                "boundary_frame": boundary_frame,
                "time_s": float(t_s[boundary_frame]),
                "from_specimen_id": prev["specimen_id"],
                "to_specimen_id": cur["specimen_id"],
                "zone_id": cur["zone_id"],
                "pan_before_deg": float(wrap_deg(dom_pan_az_deg[prev_stable_frame])),
                "pan_after_deg": float(wrap_deg(dom_pan_az_deg[new_stable_frame])),
                "pan_switch_angle_deg": float(
                    abs(circular_delta_deg(
                        float(wrap_deg(dom_pan_az_deg[prev_stable_frame])),
                        float(wrap_deg(dom_pan_az_deg[new_stable_frame])),
                    ))
                ),
                "auditory_dominant_before": source_ids[int(dominant_index[prev_stable_frame])],
                "auditory_dominant_after": source_ids[int(dominant_index[new_stable_frame])],
                "detected_pan_jump": nearest_jump if jump_distance <= 12 else None,
                "jump_time_s": (
                    float(nearest_jump["peak_t_s"]) if nearest_jump and jump_distance <= 12
                    else float(t_s[boundary_frame])
                ),
                "jump_peak_frame": (
                    int(nearest_jump["peak_frame"]) if nearest_jump and jump_distance <= 12
                    else boundary_frame
                ),
                "located_specimen_id": cur["specimen_id"],
            }
        )
    return events


def build_consistency_report(
    narration: list[dict[str, Any]],
    track,
    energy: np.ndarray,
    dominant_index: np.ndarray,
    dominant_share: np.ndarray,
    source_ids: list[str],
    config: RenderConfig,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    rows: list[dict[str, Any]] = []
    inconsistent: list[dict[str, Any]] = []
    for seg in narration:
        sid = seg["specimen_id"]
        f0 = int(seg["settle_frame"])
        f1 = int(seg["end_frame"])
        hold_frames = np.arange(f0, f1)
        if hold_frames.size == 0:
            hold_frames = np.arange(int(seg["start_frame"]), int(seg["end_frame"]))
        dom_ids = [source_ids[int(dominant_index[f])] for f in hold_frames]
        mismatch_frames = sum(1 for d in dom_ids if d != sid)
        mismatch_ratio = mismatch_frames / max(1, len(dom_ids))
        mid = int((f0 + f1) // 2)
        e_mid = energy[mid]
        ranking = np.argsort(e_mid)[::-1]
        narr_idx = source_ids.index(sid)
        top3 = []
        for rank, s in enumerate(ranking[:3]):
            top3.append(
                {
                    "rank": rank + 1,
                    "specimen_id": source_ids[int(s)],
                    "energy": float(e_mid[int(s)]),
                    "energy_share": float(e_mid[int(s)] / max(e_mid.sum(), 1e-300)),
                }
            )
        auditory_focus = source_ids[int(dominant_index[mid])]
        narr_energy = float(e_mid[narr_idx])
        dom_energy = float(e_mid[int(dominant_index[mid])])
        energy_ratio = narr_energy / max(dom_energy, 1e-300)
        aligned = auditory_focus == sid
        is_inconsistent = (not aligned) or mismatch_ratio > config.mismatch_ratio_threshold
        reasons = []
        if not aligned:
            reasons.append(f"稳定讲解段听感焦点为 {auditory_focus}，而非讲解词指向的 {sid}")
        if mismatch_ratio > config.mismatch_ratio_threshold:
            reasons.append(f"稳定帧中 {mismatch_ratio:.0%} 的帧主导声源不是 {sid}")
        row = {
            "segment_index": seg["segment_index"],
            "narration_specimen_id": sid,
            "zone_id": seg["zone_id"],
            "time_range_s": [seg["start_s"], seg["end_s"]],
            "settle_time_s": seg["settle_s"],
            "hold_frame_count": int(len(hold_frames)),
            "mismatch_frame_ratio": float(mismatch_ratio),
            "auditory_focus_specimen_id": auditory_focus,
            "aligned": bool(aligned and mismatch_ratio <= config.mismatch_ratio_threshold),
            "narrated_energy": narr_energy,
            "dominant_energy": dom_energy,
            "narrated_to_dominant_energy_ratio": float(energy_ratio),
            "narrated_rank_at_mid": int(list(ranking).index(narr_idx) + 1),
            "top_energy_sources": top3,
            "status": "consistent" if not is_inconsistent else "inconsistent",
            "reasons": reasons,
            "narration_text": seg["text"],
        }
        rows.append(row)
        if is_inconsistent:
            inconsistent.append(row)
    return rows, inconsistent


def build_zone_mutations(
    zone_events: list[dict[str, Any]],
    azimuth_jump_events: list[dict[str, Any]],
    t_s: np.ndarray,
    window_s: float,
    dt_s: float,
) -> list[dict[str, Any]]:
    """Mark azimuth mutations that coincide with head-position zone crossings."""
    window_frames = int(round(window_s / dt_s))
    mutations: list[dict[str, Any]] = []
    for ze in zone_events:
        if ze.get("event_type") != "zone_boundary_cross":
            continue
        cross_frame = int(ze["frame"])
        nearby = [
            e for e in azimuth_jump_events
            if abs(int(e["peak_frame"]) - cross_frame) <= window_frames
        ]
        mutations.append(
            {
                "boundary_x_m": ze["boundary_x_m"],
                "from_zone_id": ze.get("from_zone_id", ""),
                "to_zone_id": ze.get("to_zone_id") or ze.get("zone_id", ""),
                "cross_frame": cross_frame,
                "cross_t_s": ze["t_s"],
                "mutation_detected": bool(nearby),
                "jump_event_count": len(nearby),
                "jump_events": [
                    {
                        "peak_frame": e["peak_frame"],
                        "peak_t_s": e["peak_t_s"],
                        "max_frame_delta_deg": e["max_frame_delta_deg"],
                        "located_specimen_id": e["located_specimen_id"],
                        "top_sources": e["top_sources"][:2],
                    }
                    for e in nearby
                ],
            }
        )
    return mutations


def analyze_scene(scene, render_result, config: RenderConfig) -> AnalysisResult:
    track = scene.track
    energy = render_result.energy_norm
    edges, centers, bin_energy, bin_fraction = compute_azimuth_bins(
        render_result.az_deg, energy, config.az_bin_count
    )
    pan_az, pan_el = energy_weighted_pan(render_result.az_deg, render_result.el_deg, energy)
    dominant_index = np.argmax(energy, axis=1)
    dominant_share = energy[np.arange(energy.shape[0]), dominant_index] / np.maximum(
        energy.sum(axis=1), 1e-300
    )
    dom_pan_az = render_result.az_deg[np.arange(render_result.az_deg.shape[0]), dominant_index]
    source_total = energy.sum(axis=0)

    az_jumps = detect_azimuth_mutations(render_result.az_deg, track.t_s, scene.source_ids, config)
    pan_jumps = detect_pan_jumps(
        dom_pan_az, track.t_s, config, dominant_index, scene.source_ids
    )
    focus_events = build_focus_switch_events(
        scene.narration, track, dom_pan_az, dominant_index, scene.source_ids, pan_jumps
    )
    consistency_rows, inconsistent = build_consistency_report(
        scene.narration, track, energy, dominant_index, dominant_share,
        scene.source_ids, config,
    )
    zone_crossings = [e for e in scene.events if e["event_type"] == "zone_boundary_cross"]
    zone_mutations = build_zone_mutations(
        zone_crossings, az_jumps, track.t_s, config.zone_event_window_s,
        float(scene.params["trajectory"]["dt_s"]),
    )
    return AnalysisResult(
        bin_edges_deg=edges,
        bin_centers_deg=centers,
        bin_energy=bin_energy,
        bin_fraction=bin_fraction,
        bin_total_energy=bin_energy.sum(axis=0),
        pan_az_deg=pan_az,
        pan_el_deg=pan_el,
        dom_pan_az_deg=dom_pan_az,
        dominant_index=dominant_index,
        dominant_share=dominant_share,
        source_total_energy=source_total,
        azimuth_jump_events=az_jumps,
        pan_jump_events=pan_jumps,
        focus_switch_events=focus_events,
        consistency_rows=consistency_rows,
        inconsistent_segments=inconsistent,
        zone_mutations=zone_mutations,
    )
