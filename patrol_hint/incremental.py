"""Local player-edit recomputation with checkpoint dependency closure."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .engine import PatrolHintKernel, _build_result, analyze, analyze_with_snapshots
from .errors import INVALID_INPUT, BusinessError
from .loader import load_config, load_level
from .models import Level
from .serialization import canonical_json_bytes, sha256_json


def incremental_analyze(
    source: Level | dict[str, Any] | str | Path,
    changed_step: int,
    changes: dict[str, Any],
    *,
    verify_full: bool = True,
) -> dict[str, Any]:
    """Apply a local player edit and replay only the dependent suffix.

    The dependency closure starts at ``changed_step``. Replay stops at the first
    step where the new kernel state is indistinguishable from the original state
    snapshot; every later input is unchanged, so the original suffix can be
    copied byte-for-byte. A full replay is also performed by default and the two
    timelines are compared field by field.
    """

    if isinstance(source, Level):
        base_level = source
        base_config = copy.deepcopy(source.raw)
    else:
        base_config = load_config(source)
        base_level = load_level(base_config)

    if not base_level.timeline:
        raise BusinessError(INVALID_INPUT, "cannot patch an empty timeline")
    if changed_step < 0 or changed_step >= base_level.step_count:
        raise BusinessError(
            INVALID_INPUT,
            f"changed_step {changed_step} is outside 0..{base_level.step_count - 1}",
            changed_step,
        )
    if not isinstance(changes, dict):
        raise BusinessError(INVALID_INPUT, "changes must be an object")

    base_run = analyze_with_snapshots(base_level)
    base_records = base_run.result["timeline"]

    modified_config = copy.deepcopy(base_config)
    _patch_player_step(modified_config, changed_step, changes)
    modified_level = load_level(modified_config)
    kernel = PatrolHintKernel(modified_level)
    state = base_run.states_before[changed_step].clone()

    records: list[dict[str, Any]] = copy.deepcopy(base_records[:changed_step])
    recomputed_steps: list[int] = []
    convergence_step: int | None = None
    for step_index in range(changed_step, modified_level.step_count):
        timeline_step = modified_level.timeline[step_index]
        record = kernel.step(timeline_step, state)
        records.append(record)
        recomputed_steps.append(step_index)
        if state.signature() == base_run.states_after[step_index].signature():
            convergence_step = step_index
            records.extend(copy.deepcopy(base_records[step_index + 1 :]))
            break

    prefix_before = base_records[:changed_step]
    prefix_after = records[:changed_step]
    prefix_byte_identical = canonical_json_bytes(prefix_before) == canonical_json_bytes(prefix_after)
    prefix_sha256 = sha256_json(prefix_before)
    if convergence_step is None:
        suffix_byte_identical: bool | None = None
        preserved_suffix_steps: list[int] = []
    else:
        suffix_before = base_records[convergence_step + 1 :]
        suffix_after = records[convergence_step + 1 :]
        suffix_byte_identical = canonical_json_bytes(suffix_before) == canonical_json_bytes(
            suffix_after
        )
        preserved_suffix_steps = (
            [convergence_step + 1, modified_level.step_count - 1]
            if convergence_step + 1 < modified_level.step_count
            else []
        )

    result = _build_result(modified_level, records, state)
    if not recomputed_steps:
        recomputed_steps = []
    affected_end = convergence_step if convergence_step is not None else modified_level.step_count - 1
    result["incremental"] = {
        "changed_step": changed_step,
        "changes": copy.deepcopy(changes),
        "affected_steps": [changed_step, affected_end],
        "recomputed_steps": recomputed_steps,
        "recomputed_count": len(recomputed_steps),
        "converged": convergence_step is not None,
        "convergence_step": convergence_step,
        "preserved_prefix_steps": [0, changed_step - 1] if changed_step else [],
        "prefix_byte_identical": prefix_byte_identical,
        "prefix_sha256": prefix_sha256,
        "preserved_suffix_steps": preserved_suffix_steps,
        "suffix_byte_identical": suffix_byte_identical,
        "dependency_closure": "player step -> alert/memory/budget state suffix",
    }

    if verify_full:
        full = analyze(modified_level)
        comparison = compare_timelines(records, full["timeline"])
        result["incremental"]["comparison"] = comparison
        result["incremental"]["full_equivalent"] = comparison["equal"]
        result["incremental"]["first_divergence_step"] = comparison["first_divergence_step"]
        result["incremental"]["first_divergence_field"] = comparison["first_divergence_field"]
        result["incremental"]["first_divergence"] = (
            None
            if comparison["equal"]
            else {
                "step": comparison["first_divergence_step"],
                "field": comparison["first_divergence_field"],
            }
        )

    return result


def compare_timelines(
    incremental: list[dict[str, Any]],
    full: list[dict[str, Any]],
) -> dict[str, Any]:
    limit = min(len(incremental), len(full))
    for index in range(limit):
        if incremental[index] == full[index]:
            continue
        field_path = _first_difference_field(incremental[index], full[index])
        return {
            "equal": False,
            "first_divergence_step": incremental[index].get("step", index),
            "first_divergence_field": field_path,
            "incremental_value": _value_at_path(incremental[index], field_path),
            "full_value": _value_at_path(full[index], field_path),
        }
    if len(incremental) != len(full):
        return {
            "equal": False,
            "first_divergence_step": limit,
            "first_divergence_field": "timeline",
            "incremental_value": len(incremental),
            "full_value": len(full),
        }
    return {
        "equal": True,
        "first_divergence_step": None,
        "first_divergence_field": None,
        "incremental_value": None,
        "full_value": None,
    }


def _patch_player_step(
    config: dict[str, Any],
    step: int,
    changes: dict[str, Any],
) -> None:
    key = next(
        (
            name
            for name in ("player", "player_sequence", "players", "player_steps")
            if name in config
        ),
        None,
    )
    if key is None:
        raise BusinessError(INVALID_INPUT, "configuration has no player sequence")
    value = config[key]

    if isinstance(value, list):
        if step >= len(value):
            raise BusinessError(INVALID_INPUT, "player patch step is outside the array", step)
        value[step] = _merged_record(value[step], changes)
        return
    if not isinstance(value, dict):
        raise BusinessError(INVALID_INPUT, "player sequence must be an array or object")

    records = value.get("steps", value.get("sequence"))
    if isinstance(records, list):
        if step >= len(records):
            raise BusinessError(INVALID_INPUT, "player patch step is outside steps", step)
        records[step] = _merged_record(records[step], changes)
        return

    positions = value.get("positions", value.get("path", value.get("cells")))
    if not isinstance(positions, list):
        raise BusinessError(INVALID_INPUT, "player sequence cannot be patched")
    if step >= len(positions):
        raise BusinessError(INVALID_INPUT, "player patch step is outside positions", step)
    if "position" in changes:
        positions[step] = changes["position"]
    if "time" in changes:
        times = value.setdefault("times", [index for index in range(len(positions))])
        if not isinstance(times, list):
            raise BusinessError(INVALID_INPUT, "player times is not a patchable array", step)
        while len(times) <= step:
            times.append(step)
        times[step] = changes["time"]
    event_fields = {"event", "target_id", "channel_id", "channel", "completed"}
    if any(field in changes for field in event_fields):
        events = value.setdefault("events", [None for _ in positions])
        if not isinstance(events, list):
            raise BusinessError(INVALID_INPUT, "player events is not a patchable array", step)
        while len(events) <= step:
            events.append(None)
        if "event" in changes:
            event_patch = changes["event"]
            if isinstance(event_patch, dict):
                event_value = copy.deepcopy(event_patch)
            elif isinstance(event_patch, str):
                event_value = {"type": event_patch}
            elif event_patch is None:
                event_value = None
            else:
                raise BusinessError(
                    INVALID_INPUT,
                    "changes.event must be an object, string, or null",
                    step,
                )
        else:
            current_event = events[step]
            if isinstance(current_event, dict):
                event_value = copy.deepcopy(current_event)
            elif isinstance(current_event, str):
                event_value = {"type": current_event}
            else:
                event_value = {}
        if event_value is None:
            event_value = {}
        for field in ("target_id", "channel", "channel_id", "completed"):
            if field in changes:
                event_value[field] = copy.deepcopy(changes[field])
        if "channel_id" in changes:
            event_value.setdefault("channel", changes["channel_id"])
            event_value.setdefault("type", "enter_channel")
        events[step] = event_value or None
    allowed_extra = set(changes) - {
        "position",
        "time",
        "event",
        "target_id",
        "channel_id",
        "channel",
        "completed",
    }
    if allowed_extra:
        raise BusinessError(
            INVALID_INPUT,
            f"unsupported player patch fields: {sorted(allowed_extra)}",
            step,
        )


def _merged_record(record: Any, changes: dict[str, Any]) -> dict[str, Any]:
    if isinstance(record, dict):
        merged = copy.deepcopy(record)
    elif isinstance(record, (list, tuple)) and len(record) >= 2:
        merged = {"position": [record[0], record[1]]}
    else:
        merged = {}
    if "record" in changes:
        replacement = changes["record"]
        if not isinstance(replacement, dict):
            raise BusinessError(INVALID_INPUT, "changes.record must be an object")
        merged = copy.deepcopy(replacement)
        return merged
    if "position" in changes:
        merged["position"] = copy.deepcopy(changes["position"])
    if "time" in changes:
        merged["time"] = changes["time"]
    if "event" in changes:
        merged["event"] = copy.deepcopy(changes["event"])
    for extra_key in ("target_id", "channel_id", "channel", "completed"):
        if extra_key in changes:
            merged[extra_key] = copy.deepcopy(changes[extra_key])
    allowed_extra = set(changes) - {
        "position",
        "time",
        "event",
        "target_id",
        "channel_id",
        "channel",
        "completed",
        "record",
    }
    if allowed_extra:
        raise BusinessError(
            INVALID_INPUT,
            f"unsupported player patch fields: {sorted(allowed_extra)}",
        )
    return merged


def _first_difference_field(left: Any, right: Any, prefix: str = "") -> str:
    if isinstance(left, dict) and isinstance(right, dict):
        for key in sorted(set(left) | set(right)):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in left or key not in right:
                return path
            if left[key] != right[key]:
                return _first_difference_field(left[key], right[key], path)
        return prefix or "$"
    if isinstance(left, list) and isinstance(right, list):
        for index, (left_item, right_item) in enumerate(zip(left, right)):
            if left_item != right_item:
                path = f"{prefix}[{index}]" if prefix else f"[{index}]"
                return _first_difference_field(left_item, right_item, path)
        if len(left) != len(right):
            return prefix or "$"
        return prefix or "$"
    return prefix or "$"


def _value_at_path(value: Any, path: str) -> Any:
    if not path or path == "$":
        return value
    current = value
    import re

    tokens = re.findall(r"([^.\[\]]+)|\[(\d+)\]", path)
    try:
        for name, index in tokens:
            if name:
                current = current[name]
            else:
                current = current[int(index)]
    except (KeyError, IndexError, TypeError):
        return None
    return current
