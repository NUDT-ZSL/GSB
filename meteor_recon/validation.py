"""Truth-based evaluation and quality attribution for accepted pairs."""

from __future__ import annotations

from collections import Counter
from typing import Any, Mapping

import numpy as np

from .generator import meteor_position
from .trajectory import enu_direction_to_azimuth_altitude


def _observation_index(station: Mapping[str, Any]) -> dict[tuple[int, str], dict[str, Any]]:
    index: dict[tuple[int, str], dict[str, Any]] = {}
    for observation in station["observations"]:
        if observation["rendered"]:
            index[
                (int(observation["frame_index"]), str(observation["meteor_id"]))
            ] = observation
    return index


def candidate_truth_event(
    candidate: Mapping[str, Any],
    station: Mapping[str, Any],
    *,
    pixel_tolerance_px: float = 2.5,
) -> dict[str, Any]:
    """Assign a truth event to a detected candidate using rendered truth pixels."""

    index = _observation_index(station)
    counts: Counter[str] = Counter()
    distances: list[float] = []
    for point in candidate["points"]:
        frame = int(point["frame_index"])
        candidates = []
        for (obs_frame, meteor_id), observation in index.items():
            if obs_frame != frame:
                continue
            uv = np.asarray(observation["pixel_uv"], dtype=float)
            distance = float(
                np.hypot(
                    uv[0] - float(point["pixel_u"]),
                    uv[1] - float(point["pixel_v"]),
                )
            )
            candidates.append((distance, meteor_id))
        if not candidates:
            continue
        distance, meteor_id = min(candidates, key=lambda item: item[0])
        if distance <= pixel_tolerance_px:
            counts[meteor_id] += 1
            distances.append(distance)
    total = len(candidate["points"])
    if counts:
        meteor_id, matched = counts.most_common(1)[0]
        return {
            "meteor_id": meteor_id,
            "matched_point_count": int(matched),
            "point_count": total,
            "matched_fraction": round(float(matched / max(total, 1)), 9),
            "mean_truth_pixel_distance_px": round(float(np.mean(distances)), 9),
        }
    return {
        "meteor_id": None,
        "matched_point_count": 0,
        "point_count": total,
        "matched_fraction": 0.0,
        "mean_truth_pixel_distance_px": None,
    }


def _truth_snapshot(
    meteor: Mapping[str, Any], true_time_s: float
) -> tuple[np.ndarray, np.ndarray]:
    position, velocity, _ = meteor_position(meteor, true_time_s)
    return position, velocity


def _point_truth(
    point: Mapping[str, Any],
    meteor: Mapping[str, Any],
    station_a: Mapping[str, Any],
    station_b: Mapping[str, Any],
) -> dict[str, Any]:
    obs_index_a = _observation_index(station_a)
    obs_index_b = _observation_index(station_b)
    event_id = str(meteor["id"])
    anchor = None
    basis = None
    frame_a = point.get("nearest_frame_station_A")
    frame_b = point.get("nearest_frame_station_B")
    if (
        frame_a is not None
        and not point.get("interpolated_station_A", True)
        and (int(frame_a), event_id) in obs_index_a
    ):
        anchor = obs_index_a[(int(frame_a), event_id)]
        basis = "station_A_frame"
    elif (
        frame_b is not None
        and not point.get("interpolated_station_B", True)
        and (int(frame_b), event_id) in obs_index_b
    ):
        anchor = obs_index_b[(int(frame_b), event_id)]
        basis = "station_B_frame"
    elif (frame_a is not None) and (int(frame_a), event_id) in obs_index_a:
        anchor = obs_index_a[(int(frame_a), event_id)]
        basis = "station_A_nearest_frame"
    elif (frame_b is not None) and (int(frame_b), event_id) in obs_index_b:
        anchor = obs_index_b[(int(frame_b), event_id)]
        basis = "station_B_nearest_frame"
    if anchor is None:
        true_time = float(point["time_s"]) - float(
            station_a.get("timestamp_offset_ms", 0.0)
        ) / 1000.0
        basis = "canonical_time_with_station_A_offset"
    else:
        true_time = float(anchor["true_time_s"])
    truth_position, truth_velocity = _truth_snapshot(meteor, true_time)
    error = float(
        np.linalg.norm(
            np.asarray(point["position_enu_m"], dtype=float) - truth_position
        )
    )
    return {
        "truth_time_s": round(true_time, 12),
        "truth_time_basis": basis,
        "truth_position_enu_m": [round(float(x), 6) for x in truth_position],
        "truth_velocity_enu_mps": [round(float(x), 6) for x in truth_velocity],
        "point_error_m": round(error, 6),
    }


def evaluate_pair_truth(
    *,
    pair: Mapping[str, Any],
    points: list[dict[str, Any]],
    candidate_a: Mapping[str, Any],
    candidate_b: Mapping[str, Any],
    station_a: Mapping[str, Any],
    station_b: Mapping[str, Any],
    truth: Mapping[str, Any],
    verification: Mapping[str, Any] | None = None,
    position_rms_limit_m: float = 50.0,
    position_max_limit_m: float = 120.0,
    direction_limit_deg: float = 0.5,
    time_residual_limit_ms: float = 5.0,
    relative_depth_uncertainty_limit: float = 0.02,
) -> dict[str, Any]:
    label_a = candidate_truth_event(candidate_a, station_a)
    label_b = candidate_truth_event(candidate_b, station_b)
    event_a = label_a["meteor_id"]
    event_b = label_b["meteor_id"]
    pairing_mismatch = bool(event_a is not None and event_b is not None and event_a != event_b)
    truth_event_id = event_a or event_b
    meteors = {str(meteor["id"]): meteor for meteor in truth["meteors"]}
    if truth_event_id is None or truth_event_id not in meteors:
        return {
            "available": False,
            "reason": "candidate could not be associated with truth event",
            "candidate_truth_labels": {"A": label_a, "B": label_b},
        }
    meteor = meteors[truth_event_id]

    enriched_points = []
    for point in points:
        enriched = dict(point)
        enriched.update(_point_truth(point, meteor, station_a, station_b))
        enriched_points.append(enriched)

    accepted = [point for point in enriched_points if point["accepted"]]
    errors = np.asarray([point["point_error_m"] for point in accepted], dtype=float)
    interpolated = [
        point
        for point in accepted
        if point.get("interpolated_station_A")
        or point.get("interpolated_station_B")
    ]
    exact = [
        point
        for point in accepted
        if not point.get("interpolated_station_A")
        and not point.get("interpolated_station_B")
    ]
    interp_rms = (
        float(np.sqrt(np.mean([point["point_error_m"] ** 2 for point in interpolated])))
        if interpolated
        else None
    )
    exact_rms = (
        float(
            np.sqrt(
                np.mean([point["point_error_m"] ** 2 for point in exact])
            )
        )
        if exact
        else None
    )
    position_rms = float(np.sqrt(np.mean(errors**2)) if len(errors) else float("nan"))
    position_max = float(np.max(errors)) if len(errors) else float("nan")

    trajectory = pair.get("trajectory", {})
    true_velocity_direction = np.asarray(meteor["velocity_enu_mps"], dtype=float)
    true_velocity_direction /= np.linalg.norm(true_velocity_direction)
    true_radiant = -true_velocity_direction
    true_radiant_azimuth, true_radiant_altitude = enu_direction_to_azimuth_altitude(
        true_radiant
    )
    direction_error_deg = None
    velocity_magnitude_error_mps = None
    if trajectory.get("fitted"):
        fitted_direction = np.asarray(
            trajectory["velocity_direction_unit_enu"], dtype=float
        )
        cosine = float(
            np.clip(np.dot(fitted_direction, true_velocity_direction), -1, 1)
        )
        direction_error_deg = float(np.rad2deg(np.arccos(cosine)))
        velocity_magnitude_error_mps = float(
            trajectory["velocity_magnitude_mps"]
            - np.linalg.norm(np.asarray(meteor["velocity_enu_mps"], dtype=float))
        )

    expected_offset_ms = float(station_b.get("timestamp_offset_ms", 0.0)) - float(
        station_a.get("timestamp_offset_ms", 0.0)
    )
    observed_offset_ms = float(pair.get("time_delta_ms", 0.0))
    time_residual_ms = abs(observed_offset_ms - expected_offset_ms)
    rejected = [point for point in enriched_points if not point["accepted"]]
    ray_angles = [point["ray_angle_deg"] for point in accepted]
    min_ray_angle = float(np.min(ray_angles)) if ray_angles else None
    relative_uncertainties = [
        point["relative_depth_uncertainty"]
        for point in accepted
        if point.get("relative_depth_uncertainty") is not None
    ]
    max_relative_uncertainty = (
        float(np.max(relative_uncertainties)) if relative_uncertainties else None
    )
    parallax_rejection = any(
        "parallax_too_small" in point["rejection_reasons"] for point in rejected
    )
    insufficient_parallax = bool(
        parallax_rejection
        or (min_ray_angle is not None and min_ray_angle < 1.0)
        or (
            max_relative_uncertainty is not None
            and max_relative_uncertainty > relative_depth_uncertainty_limit
        )
    )
    geometry_rejection = any(
        reason.startswith("negative_depth")
        or reason.startswith("behind_camera")
        or reason == "reprojection_error_exceeds_limit"
        for point in rejected
        for reason in point["rejection_reasons"]
    )

    causes: list[str] = []
    if pairing_mismatch:
        causes.append("pairing_mismatch")
    if time_residual_ms > time_residual_limit_ms:
        causes.append("time_bias")
    if interpolated:
        causes.append("missing_frame_interpolation")
    if insufficient_parallax:
        causes.append("insufficient_parallax")
    if geometry_rejection:
        causes.append("negative_or_inconsistent_depth")

    low_quality_reasons: list[str] = []
    if pairing_mismatch:
        low_quality_reasons.append("pairing_mismatch")
    if time_residual_ms > time_residual_limit_ms:
        low_quality_reasons.append("uncorrected_time_bias")
    if len(accepted) == 0:
        low_quality_reasons.append("no_accepted_triangulation_points")
    elif position_rms > position_rms_limit_m:
        low_quality_reasons.append("trajectory_position_error_exceeds_limit")
    if len(errors) and position_max > position_max_limit_m:
        low_quality_reasons.append("point_error_exceeds_limit")
    if direction_error_deg is not None and direction_error_deg > direction_limit_deg:
        low_quality_reasons.append("direction_error_exceeds_limit")
    if not trajectory.get("fitted"):
        low_quality_reasons.append("trajectory_fit_failed")
    elif not trajectory.get("trusted"):
        low_quality_reasons.append("trajectory_fit_untrusted")
    if rejected:
        low_quality_reasons.append("rejected_triangulation_points")
    if insufficient_parallax:
        low_quality_reasons.append("insufficient_parallax")
    if (
        interpolated
        and interp_rms is not None
        and interp_rms > position_rms_limit_m
    ):
        low_quality_reasons.append("missing_frame_interpolation_bias")
    if verification and not verification.get("passed", False):
        low_quality_reasons.append("independent_recompute_mismatch")

    return {
        "available": True,
        "truth_event_id": truth_event_id,
        "candidate_truth_labels": {"A": label_a, "B": label_b},
        "pairing_truth_consistent": not pairing_mismatch,
        "point_count_total": len(enriched_points),
        "point_count_accepted": len(accepted),
        "point_count_rejected": len(rejected),
        "trajectory_position_error_rms_m": round(position_rms, 6)
        if np.isfinite(position_rms)
        else None,
        "trajectory_position_error_max_m": round(position_max, 6)
        if np.isfinite(position_max)
        else None,
        "direction_error_deg": round(direction_error_deg, 9)
        if direction_error_deg is not None
        else None,
        "velocity_magnitude_error_mps": round(velocity_magnitude_error_mps, 6)
        if velocity_magnitude_error_mps is not None
        else None,
        "true_velocity_direction_unit_enu": [
            round(float(x), 12) for x in true_velocity_direction
        ],
        "true_radiant_direction_unit_enu": [
            round(float(x), 12) for x in true_radiant
        ],
        "true_radiant_azimuth_deg": round(true_radiant_azimuth, 9),
        "true_radiant_altitude_deg": round(true_radiant_altitude, 9),
        "timestamp": {
            "expected_station_B_minus_A_offset_ms": round(expected_offset_ms, 9),
            "estimated_station_B_minus_A_offset_ms": round(observed_offset_ms, 9),
            "correction_residual_ms": round(time_residual_ms, 9),
            "residual_limit_ms": round(float(time_residual_limit_ms), 9),
        },
        "missing_frame_interpolation": {
            "detected": bool(interpolated),
            "interpolated_point_count": len(interpolated),
            "exact_point_count": len(exact),
            "interpolated_error_rms_m": round(interp_rms, 6)
            if interp_rms is not None
            else None,
            "exact_error_rms_m": round(exact_rms, 6)
            if exact_rms is not None
            else None,
        },
        "parallax": {
            "minimum_accepted_ray_angle_deg": round(min_ray_angle, 9)
            if min_ray_angle is not None
            else None,
            "maximum_relative_depth_uncertainty": round(
                max_relative_uncertainty, 9
            )
            if max_relative_uncertainty is not None
            else None,
            "insufficient": insufficient_parallax,
            "rejected_point_count": sum(
                1
                for point in rejected
                if "parallax_too_small" in point["rejection_reasons"]
            ),
        },
        "rejected_points": [
            {
                "point_id": point["point_id"],
                "time_s": point["time_s"],
                "reasons": point["rejection_reasons"],
                "ray_angle_deg": point["ray_angle_deg"],
                "ray_parameter_station_A_m": point["ray_parameter_station_A_m"],
                "ray_parameter_station_B_m": point["ray_parameter_station_B_m"],
            }
            for point in rejected
        ],
        "attribution_factors": causes,
        "low_quality": bool(low_quality_reasons),
        "low_quality_reasons": low_quality_reasons,
        "thresholds": {
            "position_rms_limit_m": round(float(position_rms_limit_m), 6),
            "position_max_limit_m": round(float(position_max_limit_m), 6),
            "direction_limit_deg": round(float(direction_limit_deg), 9),
            "time_residual_limit_ms": round(float(time_residual_limit_ms), 9),
            "relative_depth_uncertainty_limit": round(
                float(relative_depth_uncertainty_limit), 12
            ),
        },
        "per_point_truth": enriched_points,
    }


def summarize_low_quality(pair_validations: list[Mapping[str, Any]]) -> dict[str, Any]:
    flagged = []
    for validation in pair_validations:
        if validation.get("available") and validation.get("low_quality"):
            flagged.append(
                {
                    "pair_id": validation.get("pair_id"),
                    "truth_event_id": validation.get("truth_event_id"),
                    "reasons": validation.get("low_quality_reasons", []),
                    "position_error_rms_m": validation.get(
                        "trajectory_position_error_rms_m"
                    ),
                    "direction_error_deg": validation.get("direction_error_deg"),
                }
            )
    return {
        "low_quality_pair_count": len(flagged),
        "low_quality_pairs": flagged,
        "clean_pair_count": sum(
            1
            for validation in pair_validations
            if validation.get("available") and not validation.get("low_quality")
        ),
    }
