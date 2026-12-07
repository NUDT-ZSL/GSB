"""Temporal, angular and geometric cross-station candidate association."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np

from .camera import camera_center, pixel_to_ray, project_point
from .triangulate import closest_ray_solution


def _track_times(candidate: Mapping[str, Any]) -> np.ndarray:
    return np.asarray(
        [float(point["recorded_time_s"]) for point in candidate["points"]],
        dtype=float,
    )


def _track_pixels(candidate: Mapping[str, Any]) -> np.ndarray:
    return np.asarray(
        [
            [float(point["pixel_u"]), float(point["pixel_v"])]
            for point in candidate["points"]
        ],
        dtype=float,
    )


def interpolate_pixel(
    candidate: Mapping[str, Any], time_s: float
) -> tuple[np.ndarray | None, bool, int | None, float | None]:
    """Interpolate a candidate's pixel path at a recorded timestamp.

    Returns ``(uv, interpolated, nearest_frame, nearest_time_residual_s)``.
    Extrapolation is never performed.
    """

    times = _track_times(candidate)
    pixels = _track_pixels(candidate)
    if not (times[0] <= float(time_s) <= times[-1]):
        return None, False, None, None
    nearest_index = int(np.argmin(np.abs(times - float(time_s))))
    nearest_residual = float(abs(times[nearest_index] - float(time_s)))
    nearest_frame = int(candidate["points"][nearest_index]["frame_index"])
    if nearest_residual <= 1e-9:
        return pixels[nearest_index].copy(), False, nearest_frame, nearest_residual
    right = int(np.searchsorted(times, float(time_s), side="right"))
    if right <= 0 or right >= len(times):
        return pixels[nearest_index].copy(), True, nearest_frame, nearest_residual
    left = right - 1
    dt = times[right] - times[left]
    if dt <= 0.0:
        return pixels[nearest_index].copy(), True, nearest_frame, nearest_residual
    weight = (float(time_s) - times[left]) / dt
    uv = pixels[left] * (1.0 - weight) + pixels[right] * weight
    return uv, True, nearest_frame, nearest_residual


def _ray_at(
    candidate: Mapping[str, Any],
    camera: Mapping[str, Any],
    time_s: float,
) -> np.ndarray | None:
    uv, _, _, _ = interpolate_pixel(candidate, time_s)
    if uv is None:
        return None
    direction, available = pixel_to_ray(uv, camera)
    if not available:
        return None
    return direction


def _angular_velocity(
    candidate: Mapping[str, Any],
    camera: Mapping[str, Any],
    time_s: float,
    half_width_s: float = 0.006,
) -> np.ndarray | None:
    before = _ray_at(candidate, camera, time_s - half_width_s)
    after = _ray_at(candidate, camera, time_s + half_width_s)
    if before is None or after is None:
        return None
    return (after - before) / (2.0 * half_width_s)


def _choose_clock_offset(
    candidate_a: Mapping[str, Any],
    candidate_b: Mapping[str, Any],
    max_clock_offset_s: float,
    forced_delta_s: float | None = None,
) -> dict[str, Any]:
    """Choose delta such that corrected B time = B recorded time - delta."""

    a_start = float(candidate_a["start_time_s"])
    a_end = float(candidate_a["end_time_s"])
    b_start = float(candidate_b["start_time_s"])
    b_end = float(candidate_b["end_time_s"])
    guesses = [
        b_start - a_start,
        b_end - a_end,
        0.5 * ((b_start - a_start) + (b_end - a_end)),
    ]
    guesses = [
        guess for guess in guesses if abs(guess) <= float(max_clock_offset_s) + 1e-12
    ]
    if forced_delta_s is not None:
        if abs(float(forced_delta_s)) > float(max_clock_offset_s) + 1e-12:
            return {
                "ok": False,
                "reason": "time_offset_exceeds_window",
                "max_clock_offset_s": float(max_clock_offset_s),
            }
        best_delta = float(forced_delta_s)
    elif not guesses:
        return {
            "ok": False,
            "reason": "time_offset_exceeds_window",
            "max_clock_offset_s": float(max_clock_offset_s),
        }
    else:
        best_delta = min(
            guesses,
            key=lambda delta: abs((b_start - delta) - a_start)
            + abs((b_end - delta) - a_end),
        )
    corrected_b_start = b_start - best_delta
    corrected_b_end = b_end - best_delta
    overlap_start = max(a_start, corrected_b_start)
    overlap_end = min(a_end, corrected_b_end)
    overlap = max(0.0, overlap_end - overlap_start)
    start_residual = abs(corrected_b_start - a_start)
    end_residual = abs(corrected_b_end - a_end)
    return {
        "ok": True,
        "clock_offset_b_s": float(best_delta),
        "corrected_b_start_time_s": float(corrected_b_start),
        "corrected_b_end_time_s": float(corrected_b_end),
        "overlap_s": float(overlap),
        "overlap_start_s": float(overlap_start),
        "overlap_end_s": float(overlap_end),
        "max_endpoint_residual_s": float(max(start_residual, end_residual)),
    }


def _offset_reprojection_score(
    candidate_a: Mapping[str, Any],
    candidate_b: Mapping[str, Any],
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    *,
    delta_s: float,
    max_clock_offset_s: float,
    min_overlap_s: float,
    sample_count: int = 7,
) -> dict[str, Any] | None:
    offset = _choose_clock_offset(
        candidate_a,
        candidate_b,
        max_clock_offset_s,
        forced_delta_s=delta_s,
    )
    if not offset["ok"] or offset["overlap_s"] < float(min_overlap_s):
        return None
    overlap = float(offset["overlap_s"])
    margin = min(0.012, 0.1 * overlap)
    times = np.linspace(
        float(offset["overlap_start_s"]) + margin,
        float(offset["overlap_end_s"]) - margin,
        sample_count,
        dtype=float,
    )
    center_a = camera_center(
        camera_a, np.asarray(camera_a["station_position_enu_m"], dtype=float)
    )
    center_b = camera_center(
        camera_b, np.asarray(camera_b["station_position_enu_m"], dtype=float)
    )
    errors: list[float] = []
    for time_s in times:
        uv_a, _, _, _ = interpolate_pixel(candidate_a, float(time_s))
        uv_b, _, _, _ = interpolate_pixel(
            candidate_b, float(time_s) + float(delta_s)
        )
        if uv_a is None or uv_b is None:
            continue
        direction_a, available_a = pixel_to_ray(uv_a, camera_a)
        direction_b, available_b = pixel_to_ray(uv_b, camera_b)
        if not available_a or not available_b:
            continue
        solution = closest_ray_solution(
            center_a, direction_a, center_b, direction_b
        )
        projected_a, in_front_a, _ = project_point(
            solution["point_enu_m"], camera_a
        )
        projected_b, in_front_b, _ = project_point(
            solution["point_enu_m"], camera_b
        )
        if (
            in_front_a
            and in_front_b
            and np.isfinite(projected_a).all()
            and np.isfinite(projected_b).all()
        ):
            errors.append(
                0.5
                * (
                    float(np.linalg.norm(projected_a - uv_a))
                    + float(np.linalg.norm(projected_b - uv_b))
                )
            )
    if not errors:
        return None
    median_error = float(np.median(errors))
    # Reprojection is the primary discriminator; the endpoint term only
    # breaks ties when the apparent angular motion is close to degenerate.
    score = median_error + 0.02 * (
        float(offset["max_endpoint_residual_s"]) / 0.025
    )
    return {
        "delta_s": float(delta_s),
        "score": float(score),
        "median_reprojection_error_px": median_error,
        "endpoint_residual_s": float(offset["max_endpoint_residual_s"]),
        "sample_count": len(errors),
    }


def _refine_clock_offset(
    candidate_a: Mapping[str, Any],
    candidate_b: Mapping[str, Any],
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    *,
    initial_delta_s: float,
    max_clock_offset_s: float,
    min_overlap_s: float,
) -> tuple[float, dict[str, Any]]:
    """Refine clock offset by minimizing time-aligned reprojection error."""

    start_offset = float(candidate_b["start_time_s"]) - float(
        candidate_a["start_time_s"]
    )
    end_offset = float(candidate_b["end_time_s"]) - float(
        candidate_a["end_time_s"]
    )
    endpoint_consistency_s = abs(start_offset - end_offset)
    duration_ratio = float(candidate_b["duration_s"]) / max(
        float(candidate_a["duration_s"]), 1e-9
    )
    if endpoint_consistency_s <= 0.015 and 0.75 <= duration_ratio <= 1.33:
        return float(initial_delta_s), {
            "method": "consistent_endpoint_estimate",
            "initial_endpoint_delta_s": round(float(initial_delta_s), 12),
            "endpoint_consistency_s": round(endpoint_consistency_s, 12),
            "duration_ratio_B_over_A": round(duration_ratio, 9),
        }

    coarse_step = 0.005
    coarse_values = np.arange(
        -float(max_clock_offset_s),
        float(max_clock_offset_s) + 0.5 * coarse_step,
        coarse_step,
        dtype=float,
    )
    coarse_scores = [
        score
        for delta in coarse_values
        if (
            score := _offset_reprojection_score(
                candidate_a,
                candidate_b,
                camera_a,
                camera_b,
                delta_s=float(delta),
                max_clock_offset_s=max_clock_offset_s,
                min_overlap_s=min_overlap_s,
            )
        )
        is not None
    ]
    if not coarse_scores:
        return float(initial_delta_s), {
            "method": "endpoint_average_only",
            "reason": "no_usable_reprojection_offset_samples",
        }
    best_coarse = min(
        coarse_scores,
        key=lambda item: (item["score"], abs(item["delta_s"] - initial_delta_s)),
    )
    refine_radius = coarse_step
    refined_values = np.arange(
        max(-float(max_clock_offset_s), best_coarse["delta_s"] - refine_radius),
        min(float(max_clock_offset_s), best_coarse["delta_s"] + refine_radius)
        + 0.00025,
        0.00025,
        dtype=float,
    )
    refined_scores = [
        score
        for delta in refined_values
        if (
            score := _offset_reprojection_score(
                candidate_a,
                candidate_b,
                camera_a,
                camera_b,
                delta_s=float(delta),
                max_clock_offset_s=max_clock_offset_s,
                min_overlap_s=min_overlap_s,
            )
        )
        is not None
    ]
    best_refined = min(
        refined_scores,
        key=lambda item: (item["score"], abs(item["delta_s"] - initial_delta_s)),
    )
    if best_refined["score"] < best_coarse["score"]:
        best = best_refined
    else:
        best = best_coarse
    return float(best["delta_s"]), {
        "method": "time_aligned_reprojection_minimization",
        "initial_endpoint_delta_s": round(float(initial_delta_s), 12),
        "coarse_step_s": coarse_step,
        "fine_step_s": 0.00025,
        "coarse_candidate_count": len(coarse_scores),
        "fine_candidate_count": len(refined_scores),
        "selected_delta_s": round(float(best["delta_s"]), 12),
        "selected_score": round(float(best["score"]), 12),
        "selected_median_reprojection_error_px": round(
            float(best["median_reprojection_error_px"]), 12
        ),
    }


def evaluate_candidate_pair(
    candidate_a: Mapping[str, Any],
    candidate_b: Mapping[str, Any],
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    *,
    max_clock_offset_s: float = 0.20,
    min_overlap_s: float = 0.08,
    max_endpoint_residual_s: float = 0.08,
    max_angular_velocity_angle_deg: float = 175.0,
    min_speed_ratio: float = 0.35,
    max_speed_ratio: float = 2.50,
    min_parallax_deg: float = 0.35,
    max_median_reprojection_px: float = 3.0,
    min_positive_depth_fraction: float = 0.95,
) -> dict[str, Any]:
    offset = _choose_clock_offset(candidate_a, candidate_b, max_clock_offset_s)
    base: dict[str, Any] = {
        "station_A_candidate_id": str(candidate_a["candidate_id"]),
        "station_B_candidate_id": str(candidate_b["candidate_id"]),
        "accepted": False,
        "rejection_reasons": [],
        "time_association": offset,
    }
    if not offset["ok"]:
        base["rejection_reasons"].append(offset["reason"])
        return base
    refined_delta, refinement = _refine_clock_offset(
        candidate_a,
        candidate_b,
        camera_a,
        camera_b,
        initial_delta_s=float(offset["clock_offset_b_s"]),
        max_clock_offset_s=max_clock_offset_s,
        min_overlap_s=min_overlap_s,
    )
    refined_offset = _choose_clock_offset(
        candidate_a,
        candidate_b,
        max_clock_offset_s,
        forced_delta_s=refined_delta,
    )
    if refined_offset["ok"]:
        offset = refined_offset
        offset["refinement"] = refinement
        base["time_association"] = offset
    if offset["overlap_s"] < float(min_overlap_s):
        base["rejection_reasons"].append("insufficient_time_overlap")
        return base
    if offset["max_endpoint_residual_s"] > float(max_endpoint_residual_s):
        base["rejection_reasons"].append("corrected_endpoint_time_mismatch")
    duration_a = float(candidate_a["duration_s"])
    duration_b = float(candidate_b["duration_s"])
    duration_ratio = duration_b / max(duration_a, 1e-9)
    if duration_ratio < 0.45 or duration_ratio > 2.2:
        base["rejection_reasons"].append("duration_mismatch")

    delta = float(offset["clock_offset_b_s"])
    overlap_start = float(offset["overlap_start_s"])
    overlap_end = float(offset["overlap_end_s"])
    overlap = overlap_end - overlap_start
    margin = min(0.012, 0.1 * overlap)
    sample_times = np.linspace(
        overlap_start + margin, overlap_end - margin, 25, dtype=float
    )

    parallax_angles: list[float] = []
    angular_velocity_angles: list[float] = []
    angular_speed_ratios: list[float] = []
    reprojection_errors: list[float] = []
    ray_miss_distances: list[float] = []
    positive_depths: list[bool] = []
    center_a = camera_center(
        camera_a, np.asarray(camera_a["station_position_enu_m"], dtype=float)
    )
    center_b = camera_center(
        camera_b, np.asarray(camera_b["station_position_enu_m"], dtype=float)
    )
    for time_s in sample_times:
        uv_a, _, _, _ = interpolate_pixel(candidate_a, float(time_s))
        uv_b, _, _, _ = interpolate_pixel(candidate_b, float(time_s) + delta)
        if uv_a is None or uv_b is None:
            continue
        direction_a, available_a = pixel_to_ray(uv_a, camera_a)
        direction_b, available_b = pixel_to_ray(uv_b, camera_b)
        if not available_a or not available_b:
            continue
        solution = closest_ray_solution(center_a, direction_a, center_b, direction_b)
        parallax_angles.append(float(solution["ray_angle_deg"]))
        ray_miss_distances.append(float(solution["miss_distance_m"]))
        positive_depths.append(
            bool(solution["parameter_a_m"] > 0.0 and solution["parameter_b_m"] > 0.0)
        )
        projected_a, in_front_a, _ = project_point(solution["point_enu_m"], camera_a)
        projected_b, in_front_b, _ = project_point(solution["point_enu_m"], camera_b)
        if (
            in_front_a
            and in_front_b
            and np.isfinite(projected_a).all()
            and np.isfinite(projected_b).all()
        ):
            reprojection_errors.append(
                float(
                    0.5
                    * (
                        np.linalg.norm(projected_a - uv_a)
                        + np.linalg.norm(projected_b - uv_b)
                    )
                )
            )

        velocity_a = _angular_velocity(candidate_a, camera_a, float(time_s))
        velocity_b = _angular_velocity(candidate_b, camera_b, float(time_s) + delta)
        if velocity_a is not None and velocity_b is not None:
            speed_a = float(np.linalg.norm(velocity_a))
            speed_b = float(np.linalg.norm(velocity_b))
            if speed_a > 1e-12 and speed_b > 1e-12:
                cosine = float(
                    np.clip(
                        np.dot(velocity_a / speed_a, velocity_b / speed_b),
                        -1.0,
                        1.0,
                    )
                )
                angular_velocity_angles.append(float(np.rad2deg(np.arccos(cosine))))
                angular_speed_ratios.append(speed_b / speed_a)

    if not parallax_angles or not reprojection_errors:
        base["rejection_reasons"].append("insufficient_usable_correspondences")
        return base
    mean_parallax = float(np.mean(parallax_angles))
    mean_av_angle = (
        float(np.mean(angular_velocity_angles)) if angular_velocity_angles else None
    )
    mean_speed_ratio = (
        float(np.mean(angular_speed_ratios)) if angular_speed_ratios else None
    )
    median_reprojection = float(np.median(reprojection_errors))
    positive_fraction = float(np.mean(positive_depths))
    if not (min_parallax_deg <= mean_parallax <= 85.0):
        base["rejection_reasons"].append("parallax_out_of_plausible_range")
    if mean_av_angle is None:
        base["rejection_reasons"].append("angular_velocity_unavailable")
    elif mean_av_angle > float(max_angular_velocity_angle_deg):
        base["rejection_reasons"].append("angular_velocity_mismatch")
    if mean_speed_ratio is None:
        base["rejection_reasons"].append("angular_speed_unavailable")
    elif not (min_speed_ratio <= mean_speed_ratio <= max_speed_ratio):
        base["rejection_reasons"].append("angular_speed_mismatch")
    if median_reprojection > float(max_median_reprojection_px):
        base["rejection_reasons"].append("triangulation_reprojection_mismatch")
    if positive_fraction < float(min_positive_depth_fraction):
        base["rejection_reasons"].append("negative_depth_triangulation")

    # World-space angular-velocity vectors are perspective-dependent for a
    # finite-baseline pair, so they remain diagnostic evidence rather than a
    # hard acceptance test. Ray intersection/reprojection is the geometric test.
    penalty = offset["max_endpoint_residual_s"] / 0.05 + median_reprojection / 0.5
    confidence = float(np.clip(1.0 - penalty / 8.0, 0.0, 1.0))
    accepted = not base["rejection_reasons"]
    base.update(
        {
            "accepted": accepted,
            "score": round(float(penalty), 9),
            "confidence": round(confidence, 9),
            "time_delta_ms": round(delta * 1000.0, 9),
            "time_correction": (
                "corrected_B_time = recorded_B_time - time_delta; "
                "positive delta means station B clock is ahead"
            ),
            "duration_ratio_B_over_A": round(duration_ratio, 9),
            "angular_evidence": {
                "mean_time_corrected_ray_angle_deg": round(mean_parallax, 9),
                "min_time_corrected_ray_angle_deg": round(
                    float(np.min(parallax_angles)), 9
                ),
                "max_time_corrected_ray_angle_deg": round(
                    float(np.max(parallax_angles)), 9
                ),
                "mean_angular_velocity_direction_error_deg": (
                    round(mean_av_angle, 9) if mean_av_angle is not None else None
                ),
                "mean_angular_speed_ratio_B_over_A": (
                    round(mean_speed_ratio, 9)
                    if mean_speed_ratio is not None
                    else None
                ),
                "sample_count": len(parallax_angles),
            },
            "geometric_evidence": {
                "median_reprojection_error_px": round(
                    median_reprojection, 9
                ),
                "positive_depth_fraction": round(positive_fraction, 9),
                "median_ray_miss_distance_m": round(
                    float(np.median(ray_miss_distances)), 6
                ),
            },
        }
    )
    return base


def _cluster_observation_times(
    times: list[float], tolerance_s: float
) -> list[float]:
    if not times:
        return []
    ordered = sorted(float(time_s) for time_s in times)
    clusters = [[ordered[0]]]
    for time_s in ordered[1:]:
        if time_s - clusters[-1][-1] <= tolerance_s:
            clusters[-1].append(time_s)
        else:
            clusters.append([time_s])
    return [float(np.mean(cluster)) for cluster in clusters]


def build_correspondences(
    candidate_a: Mapping[str, Any],
    candidate_b: Mapping[str, Any],
    *,
    clock_offset_b_s: float,
    fps_a: float,
    fps_b: float,
    overlap_start_s: float | None = None,
    overlap_end_s: float | None = None,
) -> list[dict[str, Any]]:
    """Build per-frame cross-station correspondences after clock correction."""

    delta = float(clock_offset_b_s)
    a_raw_times = _track_times(candidate_a).tolist()
    b_corrected_times = (_track_times(candidate_b) - delta).tolist()
    tolerance = 0.25 * max(1.0 / float(fps_a), 1.0 / float(fps_b))
    canonical_times = _cluster_observation_times(
        a_raw_times + b_corrected_times, tolerance
    )
    start = (
        max(float(candidate_a["start_time_s"]), float(candidate_b["start_time_s"]) - delta)
        if overlap_start_s is None
        else float(overlap_start_s)
    )
    end = (
        min(float(candidate_a["end_time_s"]), float(candidate_b["end_time_s"]) - delta)
        if overlap_end_s is None
        else float(overlap_end_s)
    )
    correspondences: list[dict[str, Any]] = []
    for canonical_time in canonical_times:
        if canonical_time < start - tolerance or canonical_time > end + tolerance:
            continue
        uv_a, interp_a, frame_a, residual_a = interpolate_pixel(
            candidate_a, canonical_time
        )
        uv_b, interp_b, frame_b, residual_b = interpolate_pixel(
            candidate_b, canonical_time + delta
        )
        if uv_a is None or uv_b is None:
            continue
        correspondences.append(
            {
                "canonical_time_s": round(float(canonical_time), 12),
                "recorded_time_station_A_s": round(float(canonical_time), 12),
                "recorded_time_station_B_s": round(
                    float(canonical_time + delta), 12
                ),
                "pixel_uv_station_A": [round(float(x), 9) for x in uv_a],
                "pixel_uv_station_B": [round(float(x), 9) for x in uv_b],
                "nearest_frame_station_A": frame_a,
                "nearest_frame_station_B": frame_b,
                "interpolated_station_A": bool(interp_a),
                "interpolated_station_B": bool(interp_b),
                "time_residual_station_A_s": (
                    round(float(residual_a), 12) if residual_a is not None else None
                ),
                "time_residual_station_B_s": (
                    round(float(residual_b), 12) if residual_b is not None else None
                ),
            }
        )
    correspondences.sort(key=lambda item: item["canonical_time_s"])
    return correspondences


def pair_candidates(
    candidates_a: list[Mapping[str, Any]],
    candidates_b: list[Mapping[str, Any]],
    camera_a: Mapping[str, Any],
    camera_b: Mapping[str, Any],
    **thresholds: Any,
) -> dict[str, Any]:
    evaluations: list[dict[str, Any]] = []
    for candidate_a in candidates_a:
        for candidate_b in candidates_b:
            evaluation = evaluate_candidate_pair(
                candidate_a, candidate_b, camera_a, camera_b, **thresholds
            )
            eval_id = (
                f"{candidate_a['candidate_id']}|{candidate_b['candidate_id']}"
            )
            evaluation["evaluation_id"] = eval_id
            evaluations.append(evaluation)
    accepted = sorted(
        [item for item in evaluations if item["accepted"]],
        key=lambda item: (
            -item["confidence"],
            item["station_A_candidate_id"],
            item["station_B_candidate_id"],
        ),
    )
    pairings: list[dict[str, Any]] = []
    used_a: set[str] = set()
    used_b: set[str] = set()
    for evaluation in accepted:
        cand_a = str(evaluation["station_A_candidate_id"])
        cand_b = str(evaluation["station_B_candidate_id"])
        if cand_a in used_a or cand_b in used_b:
            continue
        evaluation["pair_id"] = f"pair-{len(pairings) + 1:03d}"
        pairings.append(evaluation)
        used_a.add(cand_a)
        used_b.add(cand_b)
    unpaired = []
    for station_id, candidates, used in (
        ("A", candidates_a, used_a),
        ("B", candidates_b, used_b),
    ):
        for candidate in candidates:
            if str(candidate["candidate_id"]) in used:
                continue
            candidate_id = str(candidate["candidate_id"])
            related = [
                item
                for item in evaluations
                if item["station_A_candidate_id"] == candidate_id
                if station_id == "A"
            ] if station_id == "A" else [
                item
                for item in evaluations
                if item["station_B_candidate_id"] == candidate_id
            ]
            reason = "no_counterpart_candidate"
            if related:
                best = min(related, key=lambda item: item["score"] if "score" in item else 1e9)
                related_reasons = best.get("rejection_reasons", [])
                if related_reasons:
                    reason = related_reasons[0]
                elif accepted:
                    reason = "assigned_to_better_candidate"
            unpaired.append(
                {
                    "station_id": station_id,
                    "candidate_id": candidate_id,
                    "reason": reason,
                }
            )
    return {
        "pairings": pairings,
        "unpaired": unpaired,
        "evaluations": evaluations,
    }
