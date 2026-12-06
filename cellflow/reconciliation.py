from __future__ import annotations

from collections import Counter
from typing import Any

from .config import TrackingConfig
from .geometry import overlap_area
from .models import Instance, TrackState


def _division_candidates(
    parent: TrackState,
    frame: int,
    current_instances: list[Instance],
    config: TrackingConfig,
) -> list[dict[str, Any]]:
    previous = parent.observations.get(frame - 1)
    if previous is None:
        return []
    parent_mask = previous.instance.mask
    parent_center = previous.instance.centroid
    candidates: list[dict[str, Any]] = []
    for instance in current_instances:
        intersection = overlap_area(parent_mask, instance.mask)
        ratio = intersection / max(int(parent_mask.sum()), 1)
        center_distance = (
            ((instance.centroid_x - parent_center[0]) ** 2)
            + ((instance.centroid_y - parent_center[1]) ** 2)
        ) ** 0.5
        if (
            center_distance <= config.division_max_center_distance
            and (intersection > 0 or ratio > 0.02)
        ):
            candidates.append(
                {
                    "instance": instance,
                    "intersection_area": intersection,
                    "overlap_ratio": ratio,
                    "center_distance": center_distance,
                }
            )
    candidates.sort(key=lambda item: item["intersection_area"], reverse=True)
    return candidates


def _next_track_id(tracks: dict[str, TrackState]) -> str:
    numeric_ids = [
        int("".join(ch for ch in track_id if ch.isdigit()) or 0)
        for track_id in tracks
    ]
    return f"T{max(numeric_ids, default=0) + 1:03d}"


def reconcile_division_splits(
    tracks: dict[str, TrackState],
    assignments: dict[tuple[int, int], str],
    instances_by_frame: dict[int, list[Instance]],
    config: TrackingConfig,
) -> list[dict[str, Any]]:
    """Split an absorbed mother/daughter match into explicit division tracks.

    The greedy matcher can connect a mother to one daughter when their masks
    overlap strongly.  When the one-mother/two-child overlap rule is satisfied,
    close the mother at the frame before division and move the absorbed child's
    suffix to a new child track.  The other daughter is normally already a new
    track because its matching cost exceeded the adjacent-match threshold.
    """
    reconciliations: list[dict[str, Any]] = []
    frame_count = max(instances_by_frame) + 1 if instances_by_frame else 0
    processed_parents: set[str] = set()

    for frame in range(1, frame_count):
        current_instances = instances_by_frame.get(frame, [])
        for parent in list(tracks.values()):
            if parent.track_id in processed_parents:
                continue
            candidates = _division_candidates(parent, frame, current_instances, config)
            selected = candidates[:2]
            if len(selected) != 2:
                continue
            parent_area = int(parent.observations[frame - 1].instance.mask.sum())
            sum_ratio = sum(
                item["intersection_area"] for item in selected
            ) / max(parent_area, 1)
            if sum_ratio < config.division_overlap_ratio:
                continue

            owner_infos: list[dict[str, Any]] = []
            for item in selected:
                instance = item["instance"]
                owner_id = assignments.get((frame, instance.index))
                owner = tracks.get(owner_id) if owner_id else None
                owner_observation = (
                    owner.observations.get(frame) if owner is not None else None
                )
                is_new_child_track = (
                    owner is not None
                    and owner.first_frame == frame
                    and owner_observation is not None
                    and owner_observation.instance.index == instance.index
                )
                is_parent_match = (
                    owner is parent
                    and owner_observation is not None
                    and owner_observation.instance.index == instance.index
                )
                division_like_parent_match = (
                    is_parent_match
                    and owner_observation is not None
                    and (
                        owner_observation.iou < config.division_absorbed_iou_max
                        or abs(owner_observation.area_change_ratio)
                        >= config.division_absorbed_area_change_min
                    )
                )
                owner_infos.append(
                    {
                        "is_new_child_track": is_new_child_track,
                        "is_parent_match": is_parent_match,
                        "division_like_parent_match": division_like_parent_match,
                    }
                )

            clean_unmatched_children = all(
                info["is_new_child_track"] for info in owner_infos
            )
            absorbed_one_child = (
                sum(info["is_parent_match"] for info in owner_infos) == 1
                and sum(info["is_new_child_track"] for info in owner_infos) == 1
                and any(
                    info["division_like_parent_match"] for info in owner_infos
                )
            )
            if not (clean_unmatched_children or absorbed_one_child):
                continue

            processed_parents.add(parent.track_id)
            child_items = sorted(
                selected, key=lambda item: item["instance"].centroid_x
            )
            child_track_ids: list[str] = []
            for item in child_items:
                instance = item["instance"]
                owner_id = assignments.get((frame, instance.index))
                owner = tracks.get(owner_id) if owner_id else None
                owner_observation = (
                    owner.observations.get(frame) if owner is not None else None
                )
                is_existing_child = (
                    owner is not None
                    and owner.first_frame == frame
                    and owner_observation is not None
                    and owner_observation.instance.index == instance.index
                )

                if is_existing_child and owner is not None:
                    owner.origin = "division_child"
                    owner.parent_track_id = parent.track_id
                    child_track_ids.append(owner.track_id)
                    continue

                child_id = _next_track_id(tracks)
                child = TrackState(
                    track_id=child_id,
                    class_label=instance.class_label,
                    first_frame=frame,
                    last_frame=frame,
                    origin="division_child",
                    parent_track_id=parent.track_id,
                )

                if owner is parent and owner_observation is not None:
                    moved_frames: list[int] = []
                    for moved_frame in sorted(
                        moved_frame
                        for moved_frame in parent.observations
                        if moved_frame >= frame
                    ):
                        observation = parent.observations.pop(moved_frame)
                        if moved_frame == frame:
                            observation.match_method = "division_child_split"
                            observation.evidence = {
                                "division_reconciliation": True,
                                "parent_track_id": parent.track_id,
                                "division_frame": frame,
                                "initial_candidate_cost": observation.cost,
                                "sum_child_overlap_ratio": round(sum_ratio, 6),
                            }
                        child.observations[moved_frame] = observation
                        assignments[(moved_frame, observation.instance.index)] = child_id
                        moved_frames.append(moved_frame)
                    if child.observations:
                        child.first_frame = min(child.observations)
                        child.last_frame = max(child.observations)
                        child.class_label = Counter(
                            observation.instance.class_label
                            for observation in child.observations.values()
                        ).most_common(1)[0][0]
                    reconciliations.append(
                        {
                            "parent_track_id": parent.track_id,
                            "child_track_id": child_id,
                            "frame": frame,
                            "moved_frames": moved_frames,
                            "overlap_ratio": round(item["overlap_ratio"], 6),
                        }
                    )
                elif owner_observation is not None and owner is not None:
                    owner.observations.pop(frame, None)
                    child.observations[frame] = owner_observation
                    assignments[(frame, instance.index)] = child_id
                else:
                    # track_frames assigns every segmented instance to a track.
                    pass

                tracks[child_id] = child
                child_track_ids.append(child_id)

            parent.last_frame = (
                max(parent.observations) if parent.observations else frame - 1
            )
            reconciliations.append(
                {
                    "parent_track_id": parent.track_id,
                    "child_track_ids": child_track_ids,
                    "frame": frame,
                    "sum_overlap_ratio": round(sum_ratio, 6),
                    "status": "split_confirmed",
                }
            )
    return reconciliations
