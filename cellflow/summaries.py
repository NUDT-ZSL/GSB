from __future__ import annotations

from collections import Counter
from typing import Any

from .models import EventRecord, TrackState


def majority_class(track: TrackState) -> str:
    classes = [
        observation.instance.class_label
        for observation in sorted(track.observations.values(), key=lambda item: item.frame)
    ]
    if not classes:
        return track.class_label
    return Counter(classes).most_common(1)[0][0]


def build_track_summary(
    track: TrackState, events: list[EventRecord], frame_count: int
) -> dict[str, Any]:
    ordered_frames = sorted(track.observations)
    frame_displacements: list[float] = []
    path_length = 0.0
    for previous_frame, frame in zip(ordered_frames, ordered_frames[1:]):
        previous_center = track.center_at(previous_frame)
        current_center = track.center_at(frame)
        distance = float(
            ((current_center[0] - previous_center[0]) ** 2
             + (current_center[1] - previous_center[1]) ** 2) ** 0.5
        )
        path_length += distance
        if frame - previous_frame == 1:
            frame_displacements.append(distance)

    track_events = [event for event in events if event.track_id == track.track_id]
    event_counts = Counter(event.event_type for event in track_events)
    survived_frames = track.last_frame - track.first_frame + 1
    observed_frames = len(track.observations)
    return {
        "batch_version": None,
        "track_id": track.track_id,
        "class_label": majority_class(track),
        "origin": track.origin,
        "parent_track_id": track.parent_track_id,
        "first_frame": track.first_frame,
        "last_frame": track.last_frame,
        "survived_frames": survived_frames,
        "observed_frame_count": observed_frames,
        "missing_frame_count": max(0, survived_frames - observed_frames),
        "division_count": track.division_count,
        "occlusion_count": track.occlusion_count,
        "event_counts": dict(event_counts),
        "event_codes": list(track.event_ids),
        "total_path_length": round(path_length, 3),
        "mean_displacement": round(
            sum(frame_displacements) / len(frame_displacements), 4
        )
        if frame_displacements
        else 0.0,
        "frame_displacement_samples": [round(value, 3) for value in frame_displacements],
        "non_continuation_count": len(track.non_continuation),
        "non_continuation": track.non_continuation,
    }


def build_all_summaries(
    tracks: dict[str, TrackState], events: list[EventRecord], frame_count: int
) -> list[dict[str, Any]]:
    return [
        build_track_summary(track, events, frame_count)
        for track in sorted(tracks.values(), key=lambda item: item.track_id)
    ]


def reconcile_summary_counts(
    summaries: list[dict[str, Any]], events: list[EventRecord]
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    events_by_track: dict[str, list[EventRecord]] = {}
    for event in events:
        if event.track_id:
            events_by_track.setdefault(event.track_id, []).append(event)
    for summary in summaries:
        track_id = summary["track_id"]
        track_events = events_by_track.get(track_id, [])
        division_events = [event for event in track_events if event.event_type == "division"]
        recovery_events = [
            event for event in track_events if event.event_type == "occlusion_recovery"
        ]
        enter_events = [event for event in track_events if event.event_type == "enter"]
        leave_events = [event for event in track_events if event.event_type == "leave"]
        boolean_checks = {
            "division_count_matches_events": summary["division_count"] == len(division_events),
            "occlusion_count_matches_events": summary["occlusion_count"]
            == len(recovery_events),
            "event_codes_match": sorted(summary["event_codes"])
            == sorted(event.event_code for event in track_events),
        }
        counts = {
            "enter_event_count": len(enter_events),
            "leave_event_count": len(leave_events),
            "division_event_count": len(division_events),
            "occlusion_recovery_event_count": len(recovery_events),
        }
        rows.append(
            {
                "track_id": track_id,
                "checks": boolean_checks,
                "counts": counts,
                "ok": all(boolean_checks.values()),
            }
        )
    return rows
