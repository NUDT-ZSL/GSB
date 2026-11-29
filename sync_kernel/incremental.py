"""Dependency-closure based incremental trigger recomputation."""

from __future__ import annotations

from copy import deepcopy
import json
from typing import Any

from .engine import (
    DeviceTimeline,
    _build_degradation_records,
    _build_trigger_rows,
    verify_project,
)
from .model import KernelInputError, normalize_project
from .telemetry import normalize_telemetry


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _int(value: Any, default: int | None = None) -> int | None:
    try:
        return int(value)
    except (TypeError, ValueError):
        return default


def _normalize_patch(patch: dict[str, Any], fallback_revision: int) -> dict[str, Any]:
    if not isinstance(patch, dict):
        raise KernelInputError("patch must be an object")
    revision = _int(patch.get("revision", patch.get("order")), fallback_revision)
    patch_id = str(
        patch.get(
            "patch_id",
            patch.get("id", f"patch-rev-{revision}"),
        )
    )
    operations = patch.get("operations", patch.get("ops", []))
    if not isinstance(operations, list):
        raise KernelInputError(f"patch {patch_id!r} operations must be a list")
    normalized = deepcopy(patch)
    normalized["revision"] = revision
    normalized["patch_id"] = patch_id
    normalized["operations"] = operations
    return normalized


def _apply_operations(
    project: dict[str, Any], operations: list[dict[str, Any]], patch_id: str
) -> None:
    devices = {
        str(device.get("device_id", device.get("id"))): device
        for device in project.get("devices", [])
        if isinstance(device, dict)
    }
    events = {
        str(event.get("event_id", event.get("id"))): event
        for event in project.get("events", [])
        if isinstance(event, dict)
    }
    windows = {
        str(window.get("window_id", window.get("id"))): window
        for window in project.get("windows", [])
        if isinstance(window, dict)
    }
    for index, operation in enumerate(operations):
        if not isinstance(operation, dict):
            raise KernelInputError(
                f"patch {patch_id!r} operation {index} is not an object"
            )
        op = str(operation.get("op", "")).lower()
        if op in {"update_event", "set_event", "replace_event_fields"}:
            event_id = str(operation.get("event_id", operation.get("id", "")))
            if event_id not in events:
                raise KernelInputError(
                    f"patch {patch_id!r} references unknown event {event_id!r}"
                )
            fields = operation.get("fields", operation.get("set", {}))
            if not isinstance(fields, dict):
                raise KernelInputError(
                    f"patch {patch_id!r} update_event fields must be an object"
                )
            events[event_id].update(deepcopy(fields))
        elif op == "set_event_compensation":
            event_id = str(operation.get("event_id", operation.get("id", "")))
            if event_id not in events:
                raise KernelInputError(
                    f"patch {patch_id!r} references unknown event {event_id!r}"
                )
            device_id = str(operation.get("device_id", ""))
            if device_id not in devices:
                raise KernelInputError(
                    f"patch {patch_id!r} references unknown device {device_id!r}"
                )
            value = operation.get("value_ms", operation.get("value", 0))
            event = events[event_id]
            compensation = event.get("device_compensation_ms")
            if not isinstance(compensation, dict):
                compensation = {}
            compensation[device_id] = value
            event["device_compensation_ms"] = compensation
        elif op == "set_device_compensation":
            device_id = str(operation.get("device_id", operation.get("id", "")))
            if device_id not in devices:
                raise KernelInputError(
                    f"patch {patch_id!r} references unknown device {device_id!r}"
                )
            devices[device_id]["compensation_ms"] = operation.get(
                "value_ms", operation.get("value", 0)
            )
        elif op in {"update_window", "set_window"}:
            window_id = str(operation.get("window_id", operation.get("id", "")))
            if window_id not in windows:
                raise KernelInputError(
                    f"patch {patch_id!r} references unknown window {window_id!r}"
                )
            fields = operation.get("fields", operation.get("set", {}))
            if not isinstance(fields, dict):
                raise KernelInputError(
                    f"patch {patch_id!r} update_window fields must be an object"
                )
            windows[window_id].update(deepcopy(fields))
        elif op in {"set_device_timeout", "update_device"}:
            device_id = str(operation.get("device_id", operation.get("id", "")))
            if device_id not in devices:
                raise KernelInputError(
                    f"patch {patch_id!r} references unknown device {device_id!r}"
                )
            if op == "set_device_timeout":
                devices[device_id]["lock_timeout_ms"] = operation.get(
                    "lock_timeout_ms", operation.get("value_ms")
                )
            else:
                fields = operation.get("fields", operation.get("set", {}))
                if not isinstance(fields, dict):
                    raise KernelInputError(
                        f"patch {patch_id!r} update_device fields must be an object"
                    )
                devices[device_id].update(deepcopy(fields))
        elif op in {"nop", "noop"}:
            continue
        else:
            raise KernelInputError(
                f"patch {patch_id!r} has unsupported operation {op!r}"
            )


def apply_patch_sequence(
    project_raw: dict[str, Any], patches: list[dict[str, Any]] | dict[str, Any]
) -> dict[str, Any]:
    """Apply patches by revision, independent of arrival order.

    Replayed identical patches are applied once.  Conflicting patches that
    claim the same revision are rejected instead of silently choosing one.
    """

    if isinstance(patches, dict):
        patches = patches.get("patches", [patches])
    if not isinstance(patches, list):
        raise KernelInputError("patch sequence must be a list or an object with patches")
    normalized = [
        _normalize_patch(patch, index + 1) for index, patch in enumerate(patches)
    ]
    by_revision: dict[int, list[dict[str, Any]]] = {}
    for patch in normalized:
        by_revision.setdefault(patch["revision"], []).append(patch)
    unique: dict[tuple[int, str], dict[str, Any]] = {}
    duplicate_count = 0
    for revision in sorted(by_revision):
        for patch in sorted(
            by_revision[revision], key=lambda item: item["patch_id"]
        ):
            key = (revision, patch["patch_id"])
            if key in unique:
                if _canonical_json(unique[key]["operations"]) != _canonical_json(
                    patch["operations"]
                ):
                    raise KernelInputError(
                        f"conflicting patch {patch['patch_id']!r} at revision "
                        f"{revision}"
                    )
                duplicate_count += 1
                continue
            unique[key] = patch
    # Different patch ids at one revision are ambiguous unless one is a no-op;
    # treating them as an ordered set would make the result depend on arrival
    # order.  Reject that case explicitly.
    for revision, entries in by_revision.items():
        identifiers = {entry["patch_id"] for entry in entries}
        if len(identifiers) > 1:
            raise KernelInputError(
                f"multiple different patches claim revision {revision}: "
                f"{sorted(identifiers)}"
            )
    ordered = [
        unique[key]
        for key in sorted(unique, key=lambda item: (item[0], item[1]))
    ]
    result = deepcopy(project_raw)
    for patch in ordered:
        _apply_operations(result, patch["operations"], patch["patch_id"])
    result["_applied_patch_metadata"] = {
        "arrival_patch_ids": [patch["patch_id"] for patch in normalized],
        "applied_patch_ids": [patch["patch_id"] for patch in ordered],
        "applied_revisions": [patch["revision"] for patch in ordered],
        "duplicate_patches_suppressed": duplicate_count,
    }
    return result


def _changed_entities(
    patches: list[dict[str, Any]] | dict[str, Any],
) -> tuple[set[str], set[str], set[str], list[dict[str, Any]]]:
    if isinstance(patches, dict):
        patches = patches.get("patches", [patches])
    changed_events: set[str] = set()
    changed_windows: set[str] = set()
    changed_devices: set[str] = set()
    seeds: list[dict[str, Any]] = []
    for patch in patches:
        if not isinstance(patch, dict):
            continue
        for operation in patch.get("operations", patch.get("ops", [])):
            if not isinstance(operation, dict):
                continue
            op = str(operation.get("op", "")).lower()
            if op in {"update_event", "set_event", "replace_event_fields"}:
                event_id = str(operation.get("event_id", operation.get("id", "")))
                if event_id:
                    changed_events.add(event_id)
                    seeds.append({"kind": "event", "id": event_id})
            elif op == "set_event_compensation":
                event_id = str(operation.get("event_id", operation.get("id", "")))
                if event_id:
                    changed_events.add(event_id)
                    seeds.append({"kind": "event_compensation", "id": event_id})
            elif op in {"update_window", "set_window"}:
                window_id = str(operation.get("window_id", operation.get("id", "")))
                if window_id:
                    changed_windows.add(window_id)
                    seeds.append({"kind": "window", "id": window_id})
            elif op == "set_device_compensation":
                device_id = str(operation.get("device_id", operation.get("id", "")))
                if device_id:
                    changed_devices.add(device_id)
                    seeds.append({"kind": "device_compensation", "id": device_id})
                # A device-level compensation affects every event in which that
                # device participates, so the device seed is enough.
            elif op in {"set_device_timeout", "update_device"}:
                device_id = str(operation.get("device_id", operation.get("id", "")))
                if device_id:
                    changed_devices.add(device_id)
                    seeds.append({"kind": "device", "id": device_id})
    return changed_events, changed_windows, changed_devices, seeds


def dependency_closure(
    updated_project_raw: dict[str, Any],
    patches: list[dict[str, Any]] | dict[str, Any],
    baseline_project_raw: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Return the device/window dependency closure for changed programme data."""

    project = normalize_project(updated_project_raw)
    changed_events, changed_windows, changed_devices, seeds = _changed_entities(
        patches
    )
    baseline_events: dict[str, Any] = {}
    if baseline_project_raw is not None:
        try:
            baseline_project = normalize_project(baseline_project_raw)
            baseline_events = {
                event.event_id: event for event in baseline_project.events
            }
        except (ValueError, KeyError):
            baseline_events = {}
    events_by_id = {event.event_id: event for event in project.events}
    windows = project.windows
    affected_windows: set[str] = set(changed_windows)
    affected_devices: set[str] = set(changed_devices)

    for event_id in changed_events:
        event = events_by_id.get(event_id)
        if event is not None:
            affected_windows.add(event.window_id)
        old_event = baseline_events.get(event_id)
        if old_event is not None:
            affected_windows.add(old_event.window_id)

    # Device compensation changes touch all windows containing that device,
    # including windows inherited through explicit dependency edges.
    for event in project.events:
        if affected_devices.intersection(event.devices):
            affected_windows.add(event.window_id)

    # A window recomputes all of its event/device pairs.
    for event in project.events:
        if event.window_id in affected_windows:
            affected_devices.update(event.devices)

    # Propagate to dependent windows.  A window that depends on a changed
    # window must be recomputed, but changing a dependent window does not
    # retroactively change its upstream dependency.
    changed = True
    while changed:
        changed = False
        for window in windows.values():
            if window.window_id in affected_windows:
                continue
            if any(dependency in affected_windows for dependency in window.depends_on):
                affected_windows.add(window.window_id)
                changed = True
                for event in project.events:
                    if event.window_id == window.window_id:
                        affected_devices.update(event.devices)

    affected_events = [
        event
        for event in project.events
        if event.window_id in affected_windows
    ]
    affected_device_ids = sorted(
        affected_devices
        & {
            device_id
            for event in affected_events
            for device_id in event.devices
        }
    )
    affected_pairs = [
        {"event_id": event.event_id, "device_id": device_id}
        for event in sorted(
            affected_events, key=lambda item: (item.expected_base_ms, item.order)
        )
        for device_id in sorted(event.devices)
        if device_id in affected_device_ids
    ]
    ordered_windows = sorted(
        affected_windows,
        key=lambda window_id: (
            windows[window_id].start_ms if window_id in windows else 0,
            window_id,
        ),
    )
    dependency_edges = []
    for window in windows.values():
        if window.window_id not in affected_windows:
            continue
        for dependency in window.depends_on:
            if dependency in affected_windows:
                dependency_edges.append(
                    {"from": dependency, "to": window.window_id, "kind": "depends_on"}
                )
    return {
        "seeds": seeds,
        "affected_windows": ordered_windows,
        "affected_events": [event.event_id for event in affected_events],
        "affected_devices": affected_device_ids,
        "affected_event_device_pairs": affected_pairs,
        "dependency_edges": sorted(
            dependency_edges,
            key=lambda edge: (edge["from"], edge["to"]),
        ),
    }


def _row_sort_key(row: dict[str, Any]) -> tuple[Any, ...]:
    return (
        row.get("expected_ms") if row.get("expected_ms") is not None else float("inf"),
        row.get("event_id", ""),
        row.get("device_id", ""),
    )


def compare_event_rows(
    incremental_rows: list[dict[str, Any]],
    full_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    """Compare trigger rows and locate the first divergence chronologically."""

    incremental_by_key = {
        (row["event_id"], row["device_id"]): row for row in incremental_rows
    }
    full_by_key = {
        (row["event_id"], row["device_id"]): row for row in full_rows
    }
    union = set(incremental_by_key) | set(full_by_key)
    ordered_keys = sorted(
        union,
        key=lambda key: _row_sort_key(
            full_by_key.get(key) or incremental_by_key[key]
        ),
    )
    for key in ordered_keys:
        incremental = incremental_by_key.get(key)
        full = full_by_key.get(key)
        if incremental is None or full is None:
            return {
                "consistent": False,
                "compared_rows": len(ordered_keys),
                "first_divergence": {
                    "event_id": key[0],
                    "device_id": key[1],
                    "field": "row_present",
                    "incremental": incremental is not None,
                    "full": full is not None,
                },
            }
        fields = sorted(set(incremental) | set(full))
        for field in fields:
            if _canonical_json(incremental.get(field)) != _canonical_json(
                full.get(field)
            ):
                return {
                    "consistent": False,
                    "compared_rows": len(ordered_keys),
                    "first_divergence": {
                        "event_id": key[0],
                        "device_id": key[1],
                        "field": field,
                        "incremental": incremental.get(field),
                        "full": full.get(field),
                    },
                }
    return {
        "consistent": True,
        "compared_rows": len(ordered_keys),
        "first_divergence": None,
    }


def verify_incremental(
    project_raw: dict[str, Any],
    telemetry_raw: dict[str, Any],
    baseline_report: dict[str, Any],
    patches: list[dict[str, Any]] | dict[str, Any],
) -> dict[str, Any]:
    """Recompute only dependency-closed windows and compare with full recompute."""

    updated_raw = apply_patch_sequence(project_raw, patches)
    patch_metadata = updated_raw.pop("_applied_patch_metadata", {})
    closure = dependency_closure(updated_raw, patches, project_raw)
    updated_project = normalize_project(updated_raw)
    telemetry = normalize_telemetry(telemetry_raw, updated_project)
    reports_by_device = telemetry.reports_by_device
    timelines = {
        device.device_id: DeviceTimeline(
            device,
            reports_by_device.get(device.device_id, []),
            updated_project.master,
        )
        for device in updated_project.devices
    }
    degradation_records = _build_degradation_records(updated_project, timelines)
    affected_event_ids = set(closure["affected_events"])
    affected_pairs = {
        (pair["event_id"], pair["device_id"])
        for pair in closure["affected_event_device_pairs"]
    }
    # Include baseline rows in affected windows so rows for removed devices or
    # moved events are removed from the cached result instead of lingering.
    baseline_affected_pairs = {
        (row["event_id"], row["device_id"])
        for row in baseline_report.get("trigger_offsets", [])
        if row.get("window_id") in set(closure["affected_windows"])
    }
    cache_filter_pairs = affected_pairs | baseline_affected_pairs
    recomputed_rows = _build_trigger_rows(
        updated_project,
        telemetry,
        timelines,
        degradation_records,
        event_ids=affected_event_ids,
    )
    recomputed_keys = {
        (row["event_id"], row["device_id"]) for row in recomputed_rows
    }
    missing_affected = affected_pairs - recomputed_keys
    unexpected = recomputed_keys - affected_pairs
    baseline_rows = [
        row
        for row in baseline_report.get("trigger_offsets", [])
        if (row["event_id"], row["device_id"]) not in cache_filter_pairs
    ]
    incremental_rows = baseline_rows + recomputed_rows
    incremental_rows.sort(key=_row_sort_key)

    full_report = verify_project(updated_raw, telemetry_raw)
    full_rows = full_report["trigger_offsets"]
    comparison = compare_event_rows(incremental_rows, full_rows)
    return {
        "schema_version": 1,
        "project_id": updated_project.project_id,
        "patch_application": patch_metadata,
        "dependency_closure": closure,
        "recomputed": {
            "window_count": len(closure["affected_windows"]),
            "event_count": len(affected_event_ids),
            "event_device_pairs": len(affected_pairs),
            "rows": len(recomputed_rows),
            "missing_affected_pairs": sorted(
                [{"event_id": event_id, "device_id": device_id} for event_id, device_id in missing_affected],
                key=lambda item: (item["event_id"], item["device_id"]),
            ),
            "unexpected_pairs": sorted(
                [{"event_id": event_id, "device_id": device_id} for event_id, device_id in unexpected],
                key=lambda item: (item["event_id"], item["device_id"]),
            ),
        },
        "comparison": comparison,
        "incremental_trigger_count": len(incremental_rows),
        "full_trigger_count": len(full_rows),
        "full_result_fingerprint": full_report["result_fingerprint"],
        "updated_summary": full_report["summary"],
    }
