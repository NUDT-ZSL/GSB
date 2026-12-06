from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import TrackingConfig
from .geometry import mask_iou
from .models import Instance, Observation, TrackState


def compute_match_metrics(
    previous: Instance, current: Instance, config: TrackingConfig
) -> dict[str, float]:
    iou = mask_iou(previous.mask, current.mask)
    displacement = math.hypot(
        current.centroid_x - previous.centroid_x,
        current.centroid_y - previous.centroid_y,
    )
    area_change_ratio = (current.area - previous.area) / max(previous.area, 1)
    area_change_abs = abs(area_change_ratio)
    displacement_component = min(displacement / config.max_displacement, 1.0)
    area_component = min(area_change_abs, 1.0)
    cost = (
        config.iou_weight * (1.0 - iou)
        + config.displacement_weight * displacement_component
        + config.area_weight * area_component
    )
    return {
        "iou": float(iou),
        "displacement": float(displacement),
        "area_change_ratio": float(area_change_ratio),
        "area_change_abs": float(area_change_abs),
        "cost": float(cost),
    }


def _descriptor_distance(track: TrackState, descriptor: np.ndarray, history: int) -> float:
    recent_frames = sorted(track.observations.keys(), reverse=True)[:history]
    distances = [
        float(np.linalg.norm(descriptor - track.observations[frame].instance.descriptor))
        for frame in recent_frames
    ]
    return float(min(distances)) if distances else float("inf")


def _find_recovery(
    instance: Instance,
    tracks: dict[str, TrackState],
    frame: int,
    config: TrackingConfig,
) -> tuple[str, float, dict[str, Any]] | None:
    candidates: list[dict[str, Any]] = []
    for track in tracks.values():
        last_frame = max(track.observations)
        frame_delta = frame - last_frame
        if frame_delta < 2 or frame_delta > config.recovery_max_frame_delta:
            continue
        predicted_x, predicted_y = track.predict_center(frame)
        position_distance = math.hypot(
            instance.centroid_x - predicted_x,
            instance.centroid_y - predicted_y,
        )
        velocity_x, velocity_y = track.recent_velocity(last_frame)
        speed = math.hypot(velocity_x, velocity_y)
        prediction_radius = min(
            config.recovery_radius_max,
            config.recovery_radius_base + config.recovery_radius_per_speed * speed,
        )
        descriptor_distance = _descriptor_distance(
            track, instance.descriptor, config.descriptor_history
        )
        class_match = instance.class_label == track.class_label
        position_ok = position_distance <= prediction_radius
        appearance_ok = descriptor_distance <= config.descriptor_distance_threshold
        qualified = position_ok and appearance_ok and class_match
        score = (
            position_distance / max(prediction_radius, 1.0)
            + descriptor_distance / config.descriptor_distance_threshold
        )
        candidates.append(
            {
                "track_id": track.track_id,
                "last_frame": last_frame,
                "frame_delta": frame_delta,
                "predicted_x": round(predicted_x, 3),
                "predicted_y": round(predicted_y, 3),
                "position_distance": round(position_distance, 3),
                "prediction_radius": round(prediction_radius, 3),
                "descriptor_distance": round(descriptor_distance, 4),
                "descriptor_threshold": config.descriptor_distance_threshold,
                "class_match": class_match,
                "position_ok": position_ok,
                "appearance_ok": appearance_ok,
                "qualified": qualified,
                "recovery_score": round(score, 4),
            }
        )

    if not candidates:
        return None
    qualified = [item for item in candidates if item["qualified"]]
    if not qualified:
        best = min(candidates, key=lambda item: item["recovery_score"])
        reason = (
            "class_mismatch"
            if not best["class_match"]
            else "prediction_neighborhood_exceeded"
            if not best["position_ok"]
            else "appearance_descriptor_distance_exceeded"
        )
        return ("__NONE__", 1.0, {"reason": reason, "candidates": candidates, "best": best})
    best = min(qualified, key=lambda item: item["recovery_score"])
    basis = {
        "recovery_rule": "linear_velocity_prediction_plus_appearance_descriptor",
        "thresholds": {
            "max_frame_delta": config.recovery_max_frame_delta,
            "prediction_radius": best["prediction_radius"],
            "descriptor_distance": config.descriptor_distance_threshold,
        },
        "candidate": best,
        "all_candidates": candidates,
    }
    return best["track_id"], float(best["recovery_score"]), basis


def track_frames(
    instances_by_frame: dict[int, list[Instance]],
    config: TrackingConfig,
) -> tuple[dict[str, TrackState], dict[tuple[int, int], str]]:
    tracks: dict[str, TrackState] = {}
    assignments: dict[tuple[int, int], str] = {}
    next_track_number = 1

    for frame in sorted(instances_by_frame):
        current_instances = instances_by_frame[frame]
        matched_indices: set[int] = set()

        candidates: list[tuple[float, str, int, dict[str, float]]] = []
        for track in tracks.values():
            previous_observation = track.observations.get(frame - 1)
            if previous_observation is None:
                continue
            previous_instance = previous_observation.instance
            for instance in current_instances:
                metrics = compute_match_metrics(previous_instance, instance, config)
                if metrics["cost"] <= config.cost_threshold:
                    candidates.append(
                        (metrics["cost"], track.track_id, instance.index, metrics)
                    )
        candidates.sort(key=lambda item: item[0])
        used_tracks: set[str] = set()

        for cost, track_id, instance_index, metrics in candidates:
            if track_id in used_tracks or instance_index in matched_indices:
                continue
            track = tracks[track_id]
            instance = current_instances[instance_index]
            observation = Observation(
                frame=frame,
                instance=instance,
                match_method="adjacent_greedy",
                iou=metrics["iou"],
                displacement=metrics["displacement"],
                area_change_ratio=metrics["area_change_ratio"],
                cost=metrics["cost"],
                evidence={"matching": metrics, "greedy_rank_cost": round(cost, 6)},
            )
            track.observations[frame] = observation
            track.last_frame = frame
            used_tracks.add(track_id)
            matched_indices.add(instance_index)
            assignments[(frame, instance_index)] = track_id

        for instance in current_instances:
            if instance.index in matched_indices:
                continue
            recovery = _find_recovery(instance, tracks, frame, config)
            if recovery is not None and recovery[0] != "__NONE__":
                track_id, score, basis = recovery
                track = tracks[track_id]
                previous_frame = max(track.observations)
                previous_instance = track.observations[previous_frame].instance
                predicted_x, predicted_y = track.predict_center(frame)
                position_distance = math.hypot(
                    instance.centroid_x - predicted_x,
                    instance.centroid_y - predicted_y,
                )
                descriptor_distance = _descriptor_distance(
                    track, instance.descriptor, config.descriptor_history
                )
                observation = Observation(
                    frame=frame,
                    instance=instance,
                    match_method="occlusion_recovery",
                    iou=mask_iou(previous_instance.mask, instance.mask),
                    displacement=math.hypot(
                        instance.centroid_x - previous_instance.centroid_x,
                        instance.centroid_y - previous_instance.centroid_y,
                    ),
                    area_change_ratio=(
                        (instance.area - previous_instance.area) / max(previous_instance.area, 1)
                    ),
                    cost=score,
                    predicted_x=predicted_x,
                    predicted_y=predicted_y,
                    position_distance=position_distance,
                    descriptor_distance=descriptor_distance,
                    recovery_gap_frames=frame - previous_frame - 1,
                    evidence=basis,
                )
                track.observations[frame] = observation
                track.last_frame = frame
                track.occlusion_count += 1
                matched_indices.add(instance.index)
                assignments[(frame, instance.index)] = track_id
                continue

            track_id = f"T{next_track_number:03d}"
            next_track_number += 1
            diagnostic = recovery[2] if recovery is not None else {
                "reason": "no_lost_track_within_recovery_gap",
                "candidates": [],
            }
            track = TrackState(
                track_id=track_id,
                class_label=instance.class_label,
                first_frame=frame,
                last_frame=frame,
                origin="new_unmatched",
            )
            track.observations[frame] = Observation(
                frame=frame,
                instance=instance,
                match_method="new_track",
                evidence={"non_continuation": diagnostic},
            )
            track.non_continuation.append(
                {"frame": frame, "instance_index": instance.index, **diagnostic}
            )
            tracks[track_id] = track
            assignments[(frame, instance.index)] = track_id

    return tracks, assignments
