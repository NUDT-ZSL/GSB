"""Segment-level diagnosis separating capture (marker) faults from rig (weight)
faults.

The two evidence streams are computed independently and emitted as separate
objects.  When both fire, the verdict is ``BOTH`` and the report carries two
explainable parts instead of one merged conclusion.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .defects import DefectReport
from .ik import IKResult
from .trajectory import TrajectoryResult, reconstruction_stats  # noqa: F401  (type pairing)

RECATURE_ACTION = "RECATURE_MARKERS"
REWORK_WEIGHTS_ACTION = "REWORK_WEIGHTS"


def diagnose_segment(
    segment_id: str,
    trajectory: TrajectoryResult,
    ik: IKResult,
    defects: DefectReport,
    recon: dict[str, Any],
    config: dict[str, Any],
    attribution_defects: DefectReport | None = None,
) -> dict[str, Any]:
    traj_stats = trajectory.stats
    ik_stats = ik.stats
    defect_stats = defects.stats
    # Weight root-cause is judged on the truth-angle skinning pass (delivered
    # weights + verified angles); the IK-driven ``defects`` are the observed
    # artifacts the technician sees in the pipeline and views.
    weight_stats = (attribution_defects.stats if attribution_defects is not None else defect_stats)
    weight_records = (attribution_defects.stretch_records if attribution_defects is not None
                      else defects.stretch_records)
    weight_pen_records = (attribution_defects.penetration_records if attribution_defects is not None
                          else defects.penetration_records)

    # ---- Marker / capture evidence (residuals + recovered-angle deviation) ----
    marker_rules: list[dict[str, Any]] = []
    residual_p95 = float(traj_stats.get("residual_p95_m", 0.0))
    residual_max = float(traj_stats.get("residual_max_m", 0.0))
    jitter_count = int(traj_stats.get("jitter_frame_count", 0))
    ik_p95 = float(ik_stats.get("angle_error_p95_deg", 0.0)) if ik.angle_errors_deg is not None else 0.0
    ik_max = float(ik_stats.get("angle_error_max_deg", 0.0)) if ik.angle_errors_deg is not None else 0.0

    def add_rule(rule_id: str, actual: float, threshold: float, unit: str, fired: bool,
                 detail: str) -> None:
        marker_rules.append({"rule": rule_id, "actual": round(actual, 6),
                             "threshold": threshold, "unit": unit, "fired": bool(fired),
                             "detail": detail})

    add_rule("marker_residual_p95", residual_p95,
             float(config.get("marker_residual_p95_warn_m", 0.015)), "m",
             residual_p95 >= float(config.get("marker_residual_p95_warn_m", 0.015)),
             "95th percentile raw-vs-smoothed marker residual")
    add_rule("marker_residual_max", residual_max,
             float(config.get("marker_residual_max_warn_m", 0.030)), "m",
             residual_max >= float(config.get("marker_residual_max_warn_m", 0.030)),
             "largest single-marker residual (outlier spikes)")
    add_rule("ik_angle_p95", ik_p95,
             float(config.get("ik_p95_warn_deg", 5.0)), "deg",
             ik_p95 >= float(config.get("ik_p95_warn_deg", 5.0)),
             "95th percentile IK-vs-truth joint angle geodesic error")
    add_rule("ik_angle_max", ik_max,
             float(config.get("ik_max_warn_deg", 8.0)), "deg",
             ik_max >= float(config.get("ik_max_warn_deg", 8.0)),
             "maximum IK-vs-truth joint angle error")
    add_rule("jitter_frames", float(jitter_count), 5.0, "frames", jitter_count >= 5,
             "frames whose high-frequency residual exceeds the jitter threshold")

    ik_bad_frames: list[int] = []
    if ik.angle_errors_deg is not None:
        bad_per_frame = (ik.angle_errors_deg >= float(config.get("ik_tolerance_deg", 2.0))).any(axis=1)
        ik_bad_frames = [int(f) for f in np.flatnonzero(bad_per_frame)]

    marker_fired = any(rule["fired"] for rule in marker_rules)
    marker_evidence = {
        "requires_action": marker_fired,
        "action": RECATURE_ACTION if marker_fired else None,
        "metrics": {
            "residual_rms_m": traj_stats.get("residual_rms_m"),
            "residual_p95_m": residual_p95,
            "residual_max_m": residual_max,
            "jitter_frame_count": jitter_count,
            "jitter_frames": traj_stats.get("jitter_frames", []),
            "missing_marker_samples": traj_stats.get("missing_marker_samples", 0),
            "ik_angle_mean_deg": ik_stats.get("angle_error_mean_deg"),
            "ik_angle_p95_deg": ik_p95,
            "ik_angle_max_deg": ik_max,
            "ik_within_tolerance_ratio": ik_stats.get("within_tolerance_ratio"),
            "limit_violation_count": ik_stats.get("limit_violation_count", 0),
            "interp_recon_missing_rmse_m": recon.get("missing_frames_rmse_m"),
            "interp_recon_missing_max_m": recon.get("missing_frames_max_m"),
        },
        "rules": marker_rules,
        "affected_frames": {
            "jitter_frames": traj_stats.get("jitter_frames", []),
            "ik_out_of_tolerance_frames": ik_bad_frames,
            "occlusion_runs_hint": _missing_frame_runs(trajectory),
        },
        "interpretation": (
            "Marker-side evidence: large raw-vs-smoothed residuals, jitter frames and/or "
            "IK angle deviations against embedded truth indicate the capture track "
            "(noise bursts, outliers or long occlusions) must be re-captured/re-marked."
            if marker_fired else
            "Marker-side evidence is within thresholds: the recovered angles agree with "
            "truth and residuals are consistent with measurement noise."
        ),
    }

    # ---- Weight / rig evidence (geometric defects on skinned mesh) ----
    stretch_count = int(weight_stats.get("stretch_record_count", 0))
    penetration_count = int(weight_stats.get("penetration_record_count", 0))
    stretch_edges = weight_stats.get("stretch_edge_ids", [])
    penetration_vertices = weight_stats.get("penetration_vertex_ids", [])
    max_ratio = float(weight_stats.get("max_stretch_ratio", 0.0))
    max_depth = float(weight_stats.get("max_penetration_depth_m", 0.0))
    min_records = int(config.get("min_event_records_for_weight", 6))
    min_vertices = int(config.get("min_event_vertices_for_weight", 3))
    ratio_severe = float(config.get("weight_ratio_severe", 4.0))

    weight_rules = [
        {"rule": "stretch_records", "actual": stretch_count, "threshold": min_records,
         "unit": "edge-frame records", "fired": stretch_count >= min_records,
         "detail": "Over-limit edge stretch events across frames"},
        {"rule": "stretch_ratio_extreme", "actual": round(max_ratio, 3),
         "threshold": ratio_severe,
         "unit": "ratio", "fired": max_ratio >= ratio_severe,
         "detail": "Maximum edge length / rest length (spike signature)"},
        {"rule": "penetration_records", "actual": penetration_count, "threshold": min_records,
         "unit": "vertex-face records", "fired": penetration_count >= min_records,
         "detail": "Vertices crossing non-incident oriented faces"},
        {"rule": "penetration_vertices", "actual": len(penetration_vertices),
         "threshold": min_vertices, "unit": "vertices",
         "fired": len(penetration_vertices) >= min_vertices,
         "detail": "Distinct penetrated vertices"},
    ]
    weight_fired = any(rule["fired"] for rule in weight_rules)

    top_stretch = sorted(weight_records, key=lambda item: item["ratio"], reverse=True)[:12]
    top_penetration = sorted(weight_pen_records, key=lambda item: item["depth_m"], reverse=True)[:12]
    weight_evidence = {
        "requires_action": weight_fired,
        "action": REWORK_WEIGHTS_ACTION if weight_fired else None,
        "attribution_basis": (
            "defects detected on analytic/truth-angle skinning with the delivered weights "
            "(marker/IK errors cannot explain these)"
            if attribution_defects is not None else
            "defects detected on IK-driven skinning (no truth attribution pass)"
        ),
        "metrics": {
            "stretch_record_count": stretch_count,
            "stretch_unique_edge_count": int(defect_stats.get("stretch_unique_edge_count", 0)),
            "stretch_frame_count": int(defect_stats.get("stretch_frame_count", 0)),
            "stretch_frames": defect_stats.get("stretch_frames", []),
            "stretch_edge_ids": stretch_edges,
            "max_stretch_ratio": max_ratio,
            "penetration_record_count": penetration_count,
            "penetration_unique_vertex_count": int(defect_stats.get("penetration_unique_vertex_count", 0)),
            "penetration_frame_count": int(defect_stats.get("penetration_frame_count", 0)),
            "penetration_frames": defect_stats.get("penetration_frames", []),
            "penetration_vertex_ids": penetration_vertices,
            "max_penetration_depth_m": max_depth,
            "observed_ik_pass": {
                "stretch_record_count": int(defect_stats.get("stretch_record_count", 0)),
                "stretch_unique_edge_count": int(defect_stats.get("stretch_unique_edge_count", 0)),
                "max_stretch_ratio": float(defect_stats.get("max_stretch_ratio", 0.0)),
                "penetration_record_count": int(defect_stats.get("penetration_record_count", 0)),
                "penetration_unique_vertex_count": int(defect_stats.get("penetration_unique_vertex_count", 0)),
                "max_penetration_depth_m": float(defect_stats.get("max_penetration_depth_m", 0.0)),
            },
        },
        "rules": weight_rules,
        "top_stretch_edges": [
            {"frame": item["frame"], "edge_id": item["edge_id"],
             "vertex_a": item["vertex_a"], "vertex_b": item["vertex_b"],
             "ratio": round(item["ratio"], 3), "now_length_m": round(item["now_length_m"], 4),
             "primary_joint": item["primary_joint"], "joint_ids": item["joint_ids"]}
            for item in top_stretch
        ],
        "top_penetration_vertices": [
            {"frame": item["frame"], "vertex_id": item["vertex_id"], "face_id": item["face_id"],
             "depth_m": round(item["depth_m"], 4), "primary_joint": item["primary_joint"],
             "joint_ids": item["joint_ids"]}
            for item in top_penetration
        ],
        "interpretation": (
            "Weight-side evidence: geometry measured on the skinned mesh shows stretched "
            "spike edges and/or orientation-based penetration while IK angles agree with "
            "truth, so the delivered skin weights/bindings must be repaired."
            if weight_fired else
            "Weight-side evidence is within thresholds: the skinned mesh has no "
            "over-limit stretch or oriented penetration."
        ),
    }

    actions: list[str] = []
    if marker_fired:
        actions.append(RECATURE_ACTION)
    if weight_fired:
        actions.append(REWORK_WEIGHTS_ACTION)
    if marker_fired and weight_fired:
        verdict = "BOTH"
    elif marker_fired:
        verdict = RECATURE_ACTION
    elif weight_fired:
        verdict = REWORK_WEIGHTS_ACTION
    else:
        verdict = "OK"

    return {
        "segment_id": segment_id,
        "verdict": verdict,
        "actions": actions,
        "marker_evidence": marker_evidence,
        "weight_evidence": weight_evidence,
        "separation_note": (
            "Marker and weight evidence are reported independently; when both fire the "
            "segment needs two distinct remediation workstreams and the numbers above "
            "must not be merged."
            if verdict == "BOTH" else
            "Only one causal stream crossed its thresholds."
        ),
    }


def _missing_frame_runs(trajectory: TrajectoryResult) -> list[dict[str, Any]]:
    counts = trajectory.missing_marker_count
    runs: list[dict[str, Any]] = []
    start = None
    for frame, count in enumerate(counts):
        if count > 0 and start is None:
            start = frame
        if count == 0 and start is not None:
            runs.append({"start_frame": start, "end_frame": frame - 1,
                         "max_missing_markers": int(counts[start:frame].max())})
            start = None
    if start is not None:
        runs.append({"start_frame": start, "end_frame": int(len(counts) - 1),
                     "max_missing_markers": int(counts[start:].max())})
    return runs


def build_aggregate_report(segment_diagnoses: list[dict[str, Any]]) -> dict[str, Any]:
    recapture = []
    rework_weights = []
    mixed = []
    ok = []
    for diagnosis in segment_diagnoses:
        entry = {
            "segment_id": diagnosis["segment_id"],
            "verdict": diagnosis["verdict"],
            "actions": diagnosis["actions"],
            "marker_metrics": diagnosis["marker_evidence"]["metrics"],
            "weight_metrics": diagnosis["weight_evidence"]["metrics"],
        }
        if diagnosis["verdict"] == "OK":
            ok.append(entry)
        if diagnosis["marker_evidence"]["requires_action"]:
            recapture.append({
                "segment_id": diagnosis["segment_id"],
                "reason": "marker_residual_and_ik_deviation",
                "basis": {
                    "fired_rules": [rule for rule in diagnosis["marker_evidence"]["rules"] if rule["fired"]],
                    "metrics": diagnosis["marker_evidence"]["metrics"],
                    "affected_frames": diagnosis["marker_evidence"]["affected_frames"],
                },
            })
        if diagnosis["weight_evidence"]["requires_action"]:
            rework_weights.append({
                "segment_id": diagnosis["segment_id"],
                "reason": "skinned_stretch_and_penetration",
                "basis": {
                    "fired_rules": [rule for rule in diagnosis["weight_evidence"]["rules"] if rule["fired"]],
                    "metrics": diagnosis["weight_evidence"]["metrics"],
                    "top_stretch_edges": diagnosis["weight_evidence"]["top_stretch_edges"],
                    "top_penetration_vertices": diagnosis["weight_evidence"]["top_penetration_vertices"],
                },
            })
        if diagnosis["verdict"] == "BOTH":
            mixed.append({
                "segment_id": diagnosis["segment_id"],
                "marker_part": diagnosis["marker_evidence"],
                "weight_part": diagnosis["weight_evidence"],
            })
    return {
        "summary": {
            "segment_count": len(segment_diagnoses),
            "ok_segments": [item["segment_id"] for item in ok],
            "recapture_marker_segments": [item["segment_id"] for item in recapture],
            "rework_weight_segments": [item["segment_id"] for item in rework_weights],
            "mixed_segments": [item["segment_id"] for item in mixed],
        },
        "recapture_markers": recapture,
        "rework_weights": rework_weights,
        "mixed_with_separate_evidence": mixed,
        "segment_diagnoses": segment_diagnoses,
    }
