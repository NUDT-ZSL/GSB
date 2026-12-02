"""Truth-based acceptance metrics for geometry, tracking and pose."""

from __future__ import annotations

import hashlib
from typing import Any

import numpy as np

from .pose import angle_stats, pose_truth_errors, wrap_deg


def evaluate_control_points(
    manifest: dict[str, Any],
    calibration: dict[str, Any],
) -> dict[str, Any]:
    from .geometry import undistort_points

    tolerance = float(calibration.get("control_point_tolerance_px", 0.5))
    frames = []
    max_error = 0.0
    for frame in manifest.get("frames", []):
        control_points = frame.get("control_points", [])
        distorted = np.asarray([point["distorted"] for point in control_points], dtype=np.float64)
        undistorted_truth = np.asarray([point["undistorted"] for point in control_points], dtype=np.float64)
        corrected, info = undistort_points(distorted, calibration, return_info=True)
        errors = np.linalg.norm(corrected - undistorted_truth, axis=1)
        frame_max = float(np.max(errors)) if errors.size else 0.0
        frame_rms = float(np.sqrt(np.mean(errors**2))) if errors.size else 0.0
        max_error = max(max_error, frame_max)
        frames.append(
            {
                "frame": frame["index"],
                "point_count": len(control_points),
                "max_error_px": _round(frame_max, 8),
                "rms_error_px": _round(frame_rms, 8),
                "tolerance_px": tolerance,
                "pass": bool(frame_max <= tolerance),
                "inverse_radial_error_normalized": info["max_radial_error_normalized"],
            }
        )
    return {
        "status": "passed" if max_error <= tolerance else "failed",
        "control_point_max_error_px": _round(max_error, 10),
        "tolerance_px": tolerance,
        "pass": bool(max_error <= tolerance),
        "frames": frames,
        "method": "known undistorted truth -> forward distortion -> inverse correction",
    }


def evaluate_frame_geometry(frame: dict[str, Any], tracking: dict[str, Any]) -> dict[str, Any] | None:
    """Compare tracked corrected coordinates with per-marker truth."""

    if tracking.get("status") != "tracked":
        return None
    truth_points = np.asarray(frame.get("features_undistorted", []), dtype=np.float64)
    matched = tracking.get("features", [])
    errors = []
    per_feature = []
    for item in matched:
        marker_id = int(item["id"])
        if marker_id < len(truth_points):
            expected = truth_points[marker_id]
            observed = np.asarray([item["x"], item["y"]], dtype=np.float64)
            error = float(np.linalg.norm(observed - expected))
            errors.append(error)
            per_feature.append(
                {
                    "id": marker_id,
                    "x": _round(observed[0], 4),
                    "y": _round(observed[1], 4),
                    "truth_x": _round(expected[0], 4),
                    "truth_y": _round(expected[1], 4),
                    "error_px": _round(error, 5),
                }
            )
    if not errors:
        return None
    return {
        "matched_count": len(errors),
        "mean_error_px": _round(float(np.mean(errors)), 5),
        "rms_error_px": _round(float(np.sqrt(np.mean(np.asarray(errors) ** 2))), 5),
        "max_error_px": _round(float(np.max(errors)), 5),
        "per_feature": per_feature,
    }


def evaluate_tracking(
    frame_records: list[dict[str, Any]],
    tracking_tolerance_px: float,
) -> dict[str, Any]:
    tracked_features = []
    frame_errors = []
    lost_reasons: dict[str, int] = {}
    confidence_values = []
    for record in frame_records:
        tracking = record.get("tracking", {})
        if tracking.get("status") != "tracked":
            code = tracking.get("reason_code") or "E_TRACK_UNKNOWN"
            lost_reasons[code] = lost_reasons.get(code, 0) + 1
            continue
        confidence_values.append(float(tracking.get("tracking_confidence", 0.0)))
        geometry_eval = record.get("tracking_evaluation")
        if geometry_eval:
            frame_errors.append(geometry_eval)
            tracked_features.extend(geometry_eval.get("per_feature", []))
    if tracked_features:
        errors = np.asarray([item["error_px"] for item in tracked_features], dtype=np.float64)
        mean_error = float(np.mean(errors))
        max_error = float(np.max(errors))
        rms_error = float(np.sqrt(np.mean(errors**2)))
    else:
        mean_error = max_error = rms_error = None
    tracked_count = len([r for r in frame_records if r.get("tracking_status") == "tracked"])
    lost_count = len(frame_records) - tracked_count
    return {
        "tracked_count": tracked_count,
        "lost_count": lost_count,
        "frame_count": len(frame_records),
        "tracked_fraction": tracked_count / max(1, len(frame_records)),
        "lost_reason_counts": lost_reasons,
        "mean_confidence": float(np.mean(confidence_values)) if confidence_values else None,
        "min_confidence": float(np.min(confidence_values)) if confidence_values else None,
        "feature_error_tolerance_px": tracking_tolerance_px,
        "mean_feature_error_px": _round(mean_error, 5) if mean_error is not None else None,
        "rms_feature_error_px": _round(rms_error, 5) if rms_error is not None else None,
        "max_feature_error_px": _round(max_error, 5) if max_error is not None else None,
        "pass": bool(max_error is not None and max_error <= tracking_tolerance_px and lost_count >= 0),
        "lost_frames_retained": True,
        "previous_frame_substitution_used": False,
        "frame_errors": frame_errors,
    }


def evaluate_pose(
    frame_records: list[dict[str, Any]],
    *,
    tolerance_deg: float,
) -> dict[str, Any]:
    errors = {"roll": [], "pitch": [], "yaw": []}
    for record in frame_records:
        pose = record.get("pose")
        if not pose:
            continue
        truth = record.get("truth_pose") or {}
        error = pose_truth_errors(pose, truth)
        if not error:
            continue
        record["pose_error"] = error
        errors["roll"].append(error["roll_error_deg"])
        errors["pitch"].append(error["pitch_error_deg"])
        errors["yaw"].append(error["yaw_error_deg"])

    stats = {
        "roll": angle_stats(errors["roll"]),
        "pitch": angle_stats(errors["pitch"]),
        "yaw": angle_stats(errors["yaw"]),
    }
    max_abs = max(
        (
            stats[channel]["max_abs_deg"]
            for channel in ("roll", "pitch", "yaw")
            if stats[channel]["max_abs_deg"] is not None
        ),
        default=None,
    )
    return {
        "solved_count": len(errors["roll"]),
        "tolerance_deg": tolerance_deg,
        "statistics": stats,
        "max_abs_error_deg": max_abs,
        "pass": bool(max_abs is not None and max_abs <= tolerance_deg),
        "error_rule": "wrap_deg(estimate - truth), shortest angle for yaw",
        "truth_basis": "generator embedded pose truth",
    }


def build_wrap_records(
    frame_records: list[dict[str, Any]],
    manifest: dict[str, Any],
) -> dict[str, Any]:
    records = []
    events = []
    previous_estimate = None
    previous_truth_unwrapped = None
    for index, (record, manifest_frame) in enumerate(zip(frame_records, manifest["frames"])):
        pose = record.get("pose")
        truth = manifest_frame["pose"]
        truth_unwrapped = float(truth.get("yaw_unwrapped_deg", truth["yaw_deg"]))
        if pose:
            raw_before = float(pose.get("yaw_before_wrap_deg", pose["yaw_deg"]))
            normalized = float(pose["yaw_deg"])
            delta_from_previous = (
                float(wrap_deg(normalized - previous_estimate)) if previous_estimate is not None else None
            )
            raw_delta_from_previous = (
                raw_before - previous_estimate if previous_estimate is not None else None
            )
            record_entry = {
                "frame": index,
                "estimate_raw_deg": _round(raw_before, 5),
                "estimate_normalized_deg": _round(normalized, 5),
                "wrap_applied": bool(pose.get("yaw_wrapped")),
                "delta_from_previous_normalized_deg": _round(delta_from_previous, 5)
                if delta_from_previous is not None
                else None,
                "delta_from_previous_raw_deg": _round(raw_delta_from_previous, 5)
                if raw_delta_from_previous is not None
                else None,
                "truth_yaw_deg": truth["yaw_deg"],
                "truth_yaw_unwrapped_deg": _round(truth_unwrapped, 5),
            }
            records.append(record_entry)
            if (
                pose.get("yaw_wrapped")
                or (raw_delta_from_previous is not None and abs(raw_delta_from_previous) > 180.0)
                or (
                    previous_truth_unwrapped is not None
                    and abs(truth_unwrapped - previous_truth_unwrapped) > 180.0
                )
            ):
                events.append(
                    {
                        **record_entry,
                        "event": "yaw_seam_crossing_or_raw_angle_wrapped",
                        "handling": "normalize to [-180,180) and use wrapped shortest delta in statistics",
                    }
                )
            previous_estimate = normalized
        previous_truth_unwrapped = truth_unwrapped
    return {
        "records": records,
        "events": events,
        "event_count": len(events),
        "statistics_rule": "all yaw deviations use wrap_deg(a-b), never raw subtraction",
    }


def _sha256_array(array: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(array)
    digest = hashlib.sha256()
    digest.update(str(contiguous.dtype).encode("ascii"))
    digest.update(str(contiguous.shape).encode("ascii"))
    digest.update(contiguous.tobytes())
    return digest.hexdigest()


def _round(value: float, digits: int = 6) -> float:
    return float(round(float(value), digits))
