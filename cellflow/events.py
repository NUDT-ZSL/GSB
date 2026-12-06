from __future__ import annotations

import math
from typing import Any

from .config import TrackingConfig
from .geometry import overlap_area, rle_encode
from .models import EventRecord, TrackState


TYPE_ORDER = {"enter": 0, "division": 1, "leave": 2, "occlusion_recovery": 3}


def _boundary_distance(centroid: tuple[float, float], width: int, height: int) -> float:
    x, y = centroid
    return min(x, width - 1 - x, y, height - 1 - y)


def infer_events(
    tracks: dict[str, TrackState],
    instances_by_frame: dict[int, list[Any]],
    config: TrackingConfig,
    width: int,
    height: int,
) -> list[EventRecord]:
    frame_count = max(instances_by_frame) + 1 if instances_by_frame else 0
    events: list[EventRecord] = []
    division_parent_ids: set[str] = set()
    assigned_children: set[str] = set()

    # Division: one parent ending at t-1 and two overlapping children at t.
    for frame in range(1, frame_count):
        child_tracks = [track for track in tracks.values() if track.first_frame == frame]
        for parent in tracks.values():
            if parent.track_id in division_parent_ids:
                continue
            parent_observation = parent.observations.get(frame - 1)
            if parent_observation is None or parent.last_frame != frame - 1:
                continue
            parent_mask = parent_observation.instance.mask
            parent_center = parent_observation.instance.centroid
            candidate_children: list[dict[str, Any]] = []
            for child in child_tracks:
                if child.track_id in assigned_children:
                    continue
                child_observation = child.observations.get(frame)
                if child_observation is None:
                    continue
                child_instance = child_observation.instance
                intersection = overlap_area(parent_mask, child_instance.mask)
                overlap_ratio = intersection / max(int(parent_mask.sum()), 1)
                center_distance = math.hypot(
                    child_instance.centroid_x - parent_center[0],
                    child_instance.centroid_y - parent_center[1],
                )
                if (
                    center_distance <= config.division_max_center_distance
                    and (intersection > 0 or overlap_ratio > 0.02)
                ):
                    overlap_mask = parent_mask & child_instance.mask
                    candidate_children.append(
                        {
                            "track": child,
                            "instance": child_instance,
                            "intersection_area": intersection,
                            "overlap_ratio_to_parent": round(overlap_ratio, 6),
                            "center_distance": round(center_distance, 3),
                            "overlap_rle": rle_encode(overlap_mask),
                            "overlap_bbox": (
                                child_instance.bbox
                                if intersection == 0
                                else _mask_bbox(overlap_mask)
                            ),
                            "overlap_mask": overlap_mask,
                        }
                    )
            candidate_children.sort(
                key=lambda item: item["intersection_area"], reverse=True
            )
            selected = candidate_children[:2]
            if len(selected) != 2:
                continue
            sum_overlap_ratio = sum(
                item["intersection_area"] for item in selected
            ) / max(int(parent_mask.sum()), 1)
            if sum_overlap_ratio < config.division_overlap_ratio:
                continue

            child_ids = [item["track"].track_id for item in selected]
            pixel_evidence = [
                {
                    "track_id": item["track"].track_id,
                    "frame": frame,
                    "instance_index": item["instance"].index,
                    "child_area": item["instance"].area,
                    "overlap_area_with_parent": item["intersection_area"],
                    "overlap_ratio_to_parent": item["overlap_ratio_to_parent"],
                    "center_distance_to_parent": item["center_distance"],
                    "overlap_bbox": list(item["overlap_bbox"]),
                    "overlap_mask_rle": item["overlap_rle"],
                }
                for item in selected
            ]
            evidence = {
                "detection_rule": "one_parent_one_frame_two_children_with_mask_overlap",
                "parent_frame": frame - 1,
                "parent_area": int(parent_mask.sum()),
                "parent_instance_index": parent_observation.instance.index,
                "sum_child_overlap_area": sum(item["intersection_area"] for item in selected),
                "sum_overlap_ratio_to_parent": round(sum_overlap_ratio, 6),
                "required_overlap_ratio": config.division_overlap_ratio,
                "maximum_center_distance": config.division_max_center_distance,
                "pixel_evidence": pixel_evidence,
            }
            event = EventRecord(
                event_type="division",
                frame_index=frame,
                transition_frame=frame,
                track_id=parent.track_id,
                parent_track_id=parent.track_id,
                child_track_ids=child_ids,
                related_track_ids=child_ids,
                key_frames=[frame - 1, frame],
                evidence=evidence,
                confidence=round(min(0.99, 0.72 + 0.25 * sum_overlap_ratio), 3),
                evidence_masks=[item["overlap_mask"] for item in selected],
            )
            events.append(event)
            division_parent_ids.add(parent.track_id)
            assigned_children.update(child_ids)
            parent.division_count += 1
            for child_id in child_ids:
                tracks[child_id].parent_track_id = parent.track_id
                tracks[child_id].origin = "division_child"

    # Occlusion / brief-loss recovery events.
    for track in tracks.values():
        for frame, observation in sorted(track.observations.items()):
            if observation.match_method != "occlusion_recovery":
                continue
            previous_frames = [f for f in track.observations if f < frame]
            previous_frame = max(previous_frames) if previous_frames else frame
            missing_frames = list(range(previous_frame + 1, frame))
            evidence = {
                "detection_rule": "recovered_after_brief_loss_with_prediction_and_appearance",
                "previous_observed_frame": previous_frame,
                "missing_frames": missing_frames,
                "recovery_gap_frames": observation.recovery_gap_frames,
                "predicted_centroid": [
                    round(observation.predicted_x or 0.0, 3),
                    round(observation.predicted_y or 0.0, 3),
                ],
                "position_distance": observation.position_distance,
                "descriptor_distance": observation.descriptor_distance,
                "iou_with_last_mask": round(observation.iou, 4),
                "recovery_basis": observation.evidence,
            }
            events.append(
                EventRecord(
                    event_type="occlusion_recovery",
                    frame_index=frame,
                    transition_frame=frame,
                    track_id=track.track_id,
                    key_frames=[previous_frame, frame],
                    evidence=evidence,
                    confidence=0.9,
                )
            )

    # Boundary entry and exit events.
    for track in tracks.values():
        if track.parent_track_id is not None:
            continue
        first_frame = track.first_frame
        first_observation = track.observations.get(first_frame)
        if first_observation is not None and first_frame > 0:
            distance_to_border = _boundary_distance(
                first_observation.instance.centroid, width, height
            )
            if distance_to_border <= config.boundary_margin:
                next_observation = track.observations.get(first_frame + 1)
                evidence = {
                    "detection_rule": "first_observed_centroid_within_boundary_margin",
                    "boundary_margin": config.boundary_margin,
                    "distance_to_nearest_border": round(distance_to_border, 3),
                    "first_centroid": list(first_observation.instance.centroid),
                    "first_bbox": list(first_observation.instance.bbox),
                    "first_class": track.class_label,
                    "next_frame_centroid": (
                        list(next_observation.instance.centroid)
                        if next_observation is not None
                        else None
                    ),
                }
                events.append(
                    EventRecord(
                        event_type="enter",
                        frame_index=first_frame,
                        transition_frame=first_frame,
                        track_id=track.track_id,
                        key_frames=[first_frame],
                        evidence=evidence,
                        confidence=0.92,
                    )
                )

        last_frame = track.last_frame
        last_observation = track.observations.get(last_frame)
        if (
            last_observation is not None
            and last_frame < frame_count - 1
            and track.track_id not in division_parent_ids
        ):
            distance_to_border = _boundary_distance(
                last_observation.instance.centroid, width, height
            )
            if distance_to_border <= config.boundary_margin:
                velocity_x, velocity_y = track.recent_velocity(last_frame)
                predicted_next = (
                    last_observation.instance.centroid_x + velocity_x,
                    last_observation.instance.centroid_y + velocity_y,
                )
                evidence = {
                    "detection_rule": "last_observed_centroid_within_boundary_margin",
                    "boundary_margin": config.boundary_margin,
                    "distance_to_nearest_border": round(distance_to_border, 3),
                    "last_centroid": list(last_observation.instance.centroid),
                    "last_bbox": list(last_observation.instance.bbox),
                    "last_class": track.class_label,
                    "recent_velocity_per_frame": [round(velocity_x, 3), round(velocity_y, 3)],
                    "predicted_next_centroid": [
                        round(predicted_next[0], 3),
                        round(predicted_next[1], 3),
                    ],
                    "next_absent_frame": last_frame + 1,
                }
                events.append(
                    EventRecord(
                        event_type="leave",
                        frame_index=last_frame,
                        transition_frame=last_frame + 1,
                        track_id=track.track_id,
                        key_frames=[last_frame],
                        evidence=evidence,
                        confidence=0.92,
                    )
                )

    events.sort(key=lambda event: (
        event.frame_index,
        TYPE_ORDER.get(event.event_type, 99),
        event.track_id or "",
    ))
    for index, event in enumerate(events, start=1):
        event.event_code = f"EV-{index:03d}"
        if event.track_id and event.track_id in tracks:
            tracks[event.track_id].event_ids.append(event.event_code)
    return events


def _mask_bbox(mask: Any) -> list[int]:
    import numpy as np

    ys, xs = np.where(mask)
    if ys.size == 0:
        return [0, 0, 0, 0]
    return [int(xs.min()), int(ys.min()), int(xs.max()) + 1, int(ys.max()) + 1]
