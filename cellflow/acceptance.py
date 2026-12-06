from __future__ import annotations

from typing import Any

import numpy as np

from .models import EventRecord, TrackState


def _aggregate_track_iou(
    track: TrackState, truth_masks: np.ndarray, gt_index: int
) -> tuple[float, float, int]:
    intersection_sum = 0
    union_sum = 0
    per_frame: list[float] = []
    for frame, observation in sorted(track.observations.items()):
        if frame >= truth_masks.shape[1]:
            continue
        predicted = observation.instance.mask
        truth = truth_masks[gt_index, frame]
        intersection = int(np.logical_and(predicted, truth).sum())
        union = int(np.logical_or(predicted, truth).sum())
        intersection_sum += intersection
        union_sum += union
        per_frame.append(intersection / union if union else 0.0)
    aggregate_iou = intersection_sum / union_sum if union_sum else 0.0
    return aggregate_iou, min(per_frame) if per_frame else 0.0, len(per_frame)


def _mean_centroid_distance(
    track: TrackState, truth_masks: np.ndarray, gt_index: int
) -> float:
    distances: list[float] = []
    for frame, observation in sorted(track.observations.items()):
        if frame >= truth_masks.shape[1]:
            continue
        truth = truth_masks[gt_index, frame]
        if not bool(truth.any()):
            continue
        ys, xs = np.where(truth)
        gt_x = float(xs.mean())
        gt_y = float(ys.mean())
        distances.append(
            float(
                ((observation.instance.centroid_x - gt_x) ** 2
                 + (observation.instance.centroid_y - gt_y) ** 2) ** 0.5
            )
        )
    return float(sum(distances) / len(distances)) if distances else float("inf")


def map_tracks_to_truth(
    tracks: dict[str, TrackState], truth_masks: np.ndarray, gt_track_ids: list[str]
) -> tuple[dict[str, str], dict[str, dict[str, Any]]]:
    score_matrix: list[tuple[float, str, str, float, int]] = []
    for track in tracks.values():
        for gt_index, gt_id in enumerate(gt_track_ids):
            iou, min_iou, frames = _aggregate_track_iou(track, truth_masks, gt_index)
            score_matrix.append((iou, track.track_id, gt_id, min_iou, frames))
    score_matrix.sort(reverse=True, key=lambda item: item[0])
    mapping: dict[str, str] = {}
    details: dict[str, dict[str, Any]] = {}
    used_gt: set[str] = set()
    for iou, predicted_id, gt_id, min_iou, frames in score_matrix:
        if predicted_id in mapping or gt_id in used_gt:
            continue
        mapping[predicted_id] = gt_id
        used_gt.add(gt_id)
        details[predicted_id] = {
            "gt_track_id": gt_id,
            "aggregate_mask_iou": round(iou, 4),
            "min_frame_iou": round(min_iou, 4),
            "compared_frames": frames,
        }
    return mapping, details


def evaluate_acceptance(
    ground_truth: dict[str, Any],
    truth_masks: np.ndarray,
    tracks: dict[str, TrackState],
    events: list[EventRecord],
) -> dict[str, Any]:
    gt_track_ids = list(ground_truth["track_ids"])
    mapping, mapping_details = map_tracks_to_truth(tracks, truth_masks, gt_track_ids)
    gt_to_predicted = {gt_id: pred_id for pred_id, gt_id in mapping.items()}

    event_checks: list[dict[str, Any]] = []
    matched_event_codes: set[str] = set()
    for expected in ground_truth["events"]:
        expected_type = expected["event_type"]
        expected_frame = int(expected["frame"])
        expected_gt_track = expected["track_id"]
        expected_pred_track = gt_to_predicted.get(expected_gt_track)
        candidates = [
            event
            for event in events
            if event.event_type == expected_type and event.frame_index == expected_frame
        ]
        matched_event: EventRecord | None = None
        match_reason = ""
        for event in candidates:
            if expected_type == "division":
                parent_ok = event.track_id == expected_pred_track
                expected_children = [
                    gt_to_predicted.get(gt_id) for gt_id in expected["child_track_ids"]
                ]
                children_ok = set(event.child_track_ids) == set(expected_children)
                if parent_ok and children_ok:
                    matched_event = event
                    match_reason = "parent_and_two_children_mapped"
                    break
            elif expected_type == "occlusion_recovery":
                if event.track_id == expected_pred_track:
                    recovered = any(
                        observation.match_method == "occlusion_recovery"
                        for observation in tracks[event.track_id].observations.values()
                    )
                    if recovered:
                        matched_event = event
                        match_reason = "same_track_recovery_record"
                        break
            else:
                if event.track_id == expected_pred_track:
                    matched_event = event
                    match_reason = "mapped_track_and_exact_frame"
                    break
        check = {
            "expected_event_type": expected_type,
            "expected_frame": expected_frame,
            "expected_gt_track_id": expected_gt_track,
            "expected_predicted_track_id": expected_pred_track,
            "description": expected.get("description", ""),
            "detected": matched_event is not None,
            "matched_event_code": matched_event.event_code if matched_event else None,
            "match_reason": match_reason,
            "candidate_event_codes": [event.event_code for event in candidates],
        }
        if matched_event is not None:
            matched_event_codes.add(matched_event.event_code)
            check["predicted_event"] = matched_event.to_dict()
        event_checks.append(check)

    false_negatives = [
        {
            "event_type": check["expected_event_type"],
            "frame": check["expected_frame"],
            "gt_track_id": check["expected_gt_track_id"],
        }
        for check in event_checks
        if not check["detected"]
    ]
    false_positives = [
        event.to_dict() for event in events if event.event_code not in matched_event_codes
    ]

    replay_checks = []
    for predicted_id in sorted(tracks):
        detail = mapping_details.get(predicted_id)
        if detail is None:
            continue
        track = tracks[predicted_id]
        gt_index = gt_track_ids.index(detail["gt_track_id"])
        mean_centroid_distance = _mean_centroid_distance(
            track, truth_masks, gt_index
        )
        replay_checks.append(
            {
                "predicted_track_id": predicted_id,
                "gt_track_id": detail["gt_track_id"],
                "class_label": track.class_label,
                "frames": track.first_frame,
                "last_frame": track.last_frame,
                "observed_frames": len(track.observations),
                "aggregate_mask_iou": detail["aggregate_mask_iou"],
                "min_frame_mask_iou": detail["min_frame_iou"],
                "mean_centroid_distance_px": round(mean_centroid_distance, 3),
                "same_cell_replay_confirmed": (
                    detail["aggregate_mask_iou"] >= 0.18
                    and detail["min_frame_iou"] >= 0.05
                    and mean_centroid_distance <= 10.0
                ),
            }
        )

    core_types = {"enter", "leave", "division"}
    core_expected = [check for check in event_checks if check["expected_event_type"] in core_types]
    core_detected = [check for check in core_expected if check["detected"]]
    all_replay_confirmed = all(item["same_cell_replay_confirmed"] for item in replay_checks)
    passed = (
        not false_negatives
        and not false_positives
        and all_replay_confirmed
        and len(mapping) == len(gt_track_ids)
    )
    return {
        "passed": passed,
        "criteria": {
            "all_known_events_detected": not false_negatives,
            "no_unexpected_events": not false_positives,
            "all_tracks_mapped_one_to_one": len(mapping) == len(gt_track_ids),
            "all_mask_sequences_replay_same_cell": all_replay_confirmed,
            "replay_mean_iou_threshold": 0.18,
            "replay_min_iou_threshold": 0.05,
            "replay_mean_centroid_distance_threshold_px": 10.0,
        },
        "summary": {
            "expected_events": len(event_checks),
            "detected_events": len(matched_event_codes),
            "core_expected_events": len(core_expected),
            "core_detected_events": len(core_detected),
            "false_negative_count": len(false_negatives),
            "false_positive_count": len(false_positives),
            "mapped_tracks": len(mapping),
            "ground_truth_tracks": len(gt_track_ids),
            "replay_tracks_confirmed": sum(
                1 for item in replay_checks if item["same_cell_replay_confirmed"]
            ),
        },
        "track_mapping": mapping_details,
        "gt_to_predicted": gt_to_predicted,
        "event_checks": event_checks,
        "false_negatives": false_negatives,
        "false_positives": false_positives,
        "replay_checks": replay_checks,
    }
