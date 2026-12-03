"""Per-frame scoring for completed frames and segment verdicts."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np

from .config import CompletionParams
from .detect import DetectedSegment
from .features import estimate_motion_condition
from .imaging import (
    angle_between_vectors,
    foreground_mask,
    mean_abs_frame_diff,
    texture_distance,
)
from .flow import aggregate_motion

FlowFn = Callable[[np.ndarray, np.ndarray], np.ndarray]

VERDICT_PASS = "pass"
VERDICT_SUSPICIOUS = "suspicious"


def direction_consistency_angle(
    measured: tuple[float, float] | np.ndarray,
    expected: tuple[float, float] | np.ndarray,
) -> float:
    """Angle between motion vectors, with a missing-motion penalty.

    A near-zero measured vector against a clearly moving expected vector is
    treated as a 180 degree direction failure (the expected motion is absent).
    """
    measured_arr = np.asarray(measured, dtype=np.float64).reshape(-1)[:2]
    expected_arr = np.asarray(expected, dtype=np.float64).reshape(-1)[:2]
    measured_speed = float(np.hypot(measured_arr[0], measured_arr[1]))
    expected_speed = float(np.hypot(expected_arr[0], expected_arr[1]))
    if expected_speed < 0.5 and measured_speed < 0.5:
        return 0.0
    if expected_speed < 0.5:
        return angle_between_vectors(measured_arr, expected_arr)
    if measured_speed < max(0.6, 0.35 * expected_speed):
        return 180.0
    return angle_between_vectors(measured_arr, expected_arr)


@dataclass
class CompletionResult:
    segment: DetectedSegment
    completed: np.ndarray
    frame_scores: list[dict[str, Any]] = field(default_factory=list)
    anomaly_frames: list[int] = field(default_factory=list)
    verdict: str = VERDICT_PASS
    boundary: dict[str, Any] = field(default_factory=dict)
    motion_condition: dict[str, Any] = field(default_factory=dict)
    pixel_range: dict[str, Any] = field(default_factory=dict)
    flow_backend: str = "lucas_kanade_pyramid"

    def score_payload(self) -> dict[str, Any]:
        return {
            "flow_backend": self.flow_backend,
            "frame_scores": self.frame_scores,
            "anomaly_frames": self.anomaly_frames,
            "verdict": self.verdict,
            "boundary_continuity": self.boundary,
            "pixel_range": self.pixel_range,
            "expected_motion": self.motion_condition.get("v_fused"),
        }


def _boundary_continuity(
    frames: np.ndarray,
    recon: np.ndarray,
    segment: DetectedSegment,
    background: np.ndarray,
    params: CompletionParams,
) -> dict[str, Any]:
    before_intact = frames[segment.start - 1]
    after_intact = frames[segment.end + 1]
    first_completed = recon[segment.start]
    last_completed = recon[segment.end]

    def static_mae(frame_a: np.ndarray, frame_b: np.ndarray) -> float:
        fg_a = foreground_mask(frame_a, background, params.fg_color_dist)
        fg_b = foreground_mask(frame_b, background, params.fg_color_dist)
        static = ~(fg_a | fg_b)
        if not np.any(static):
            return float("nan")
        diff = np.abs(frame_a.astype(np.int16) - frame_b.astype(np.int16)).mean(axis=2)
        return float(np.mean(diff[static]))

    before_full = mean_abs_frame_diff(first_completed, before_intact)
    after_full = mean_abs_frame_diff(last_completed, after_intact)
    before_static = static_mae(first_completed, before_intact)
    after_static = static_mae(last_completed, after_intact)
    ok = bool(
        np.isfinite(before_static) and np.isfinite(after_static)
        and before_static < 1.0 and after_static < 1.0
    )
    return {
        "junction_before_full_mae": before_full,
        "junction_after_full_mae": after_full,
        "junction_before_static_mae": before_static,
        "junction_after_static_mae": after_static,
        "boundary_continuity_ok": ok,
        "static_mae_tolerance": 1.0,
    }


def score_completion(
    frames: np.ndarray,
    mask: np.ndarray,
    segment: DetectedSegment,
    completed: np.ndarray,
    params: CompletionParams,
    flow_fn: FlowFn,
    background: np.ndarray,
    flow_backend: str = "lucas_kanade_pyramid",
) -> CompletionResult:
    """Score every completed frame and produce the segment verdict."""
    frames = np.asarray(frames)
    mask_arr = np.asarray(mask)
    completed = np.asarray(completed)
    expected = estimate_motion_condition(
        frames, mask_arr, segment, params, flow_fn, background=background
    )
    ref_vector = np.array(
        [expected["v_fused"]["dx"], expected["v_fused"]["dy"]], dtype=np.float64
    )
    before_vector = np.array(
        [expected["v_before"]["dx"], expected["v_before"]["dy"]], dtype=np.float64
    )
    after_vector = np.array(
        [expected["v_after"]["dx"], expected["v_after"]["dy"]], dtype=np.float64
    )

    recon = frames.copy()
    recon[segment.start:segment.end + 1] = completed

    # Unique adjacent-pair flows along the reconstructed timeline. Pair index i
    # connects recon[i] -> recon[i+1], for i in [start-1, end].
    pair_aggregates: dict[int, tuple[float, float, int]] = {}
    for pair_index in range(segment.start - 1, segment.end + 1):
        flow = flow_fn(recon[pair_index], recon[pair_index + 1])
        support = foreground_mask(
            recon[pair_index], background, params.fg_color_dist
        )
        pair_aggregates[pair_index] = aggregate_motion(flow, support)

    ref_frames = [frames[i] for i in segment.before_refs + segment.after_refs]
    frame_scores: list[dict[str, Any]] = []
    anomaly_frames: list[int] = []

    for local_index, global_frame in enumerate(
        range(segment.start, segment.end + 1), start=1
    ):
        prev_dx, prev_dy, prev_count = pair_aggregates[global_frame - 1]
        next_dx, next_dy, next_count = pair_aggregates[global_frame]

        angle_prev = direction_consistency_angle((prev_dx, prev_dy), ref_vector)
        angle_next = direction_consistency_angle((next_dx, next_dy), ref_vector)

        # Direct comparison with the intact flank evidence at the junctions.
        angle_vs_before: float | None = None
        angle_vs_after: float | None = None
        if global_frame == segment.start:
            angle_vs_before = direction_consistency_angle(
                (prev_dx, prev_dy), before_vector
            )
        if global_frame == segment.end:
            angle_vs_after = direction_consistency_angle(
                (next_dx, next_dy), after_vector
            )
        flank_angles = [a for a in (angle_vs_before, angle_vs_after) if a is not None]
        flow_angle = float(max([angle_prev, angle_next, *flank_angles]))
        flow_flag = flow_angle > float(params.angle_tol_deg)

        dist_prev = texture_distance(recon[global_frame], recon[global_frame - 1])
        dist_next = texture_distance(recon[global_frame], recon[global_frame + 1])
        dist_to_refs = float(
            np.mean([texture_distance(recon[global_frame], ref) for ref in ref_frames])
        )
        texture_diff = float(max(dist_prev, dist_next))
        texture_flag = texture_diff > float(params.texture_diff_threshold)

        reasons: list[str] = []
        if flow_flag:
            reasons.append("flow_direction")
        if texture_flag:
            reasons.append("texture_continuity")
        is_anomaly = bool(flow_flag or texture_flag)
        if is_anomaly:
            anomaly_frames.append(int(global_frame))

        frame_scores.append(
            {
                "global_frame": int(global_frame),
                "local_index": int(local_index),
                "is_completed": True,
                "flow": {
                    "prev_pair_dx": round(prev_dx, 4),
                    "prev_pair_dy": round(prev_dy, 4),
                    "prev_support_pixels": prev_count,
                    "next_pair_dx": round(next_dx, 4),
                    "next_pair_dy": round(next_dy, 4),
                    "next_support_pixels": next_count,
                    "expected_dx": round(float(ref_vector[0]), 4),
                    "expected_dy": round(float(ref_vector[1]), 4),
                },
                "flow_direction": {
                    "angle_prev_deg": round(angle_prev, 3),
                    "angle_next_deg": round(angle_next, 3),
                    "angle_vs_before_flank_deg": (
                        round(angle_vs_before, 3) if angle_vs_before is not None else None
                    ),
                    "angle_vs_after_flank_deg": (
                        round(angle_vs_after, 3) if angle_vs_after is not None else None
                    ),
                    "max_angle_deg": round(flow_angle, 3),
                    "angle_tol_deg": float(params.angle_tol_deg),
                    "flag": flow_flag,
                },
                "texture": {
                    "dist_to_prev": round(dist_prev, 4),
                    "dist_to_next": round(dist_next, 4),
                    "dist_to_reference_mean": round(dist_to_refs, 4),
                    "texture_diff": round(texture_diff, 4),
                    "threshold": float(params.texture_diff_threshold),
                    "flag": texture_flag,
                },
                "anomaly": is_anomaly,
                "reasons": reasons,
            }
        )

    boundary = _boundary_continuity(frames, recon, segment, background, params)
    verdict = VERDICT_SUSPICIOUS if anomaly_frames else VERDICT_PASS
    return CompletionResult(
        segment=segment,
        completed=completed,
        frame_scores=frame_scores,
        anomaly_frames=sorted(anomaly_frames),
        verdict=verdict,
        boundary=boundary,
        motion_condition=expected,
        flow_backend=flow_backend,
    )


def compare_completions(
    start_frame: int,
    completed_a: np.ndarray,
    scores_a: list[dict[str, Any]],
    anomalies_a: list[int],
    completed_b: np.ndarray,
    scores_b: list[dict[str, Any]],
    anomalies_b: list[int],
    score_tolerance: float = 1e-9,
) -> dict[str, Any]:
    """Compare two completion runs; locate the first inconsistent frame."""
    completed_a = np.asarray(completed_a)
    completed_b = np.asarray(completed_b)
    diff_summary: dict[str, Any] = {
        "pixel_shape_equal": bool(completed_a.shape == completed_b.shape),
        "score_count_equal": bool(len(scores_a) == len(scores_b)),
        "anomaly_lists_equal": bool(anomalies_a == anomalies_b),
    }
    first_mismatch_local: int | None = None
    mismatch_kind: str | None = None
    details: list[dict[str, Any]] = []

    if completed_a.shape == completed_b.shape:
        frame_pixel_diff = np.any(completed_a != completed_b, axis=(1, 2, 3))
        mismatch_locals = np.where(frame_pixel_diff)[0]
        if mismatch_locals.size:
            first_mismatch_local = int(mismatch_locals[0])
            mismatch_kind = "pixels"
            local = first_mismatch_local
            max_diff = int(np.max(np.abs(
                completed_a[local].astype(np.int16) - completed_b[local].astype(np.int16)
            )))
            changed_pixels = int(np.count_nonzero(completed_a[local] != completed_b[local]))
            details.append(
                {
                    "kind": "pixels",
                    "local_index": local + 1,
                    "global_frame": int(start_frame + local),
                    "max_pixel_value_diff": max_diff,
                    "changed_pixel_count": changed_pixels,
                }
            )
    else:
        first_mismatch_local = 0
        mismatch_kind = "shape"
        details.append({"kind": "shape", "shape_a": list(completed_a.shape), "shape_b": list(completed_b.shape)})

    score_fields = ("flow_direction", "texture", "flow")
    for index in range(min(len(scores_a), len(scores_b))):
        if first_mismatch_local is not None and index >= first_mismatch_local:
            break
        score_a = scores_a[index]
        score_b = scores_b[index]
        field_diffs: list[dict[str, Any]] = []
        for field_name in score_fields:
            value_a = score_a.get(field_name, {})
            value_b = score_b.get(field_name, {})
            for key in set(value_a) | set(value_b):
                left = value_a.get(key)
                right = value_b.get(key)
                if isinstance(left, float) or isinstance(right, float):
                    try:
                        delta = abs(float(left) - float(right))
                    except (TypeError, ValueError):
                        delta = 0.0 if left == right else 1.0
                    if delta > score_tolerance:
                        field_diffs.append(
                            {"field": f"{field_name}.{key}", "run_a": left, "run_b": right, "abs_diff": delta}
                        )
                elif left != right:
                    field_diffs.append(
                        {"field": f"{field_name}.{key}", "run_a": left, "run_b": right}
                    )
        if score_a.get("anomaly") != score_b.get("anomaly"):
            field_diffs.append(
                {"field": "anomaly", "run_a": score_a.get("anomaly"), "run_b": score_b.get("anomaly")}
            )
        if field_diffs and first_mismatch_local is None:
            first_mismatch_local = index
            mismatch_kind = "scores"
            details.append(
                {
                    "kind": "scores",
                    "local_index": index + 1,
                    "global_frame": int(start_frame + index),
                    "field_diffs": field_diffs[:12],
                    "field_diff_count": len(field_diffs),
                }
            )

    if anomalies_a != anomalies_b and first_mismatch_local is None:
        first_mismatch_local = 0
        mismatch_kind = "anomaly_flags"
        details.append({"kind": "anomaly_flags", "run_a": anomalies_a, "run_b": anomalies_b})

    consistent = first_mismatch_local is None and diff_summary["anomaly_lists_equal"]
    first_global = (
        int(start_frame + first_mismatch_local) if first_mismatch_local is not None else None
    )
    summary_text = (
        "两次补全的帧序列、逐帧评分与异常标记完全一致"
        if consistent
        else f"首次不一致位于原视频帧 {first_global}（{mismatch_kind}），共记录 {len(details)} 类差异"
    )
    return {
        "consistent": bool(consistent),
        "first_mismatch_local_index": first_mismatch_local,
        "first_mismatch_frame": first_global,
        "mismatch_kind": mismatch_kind,
        "diff_summary": diff_summary,
        "details": details,
        "summary": summary_text,
        "score_tolerance": score_tolerance,
    }
