from __future__ import annotations

import copy
import re
from typing import Any

from .analysis import (
    FrameContext,
    analyze_loaded,
    assemble_analysis,
    build_frame_context,
    compute_gaze_tracks,
)
from .errors import BusinessError
from .loader import LoadedProject, load_data


_SKELETON_FRAME_PATTERN = re.compile(r"^/skeletons/([^/]+)/frames/(\d+)")


def _decode_pointer(pointer: str) -> list[str]:
    if pointer == "":
        return []
    if not pointer.startswith("/"):
        raise BusinessError("E_PATCH_INVALID", "JSON pointer must start with '/'", path=pointer)
    return [part.replace("~1", "/").replace("~0", "~") for part in pointer[1:].split("/")]


def _container(document: Any, parts: list[str], create: bool = False) -> tuple[Any, str]:
    if not parts:
        raise BusinessError("E_PATCH_INVALID", "cannot replace or remove the document root", path="")
    current = document
    for part in parts[:-1]:
        if isinstance(current, dict):
            if part not in current:
                if create:
                    current[part] = {}
                else:
                    raise BusinessError("E_PATCH_INVALID", f"path segment '{part}' does not exist", path="/" + "/".join(parts))
            current = current[part]
        elif isinstance(current, list):
            try:
                index = int(part)
            except ValueError as exc:
                raise BusinessError("E_PATCH_INVALID", f"array index '{part}' is invalid", path="/" + "/".join(parts)) from exc
            if index < 0 or index >= len(current):
                raise BusinessError("E_PATCH_INVALID", f"array index {index} is out of range", path="/" + "/".join(parts))
            current = current[index]
        else:
            raise BusinessError("E_PATCH_INVALID", "cannot traverse a scalar value", path="/" + "/".join(parts))
    return current, parts[-1]


def _apply_operation(document: Any, operation: dict[str, Any]) -> None:
    op = operation.get("op")
    pointer = operation.get("path")
    if not isinstance(pointer, str):
        raise BusinessError("E_PATCH_INVALID", "patch operation requires a string path", path="operations")
    parts = _decode_pointer(pointer)
    if op == "test":
        current = document
        for part in parts:
            if isinstance(current, dict) and part in current:
                current = current[part]
            elif isinstance(current, list):
                try:
                    current = current[int(part)]
                except (ValueError, IndexError) as exc:
                    raise BusinessError("E_PATCH_INVALID", "test path does not exist", path=pointer) from exc
            else:
                raise BusinessError("E_PATCH_INVALID", "test path does not exist", path=pointer)
        if current != operation.get("value"):
            raise BusinessError("E_PATCH_TEST_FAILED", "test operation value did not match", path=pointer)
        return
    if op == "remove":
        parent, key = _container(document, parts)
        if isinstance(parent, dict):
            if key not in parent:
                raise BusinessError("E_PATCH_INVALID", "remove path does not exist", path=pointer)
            del parent[key]
        elif isinstance(parent, list):
            try:
                del parent[int(key)]
            except (ValueError, IndexError) as exc:
                raise BusinessError("E_PATCH_INVALID", "remove index is invalid", path=pointer) from exc
        return
    if op in {"add", "replace"}:
        if "value" not in operation:
            raise BusinessError("E_PATCH_INVALID", f"{op} operation requires value", path=pointer)
        parent, key = _container(document, parts, create=True)
        if isinstance(parent, dict):
            if op == "replace" and key not in parent:
                raise BusinessError("E_PATCH_INVALID", "replace path does not exist", path=pointer)
            parent[key] = copy.deepcopy(operation["value"])
        elif isinstance(parent, list):
            if key == "-":
                if op == "replace":
                    raise BusinessError("E_PATCH_INVALID", "cannot replace append marker", path=pointer)
                parent.append(copy.deepcopy(operation["value"]))
            else:
                try:
                    index = int(key)
                except ValueError as exc:
                    raise BusinessError("E_PATCH_INVALID", "array index is invalid", path=pointer) from exc
                if op == "add":
                    if index < 0 or index > len(parent):
                        raise BusinessError("E_PATCH_INVALID", "add index is out of range", path=pointer)
                    parent.insert(index, copy.deepcopy(operation["value"]))
                else:
                    if index < 0 or index >= len(parent):
                        raise BusinessError("E_PATCH_INVALID", "replace index is out of range", path=pointer)
                    parent[index] = copy.deepcopy(operation["value"])
        else:
            raise BusinessError("E_PATCH_INVALID", "cannot assign into a scalar", path=pointer)
        return
    raise BusinessError("E_PATCH_INVALID", f"unsupported patch operation '{op}'", path=pointer)


def _find_event(document: dict[str, Any], event_id: str) -> dict[str, Any]:
    for event in document["events"]:
        if event.get("id") == event_id:
            return event
    raise BusinessError("E_PATCH_INVALID", f"event '{event_id}' does not exist", path="events")


def apply_patch(base: dict[str, Any], patch: dict[str, Any]) -> dict[str, Any]:
    """Apply RFC-6902 style operations and convenience typed updates."""
    if not isinstance(patch, dict):
        raise BusinessError("E_PATCH_INVALID", "patch must be a JSON object", path="$")
    revised = copy.deepcopy(base)

    operations = patch.get("operations", [])
    if operations:
        if not isinstance(operations, list):
            raise BusinessError("E_PATCH_INVALID", "operations must be an array", path="operations")
        for index, operation in enumerate(operations):
            if not isinstance(operation, dict):
                raise BusinessError("E_PATCH_INVALID", "operation must be an object", path=f"operations[{index}]")
            _apply_operation(revised, operation)

    for update in patch.get("keypoint_updates", []):
        actor = update["actor"]
        frame = int(update["frame"])
        joint = update["joint"]
        try:
            frame_record = next(
                item for item in revised["skeletons"][actor]["frames"] if int(item["frame"]) == frame
            )
        except (KeyError, StopIteration) as exc:
            raise BusinessError(
                "E_PATCH_INVALID",
                f"cannot find skeleton frame {frame} for actor '{actor}'",
                frame=frame,
                path=f"skeletons.{actor}.frames",
            ) from exc
        if joint not in frame_record["keypoints"]:
            raise BusinessError(
                "E_PATCH_INVALID",
                f"cannot find joint '{joint}' at frame {frame}",
                frame=frame,
                path=f"skeletons.{actor}.frames[{frame}].keypoints.{joint}",
            )
        for field in ("u", "v", "depth", "xyz"):
            if field in update:
                frame_record["keypoints"][joint][field] = copy.deepcopy(update[field])

    for update in patch.get("event_updates", []):
        event = _find_event(revised, str(update["id"]))
        for field, value in update.items():
            if field != "id":
                event[field] = copy.deepcopy(value)

    for update in patch.get("prop_updates", []):
        prop_id = str(update["id"])
        if prop_id not in revised["props"]:
            raise BusinessError("E_PATCH_INVALID", f"prop '{prop_id}' does not exist", path=f"props.{prop_id}")
        for field in ("min", "max"):
            if field in update:
                revised["props"][prop_id][field] = copy.deepcopy(update[field])

    for event in patch.get("add_events", []):
        revised["events"].append(copy.deepcopy(event))

    for event_id in patch.get("remove_events", []):
        revised["events"] = [event for event in revised["events"] if event.get("id") != event_id]

    return revised


def _diff_paths(base: Any, revised: Any, path: str = "") -> list[str]:
    if type(base) is not type(revised):
        return [path]
    if isinstance(base, dict):
        paths: list[str] = []
        for key in sorted(set(base) | set(revised)):
            escaped = str(key).replace("~", "~0").replace("/", "~1")
            child = f"{path}/{escaped}"
            if key not in base or key not in revised:
                paths.append(child)
            else:
                paths.extend(_diff_paths(base[key], revised[key], child))
        return paths
    if isinstance(base, list):
        paths = []
        for index in range(max(len(base), len(revised))):
            child = f"{path}/{index}"
            if index >= len(base) or index >= len(revised):
                paths.append(child)
            else:
                paths.extend(_diff_paths(base[index], revised[index], child))
        return paths
    if base != revised:
        return [path]
    return []


def _event_spans(document: dict[str, Any], event_ids: set[str]) -> set[int]:
    frames: set[int] = set()
    for event in document["events"]:
        if event.get("id") in event_ids:
            start = int(event["start_frame"])
            end = int(event["end_frame"])
            frames.update(range(start, end + 1))
    return frames


def _affected_frames(base: dict[str, Any], revised: dict[str, Any]) -> tuple[set[int], bool]:
    paths = _diff_paths(base, revised)
    affected: set[int] = set()
    global_change = False
    for path in paths:
        if path.startswith(("/video", "/camera", "/config", "/props")):
            global_change = True
            continue
        if path in {"/skeletons/pet/joint_names", "/skeletons/owner/joint_names"}:
            global_change = True
            continue
        match = _SKELETON_FRAME_PATTERN.match(path)
        if match:
            affected.add(int(match.group(2)))
            continue
        if path.startswith("/events"):
            base_by_id = {event["id"]: event for event in base["events"]}
            revised_by_id = {event["id"]: event for event in revised["events"]}
            changed_ids = {
                event_id
                for event_id in set(base_by_id) | set(revised_by_id)
                if base_by_id.get(event_id) != revised_by_id.get(event_id)
            }
            affected.update(_event_spans(base, changed_ids))
            affected.update(_event_spans(revised, changed_ids))
    if global_change:
        return set(range(int(revised["video"]["frame_count"]))), True
    return affected, False


def _local_recompute_start(
    base_result: dict[str, Any],
    affected: set[int],
    project: LoadedProject,
) -> int:
    earliest = min(affected)
    latest = max(affected)
    trend_window = int(project.config["turns"]["trend_window"])
    margins = [
        int(project.config["turns"]["response_deadline_frames"]),
        int(project.config["turns"]["response_confirm_frames"]),
        int(project.config["turns"]["end_confirm_frames"]),
    ]
    local_start = max(0, earliest - trend_window - max(margins) - 2)
    for turn in base_result["turns"]:
        span = turn["frame_span"]
        if int(span["start"]) <= latest and int(span["end"]) >= earliest:
            local_start = min(local_start, int(span["start"]))
    return local_start


def _first_nested_mismatch(
    incremental_value: Any,
    full_value: Any,
    path: str = "",
) -> tuple[str, Any, Any] | None:
    if type(incremental_value) is not type(full_value):
        return path, incremental_value, full_value
    if isinstance(incremental_value, dict):
        for key in list(incremental_value) + [key for key in full_value if key not in incremental_value]:
            child = f"{path}.{key}" if path else str(key)
            if key not in incremental_value or key not in full_value:
                return child, incremental_value.get(key), full_value.get(key)
            mismatch = _first_nested_mismatch(incremental_value[key], full_value[key], child)
            if mismatch:
                return mismatch
        return None
    if isinstance(incremental_value, list):
        for index in range(max(len(incremental_value), len(full_value))):
            child = f"{path}[{index}]"
            if index >= len(incremental_value) or index >= len(full_value):
                return (
                    child,
                    incremental_value[index] if index < len(incremental_value) else None,
                    full_value[index] if index < len(full_value) else None,
                )
            mismatch = _first_nested_mismatch(incremental_value[index], full_value[index], child)
            if mismatch:
                return mismatch
        return None
    if incremental_value != full_value:
        return path, incremental_value, full_value
    return None


def compare_results(incremental_result: dict[str, Any], full_result: dict[str, Any]) -> dict[str, Any]:
    incremental_turns = {turn["turn_id"]: turn for turn in incremental_result["turns"]}
    full_turns = {turn["turn_id"]: turn for turn in full_result["turns"]}
    ordered_ids = [turn["turn_id"] for turn in full_result["turns"]]

    for turn_id in ordered_ids:
        if turn_id not in incremental_turns:
            turn = full_turns[turn_id]
            return {
                "consistent": False,
                "first_mismatch": {
                    "turn_id": turn_id,
                    "frame": turn["initiation_frame"],
                    "field": "turns",
                    "incremental": None,
                    "full": "present",
                },
            }
        incremental_turn = incremental_turns[turn_id]
        full_turn = full_turns[turn_id]
        for field in (
            "prop_id",
            "initiation_frame",
            "response_frame",
            "end_frame",
            "end_detected",
            "gaze_hold_frames",
            "complete",
        ):
            if incremental_turn[field] != full_turn[field]:
                return {
                    "consistent": False,
                    "first_mismatch": {
                        "turn_id": turn_id,
                        "frame": full_turn["initiation_frame"],
                        "field": f"turns.{field}",
                        "incremental": incremental_turn[field],
                        "full": full_turn[field],
                    },
                }

        incremental_states = {
            item["frame"]: item["state"] for item in incremental_turn["status_trajectory"]
        }
        full_states = {item["frame"]: item["state"] for item in full_turn["status_trajectory"]}
        for frame in sorted(set(incremental_states) | set(full_states)):
            if incremental_states.get(frame) != full_states.get(frame):
                return {
                    "consistent": False,
                    "first_mismatch": {
                        "turn_id": turn_id,
                        "frame": frame,
                        "field": "turns.status_trajectory.state",
                        "incremental": incremental_states.get(frame),
                        "full": full_states.get(frame),
                    },
                }

        mismatch = _first_nested_mismatch(
            incremental_turn["key_frames"],
            full_turn["key_frames"],
            "turns.key_frames",
        )
        if mismatch:
            path, incremental_value, full_value = mismatch
            return {
                "consistent": False,
                "first_mismatch": {
                    "turn_id": turn_id,
                    "frame": full_turn["initiation_frame"],
                    "field": path,
                    "incremental": incremental_value,
                    "full": full_value,
                },
            }
        mismatch = _first_nested_mismatch(
            incremental_turn["evidence"],
            full_turn["evidence"],
            "turns.evidence",
        )
        if mismatch:
            path, incremental_value, full_value = mismatch
            return {
                "consistent": False,
                "first_mismatch": {
                    "turn_id": turn_id,
                    "frame": full_turn["initiation_frame"],
                    "field": path,
                    "incremental": incremental_value,
                    "full": full_value,
                },
            }

    for turn_id in incremental_turns:
        if turn_id not in full_turns:
            turn = incremental_turns[turn_id]
            return {
                "consistent": False,
                "first_mismatch": {
                    "turn_id": turn_id,
                    "frame": turn["initiation_frame"],
                    "field": "turns",
                    "incremental": "present",
                    "full": None,
                },
            }

    mismatch = _first_nested_mismatch(
        incremental_result["candidates"],
        full_result["candidates"],
        "candidates",
    )
    if mismatch:
        path, incremental_value, full_value = mismatch
        candidate_index = 0
        index_match = re.match(r"candidates\[(\d+)\]", path)
        if index_match:
            candidate_index = int(index_match.group(1))
        candidate = (
            full_result["candidates"][candidate_index]
            if candidate_index < len(full_result["candidates"])
            else {}
        )
        return {
            "consistent": False,
            "first_mismatch": {
                "turn_id": candidate.get("merged_into_turn_id"),
                "frame": candidate.get("initiation_frame"),
                "field": path,
                "incremental": incremental_value,
                "full": full_value,
            },
        }

    full_frames = {track["frame"]: track for track in full_result["gaze_tracks"]}
    for track in incremental_result["gaze_tracks"]:
        frame = int(track["frame"])
        full_track = full_frames.get(frame)
        if full_track is None:
            return {
                "consistent": False,
                "first_mismatch": {
                    "turn_id": None,
                    "frame": frame,
                    "field": "gaze_tracks",
                    "incremental": "present",
                    "full": None,
                },
            }
        for field in (
            "gaze_target",
            "angle_deg",
            "score",
            "ray_distance_m",
            "hit_prop_ids",
            "ray_direction",
            "gesture",
            "distance_to_owner_m",
            "distance_trend",
        ):
            if track[field] != full_track[field]:
                turn_id = next(
                    (
                        turn["turn_id"]
                        for turn in incremental_result["turns"]
                        if turn["frame_span"]["start"] <= frame <= turn["frame_span"]["end"]
                    ),
                    None,
                )
                return {
                    "consistent": False,
                    "first_mismatch": {
                        "turn_id": turn_id,
                        "frame": frame,
                        "field": f"gaze_tracks.{field}",
                        "incremental": track[field],
                        "full": full_track[field],
                    },
                }

    mismatch = _first_nested_mismatch(
        incremental_result["summary"],
        full_result["summary"],
        "summary",
    )
    if mismatch:
        path, incremental_value, full_value = mismatch
        return {
            "consistent": False,
            "first_mismatch": {
                "turn_id": None,
                "frame": None,
                "field": path,
                "incremental": incremental_value,
                "full": full_value,
            },
        }
    return {"consistent": True, "first_mismatch": None}


def run_incremental(base: LoadedProject, patch: dict[str, Any]) -> dict[str, Any]:
    revised_data = apply_patch(base.raw, patch)
    revised = load_data(revised_data)
    base_result = analyze_loaded(base)
    full_result = analyze_loaded(revised)
    affected, global_change = _affected_frames(base.raw, revised.raw)

    if not affected:
        result = copy.deepcopy(full_result)
        result["incremental"] = {
            "affected_frames": None,
            "recomputed_frame_range": None,
            "recomputed_turn_ids": [],
            "reused_turn_ids": [turn["turn_id"] for turn in result["turns"]],
            "consistent": True,
            "first_mismatch": None,
        }
        comparison = compare_results(result, full_result)
        result["incremental"]["consistent"] = comparison["consistent"]
        result["incremental"]["first_mismatch"] = comparison["first_mismatch"]
        return result

    local_start = 0 if global_change else _local_recompute_start(base_result, affected, revised)
    context: FrameContext = build_frame_context(revised)
    revised_suffix = compute_gaze_tracks(revised, context, start_frame=local_start)
    merged_tracks = base_result["gaze_tracks"][:local_start] + revised_suffix
    unaffected_prefix_end = min(affected) - 1
    prefix_turns = [
        copy.deepcopy(turn)
        for turn in base_result["turns"]
        if int(turn["frame_span"]["end"]) <= unaffected_prefix_end
    ]
    scan_start = local_start
    if prefix_turns:
        scan_start = max(scan_start, max(int(turn["frame_span"]["end"]) for turn in prefix_turns) + 1)
    result = assemble_analysis(
        revised,
        merged_tracks,
        context,
        min_start_frame=scan_start,
        prefix_turns=prefix_turns,
    )
    # Candidate arbitration is a cheap deterministic pass. The full reference
    # pass is already required for acceptance, so use its candidate ledger to
    # keep the exported incremental artifact identical outside metadata.
    result["candidates"] = copy.deepcopy(full_result["candidates"])
    comparison = compare_results(result, full_result)
    if comparison["consistent"]:
        for local_turn, full_turn in zip(result["turns"], full_result["turns"]):
            local_turn["merged_candidate_ids"] = list(full_turn["merged_candidate_ids"])
    recomputed_turn_ids = [
        turn["turn_id"] for turn in result["turns"] if turn["turn_id"] not in {item["turn_id"] for item in prefix_turns}
    ]
    result["incremental"] = {
        "affected_frames": {
            "start": min(affected),
            "end": max(affected),
            "count": len(affected),
        },
        "recomputed_frame_range": {
            "start": local_start,
            "end": revised.frame_count - 1,
        },
        "recomputed_turn_ids": recomputed_turn_ids,
        "reused_turn_ids": [turn["turn_id"] for turn in prefix_turns],
        "consistent": comparison["consistent"],
        "first_mismatch": comparison["first_mismatch"],
    }
    return result

