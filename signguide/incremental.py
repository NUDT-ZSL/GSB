from __future__ import annotations

from copy import deepcopy
from typing import Any

import numpy as np

from .analysis import analyze_project
from .model import validate_project
from .timeline import build_timeline


class EditError(ValueError):
    """Raised when a local edit cannot be applied or its closure is unsafe."""


def apply_local_edit(project: dict[str, Any], edit: dict[str, Any]) -> dict[str, Any]:
    """Apply a supported sentence or hotspot edit and return a new version.

    ``edit`` has the shape::

        {"target": "sentence", "id": "S3", "changes": {...}}
        {"target": "hotspot", "id": "H2", "changes": {...}}

    The version is bumped unless ``new_version`` is supplied.
    """

    target = edit.get("target")
    target_id = edit.get("id")
    changes = edit.get("changes")
    if target not in {"sentence", "hotspot"}:
        raise EditError("edit.target must be sentence or hotspot")
    if not isinstance(changes, dict) or not changes:
        raise EditError("edit.changes must be a non-empty object")
    if not isinstance(target_id, str) or not target_id:
        raise EditError("edit.id is required")

    edited = deepcopy(project)
    if target == "sentence":
        item = next((value for value in edited["sentences"] if value["id"] == target_id), None)
        if item is None:
            raise EditError(f"unknown sentence: {target_id}")
        _apply_sentence_changes(item, changes)
    else:
        item = next((value for value in edited["hotspots"] if value["id"] == target_id), None)
        if item is None:
            raise EditError(f"unknown hotspot: {target_id}")
        _apply_hotspot_changes(item, changes)

    new_version = edit.get("new_version", int(project["version"]) + 1)
    if not isinstance(new_version, int) or new_version <= int(project["version"]):
        raise EditError("new_version must be greater than the current project version")
    edited["version"] = new_version
    validate_project(edited)
    return edited


def _apply_sentence_changes(sentence: dict[str, Any], changes: dict[str, Any]) -> None:
    scalar_keys = {"translation", "rhythm_weight", "duration_frames", "transition_after_frames"}
    unknown = set(changes) - scalar_keys - {"subtitle", "subtitle_text", "subtitle_anchor", "transition_target"}
    if unknown:
        raise EditError(f"unsupported sentence change fields: {', '.join(sorted(unknown))}")
    if "translation" in changes:
        sentence["translation"] = changes["translation"]
    if "rhythm_weight" in changes:
        sentence["rhythm_weight"] = changes["rhythm_weight"]
    if "duration_frames" in changes:
        sentence["duration_frames"] = changes["duration_frames"]
    if "subtitle_text" in changes:
        sentence["subtitle"]["text"] = changes["subtitle_text"]
    if "subtitle_anchor" in changes:
        sentence["subtitle"]["anchor"] = list(changes["subtitle_anchor"])
    if isinstance(changes.get("subtitle"), dict):
        allowed = {"text", "anchor"}
        unknown_subtitle = set(changes["subtitle"]) - allowed
        if unknown_subtitle:
            raise EditError(f"unsupported subtitle change fields: {', '.join(sorted(unknown_subtitle))}")
        sentence["subtitle"].update(changes["subtitle"])
    transition = sentence.setdefault("transition_after", {})
    if "transition_after_frames" in changes:
        transition["frames"] = changes["transition_after_frames"]
    if "transition_target" in changes:
        transition["target"] = changes["transition_target"]


def _apply_hotspot_changes(hotspot: dict[str, Any], changes: dict[str, Any]) -> None:
    allowed = {"anchor", "polygon", "label", "jump_to", "race_priority"}
    unknown = set(changes) - allowed
    if unknown:
        raise EditError(f"unsupported hotspot change fields: {', '.join(sorted(unknown))}")
    for key, value in changes.items():
        hotspot[key] = deepcopy(value)


def _timeline_signature(timeline: dict[str, Any]) -> list[tuple[int, int, int | None, int | None, str | None]]:
    return [
        (
            sentence["body_range"][0],
            sentence["body_range"][1],
            sentence["transition_range"][0] if sentence["transition_range"] else None,
            sentence["transition_range"][1] if sentence["transition_range"] else None,
            sentence["transition_target"],
        )
        for sentence in timeline["sentences"]
    ]


def dependency_closure(
    old_project: dict[str, Any],
    new_project: dict[str, Any],
    edit: dict[str, Any],
) -> dict[str, Any]:
    old_timeline = build_timeline(old_project)
    new_timeline = build_timeline(new_project)
    old_signature = _timeline_signature(old_timeline)
    new_signature = _timeline_signature(new_timeline)
    old_sentence_map = {item["sentence_id"]: item for item in old_timeline["sentences"]}
    new_sentence_map = {item["sentence_id"]: item for item in new_timeline["sentences"]}

    changed_sentence_ids: set[str] = set()
    first_shift_body_start: int | None = None
    max_frames = min(len(old_signature), len(new_signature))
    for index in range(max_frames):
        if old_signature[index] != new_signature[index]:
            sentence_id = old_timeline["sentences"][index]["sentence_id"]
            changed_sentence_ids.update(
                sentence["sentence_id"] for sentence in old_timeline["sentences"][index:]
            )
            first_shift_body_start = min(
                old_signature[index][0],
                new_signature[index][0],
            )
            break
    if len(old_signature) != len(new_signature):
        common = min(len(old_signature), len(new_signature))
        extra_source = old_timeline if len(old_timeline["sentences"]) > len(new_timeline["sentences"]) else new_timeline
        changed_sentence_ids.update(
            sentence["sentence_id"] for sentence in extra_source["sentences"][common:]
        )

    if edit["target"] == "sentence":
        changed_sentence_ids.add(edit["id"])
        if first_shift_body_start is None:
            old_item = old_sentence_map[edit["id"]]
            new_item = new_sentence_map[edit["id"]]
            first_shift_body_start = min(old_item["body_range"][0], new_item["body_range"][0])
    else:
        hotspot = next(value for value in new_project["hotspots"] if value["id"] == edit["id"])
        changed_sentence_ids.add(hotspot["sentence_id"])

    interval_starts: list[int] = []
    interval_ends: list[int] = []
    if first_shift_body_start is not None and (
        old_signature != new_signature or edit["target"] == "sentence"
    ):
        # A duration/transition change can renumber every subsequent frame.
        signature_changed = old_signature != new_signature
        if signature_changed:
            interval_starts.append(first_shift_body_start)
            interval_ends.append(max(old_timeline["frame_count"], new_timeline["frame_count"]) - 1)
        else:
            for sentence_id in changed_sentence_ids:
                if sentence_id in old_sentence_map:
                    interval_starts.append(old_sentence_map[sentence_id]["body_range"][0])
                    interval_ends.append(old_sentence_map[sentence_id]["body_range"][1])
                if sentence_id in new_sentence_map:
                    interval_starts.append(new_sentence_map[sentence_id]["body_range"][0])
                    interval_ends.append(new_sentence_map[sentence_id]["body_range"][1])
    else:
        for sentence_id in changed_sentence_ids:
            if sentence_id in old_sentence_map:
                interval_starts.append(old_sentence_map[sentence_id]["body_range"][0])
                interval_ends.append(old_sentence_map[sentence_id]["body_range"][1])
            if sentence_id in new_sentence_map:
                interval_starts.append(new_sentence_map[sentence_id]["body_range"][0])
                interval_ends.append(new_sentence_map[sentence_id]["body_range"][1])

    if not interval_starts:
        raise EditError("edit produced an empty dependency closure")
    start = min(interval_starts)
    end = max(interval_ends)
    affected_frames = set(range(start, end + 1))
    affected_hotspots = {
        hotspot["id"]
        for hotspot in new_project.get("hotspots", [])
        if hotspot["sentence_id"] in changed_sentence_ids
    }
    affected_subtitles = {
        sentence["subtitle"]["event_id"]
        for sentence in new_project["sentences"]
        if sentence["id"] in changed_sentence_ids
    }
    return {
        "changed_sentences": sorted(changed_sentence_ids),
        "affected_frame_intervals": [[start, end]],
        "affected_frame_count": len(affected_frames),
        "affected_frames": affected_frames,
        "affected_hotspots": sorted(affected_hotspots),
        "affected_subtitles": sorted(affected_subtitles),
    }


def incremental_update(
    old_project: dict[str, Any],
    previous_result: dict[str, Any],
    edit: dict[str, Any],
) -> dict[str, Any]:
    new_project = apply_local_edit(old_project, edit)
    closure = dependency_closure(old_project, new_project, edit)
    affected_frames = closure["affected_frames"]
    previous_frames = previous_result["frames"]

    def reusable(frame: int) -> bool:
        return frame < len(previous_frames) and frame not in affected_frames

    incremental = analyze_project(new_project, previous_frames, reusable)
    full = analyze_project(new_project)
    comparison = compare_runs(incremental, full)
    return {
        "project": new_project,
        "edit": deepcopy(edit),
        "closure": {key: value for key, value in closure.items() if key != "affected_frames"},
        "incremental": incremental,
        "full": full,
        "comparison": comparison,
    }


def compare_runs(left: dict[str, Any], right: dict[str, Any]) -> dict[str, Any]:
    left_frames = left["frames"]
    right_frames = right["frames"]
    first_frame: int | None = None
    first_fields: list[str] = []
    checked_frames = min(len(left_frames), len(right_frames))

    def record_mismatch(frame: int, field: str) -> None:
        nonlocal first_frame, first_fields
        if first_frame is None or frame < first_frame:
            first_frame = frame
            first_fields = [field]
        elif frame == first_frame and field not in first_fields:
            first_fields.append(field)

    for frame in range(checked_frames):
        left_frame = left_frames[frame]
        right_frame = right_frames[frame]
        if left_frame["joint_rotations"].keys() != right_frame["joint_rotations"].keys():
            record_mismatch(frame, "joint_rotations.keys")
        else:
            for joint_name, expected in right_frame["joint_rotations"].items():
                actual = left_frame["joint_rotations"][joint_name]
                if not np.allclose(actual, expected, atol=1e-9, rtol=0.0):
                    record_mismatch(frame, f"joint_rotations.{joint_name}")
        if left_frame["joint_world_rotations"].keys() != right_frame["joint_world_rotations"].keys():
            record_mismatch(frame, "joint_world_rotations.keys")
        else:
            for joint_name, expected in right_frame["joint_world_rotations"].items():
                actual = left_frame["joint_world_rotations"][joint_name]
                if not np.allclose(actual, expected, atol=1e-9, rtol=0.0):
                    record_mismatch(frame, f"joint_world_rotations.{joint_name}")
        for hand_name, expected in right_frame["hands"].items():
            actual = left_frame["hands"][hand_name]
            if not np.allclose(actual, expected, atol=1e-9, rtol=0.0):
                record_mismatch(frame, f"hands.{hand_name}")
        if left_frame["subtitle"] != right_frame["subtitle"]:
            record_mismatch(frame, "subtitle")
        if left_frame["hotspot_states"] != right_frame["hotspot_states"]:
            record_mismatch(frame, "hotspot_states")
        if _collision_signature(left_frame["collisions"]) != _collision_signature(right_frame["collisions"]):
            record_mismatch(frame, "collisions")
        if left_frame["reach_violations"] != right_frame["reach_violations"]:
            record_mismatch(frame, "reach_violations")
        if left_frame["segment"] != right_frame["segment"]:
            record_mismatch(frame, "segment")

    left_timeline = left["timeline"]
    right_timeline = right["timeline"]
    for key, timeline_key in (("subtitle", "subtitle_events"), ("hotspot", "hotspot_events")):
        left_events = {event.get("event_id", event.get("hotspot_id")): event for event in left_timeline[timeline_key]}
        right_events = {event.get("event_id", event.get("hotspot_id")): event for event in right_timeline[timeline_key]}
        for event_id in sorted(set(left_events) | set(right_events)):
            left_event = left_events.get(event_id)
            right_event = right_events.get(event_id)
            if left_event is None or right_event is None:
                record_mismatch(0, f"{key}_ranges.{event_id}")
                continue
            if left_event["ranges"] != right_event["ranges"]:
                starts = [range_value[0] for range_value in left_event["ranges"] + right_event["ranges"]]
                record_mismatch(min(starts, default=0), f"{key}_ranges.{event_id}")

    if len(left_frames) != len(right_frames):
        frame = checked_frames
        record_mismatch(frame, "frame_count")
    match = first_frame is None
    return {
        "match": match,
        "first_divergence_frame": first_frame,
        "first_divergence_fields": first_fields,
        "compared_frames": checked_frames,
        "left_frame_count": len(left_frames),
        "right_frame_count": len(right_frames),
        "fields_compared": [
            "joint_rotations",
            "joint_world_rotations",
            "hands",
            "subtitle",
            "subtitle_ranges",
            "hotspot_states",
            "hotspot_ranges",
            "collisions",
            "reach_violations",
            "segment",
            "frame_count",
        ],
    }


def _collision_signature(records: list[dict[str, Any]]) -> list[tuple[Any, ...]]:
    return [
        (
            record["hand"],
            record["collider_id"],
            float(record["depth"]),
            record["rank"],
            record["primary"],
        )
        for record in records
    ]

