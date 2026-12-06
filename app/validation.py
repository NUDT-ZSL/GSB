from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import (
    DEVICE_DUPLICATE_ID,
    DEVICE_FIELD_INVALID,
    DEVICE_FIELD_MISSING,
    DEVICE_MEMORY_CAPACITY_INVALID,
    DEVICE_TIME_SLICE_CAPACITY_INVALID,
    EVENT_REPLICA_NOT_FOUND,
    EVENT_STREAM_INVALID,
    EVENT_TICK_INVALID,
    REPLICA_DUPLICATE_ID,
    REPLICA_FIELD_INVALID,
    REPLICA_FIELD_MISSING,
    REPLICA_WEIGHT_NON_POSITIVE,
    BusinessError,
    ValidationError,
)
from .models import DeviceSpec, ReplicaSpec


REPLICA_FIELDS = (
    "replica_id",
    "scanner_group",
    "memory_required_mb",
    "estimated_slices",
    "retention_weight",
)

REPLICA_ALIASES = {
    "scanner_group": ("group", "scanner", "scan_group"),
    "memory_required_mb": (
        "required_memory_mb",
        "memory_mb",
        "vram_mb",
        "required_vram_mb",
        "vram_required_mb",
        "gpu_memory_mb",
    ),
    "estimated_slices": (
        "estimated_time_slices",
        "required_time_slices",
        "time_slices",
        "duration_slices",
        "estimated_duration_slices",
        "batch_slices",
    ),
    "retention_weight": ("weight", "retention", "retention_priority"),
}


def _load_list(path: str | Path, root_key: str) -> list[dict[str, Any]]:
    with open(path, "r", encoding="utf-8") as handle:
        value = json.load(handle)
    if isinstance(value, list):
        return value
    if isinstance(value, dict) and isinstance(value.get(root_key), list):
        return value[root_key]
    raise ValueError(f"{path} must contain a list or a '{root_key}' list")


def _integer(value: Any, minimum: int) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= minimum


def validate_replicas(
    raw_replicas: list[dict[str, Any]],
) -> tuple[list[ReplicaSpec], list[BusinessError]]:
    specs: list[ReplicaSpec] = []
    errors: list[BusinessError] = []
    seen: set[str] = set()

    for index, raw in enumerate(raw_replicas):
        if not isinstance(raw, dict):
            errors.append(
                BusinessError(
                    REPLICA_FIELD_MISSING,
                    f"replica declaration at index {index} is not an object",
                    replica_id=f"<index:{index}>",
                )
            )
            continue

        resolved: dict[str, Any] = {}
        for field_name in REPLICA_FIELDS:
            value = raw.get(field_name)
            if value is None:
                for alias in REPLICA_ALIASES.get(field_name, ()):
                    if raw.get(alias) is not None:
                        value = raw[alias]
                        break
            if value is None:
                errors.append(
                    BusinessError(
                        REPLICA_FIELD_MISSING,
                        f"replica declaration is missing required field '{field_name}'",
                        replica_id=str(raw.get("replica_id") or f"<index:{index}>"),
                        details={"field": field_name, "index": index},
                    )
                )
            resolved[field_name] = value

        replica_id = resolved.get("replica_id")
        if not isinstance(replica_id, str) or not replica_id.strip():
            if resolved.get("replica_id") is not None:
                errors.append(
                    BusinessError(
                        REPLICA_FIELD_INVALID,
                        "replica_id must be a non-empty string",
                        replica_id=str(resolved.get("replica_id")),
                    )
                )
                resolved["replica_id"] = None
            continue
        replica_id = replica_id.strip()

        if replica_id in seen:
            errors.append(
                BusinessError(
                    REPLICA_DUPLICATE_ID,
                    f"duplicate replica_id '{replica_id}'",
                    replica_id=replica_id,
                )
            )
            continue
        seen.add(replica_id)

        group = resolved.get("scanner_group")
        if group is not None and (not isinstance(group, str) or not group.strip()):
            errors.append(
                BusinessError(
                    REPLICA_FIELD_INVALID,
                    "scanner_group must be a non-empty string",
                    replica_id=replica_id,
                    details={"field": "scanner_group"},
                )
            )

        memory = resolved.get("memory_required_mb")
        if memory is not None and not _integer(memory, 1):
            errors.append(
                BusinessError(
                    REPLICA_FIELD_INVALID,
                    "memory_required_mb must be a positive integer",
                    replica_id=replica_id,
                    details={"field": "memory_required_mb"},
                )
            )

        slices = resolved.get("estimated_slices")
        if slices is not None and not _integer(slices, 1):
            errors.append(
                BusinessError(
                    REPLICA_FIELD_INVALID,
                    "estimated_slices must be a positive integer",
                    replica_id=replica_id,
                    details={"field": "estimated_slices"},
                )
            )

        weight = resolved.get("retention_weight")
        if weight is not None:
            if isinstance(weight, bool) or not isinstance(weight, (int, float)):
                errors.append(
                    BusinessError(
                        REPLICA_FIELD_INVALID,
                        "retention_weight must be numeric",
                        replica_id=replica_id,
                        details={"field": "retention_weight"},
                    )
                )
            elif float(weight) <= 0:
                errors.append(
                    BusinessError(
                        REPLICA_WEIGHT_NON_POSITIVE,
                        "retention_weight must be greater than zero",
                        replica_id=replica_id,
                        details={"field": "retention_weight", "value": weight},
                    )
                )

        if (
            isinstance(replica_id, str)
            and isinstance(group, str)
            and _integer(memory, 1)
            and _integer(slices, 1)
            and isinstance(weight, (int, float))
            and not isinstance(weight, bool)
            and float(weight) > 0
        ):
            specs.append(
                ReplicaSpec(
                    replica_id=replica_id,
                    scanner_group=group.strip(),
                    memory_required_mb=int(memory),
                    estimated_slices=int(slices),
                    retention_weight=float(weight),
                )
            )

    return specs, errors


def validate_devices(
    raw_devices: list[dict[str, Any]],
) -> tuple[list[DeviceSpec], list[BusinessError]]:
    specs: list[DeviceSpec] = []
    errors: list[BusinessError] = []
    seen: set[str] = set()

    for index, raw in enumerate(raw_devices):
        if not isinstance(raw, dict):
            errors.append(
                BusinessError(
                    DEVICE_FIELD_MISSING,
                    f"device declaration at index {index} is not an object",
                    device_id=f"<index:{index}>",
                )
            )
            continue
        device_id = raw.get("device_id")
        if not isinstance(device_id, str) or not device_id.strip():
            errors.append(
                BusinessError(
                    DEVICE_FIELD_MISSING,
                    "device declaration is missing required field 'device_id'",
                    device_id=str(device_id) if device_id is not None else f"<index:{index}>",
                    details={"field": "device_id", "index": index},
                )
            )
            continue
        device_id = device_id.strip()
        if device_id in seen:
            errors.append(
                BusinessError(
                    DEVICE_DUPLICATE_ID,
                    f"duplicate device_id '{device_id}'",
                    device_id=device_id,
                )
            )
            continue
        seen.add(device_id)

        capacity = raw.get("time_slice_capacity")
        if capacity is None:
            capacity = raw.get("slot_capacity")
        if capacity is None:
            capacity = raw.get("max_time_slices")
        if capacity is None:
            errors.append(
                BusinessError(
                    DEVICE_FIELD_MISSING,
                    "device declaration is missing required field "
                    "'time_slice_capacity'",
                    device_id=device_id,
                    details={"field": "time_slice_capacity"},
                )
            )
        elif not _integer(capacity, 1):
            errors.append(
                BusinessError(
                    DEVICE_TIME_SLICE_CAPACITY_INVALID,
                    "time_slice_capacity must be a positive integer",
                    device_id=device_id,
                    details={"field": "time_slice_capacity", "value": capacity},
                )
            )

        memory = raw.get("memory_capacity_mb")
        if memory is None:
            memory = raw.get("memory_limit_mb")
        if memory is None:
            memory = raw.get("gpu_memory_capacity_mb")
        if memory is None:
            errors.append(
                BusinessError(
                    DEVICE_FIELD_MISSING,
                    "device declaration is missing required field "
                    "'memory_capacity_mb'",
                    device_id=device_id,
                    details={"field": "memory_capacity_mb"},
                )
            )
        elif not _integer(memory, 1):
            errors.append(
                BusinessError(
                    DEVICE_MEMORY_CAPACITY_INVALID,
                    "memory_capacity_mb must be a positive integer",
                    device_id=device_id,
                    details={"field": "memory_capacity_mb", "value": memory},
                )
            )

        slice_seconds = raw.get("time_slice_seconds", 30)
        if not _integer(slice_seconds, 1):
            errors.append(
                BusinessError(
                    DEVICE_FIELD_INVALID,
                    "time_slice_seconds must be a positive integer",
                    device_id=device_id,
                    details={"field": "time_slice_seconds"},
                )
            )

        if (
            _integer(capacity, 1)
            and _integer(memory, 1)
            and _integer(slice_seconds, 1)
        ):
            specs.append(
                DeviceSpec(
                    device_id=device_id,
                    time_slice_capacity=int(capacity),
                    memory_capacity_mb=int(memory),
                    time_slice_seconds=int(slice_seconds),
                )
            )

    return specs, errors


def load_and_validate(
    replicas_path: str | Path,
    devices_path: str | Path,
) -> tuple[list[ReplicaSpec], list[DeviceSpec], list[BusinessError]]:
    raw_replicas = _load_list(replicas_path, "replicas")
    raw_devices = _load_list(devices_path, "devices")
    replicas, replica_errors = validate_replicas(raw_replicas)
    devices, device_errors = validate_devices(raw_devices)
    return replicas, devices, replica_errors + device_errors


def require_valid(
    replicas_path: str | Path,
    devices_path: str | Path,
) -> tuple[list[ReplicaSpec], list[DeviceSpec]]:
    replicas, devices, errors = load_and_validate(replicas_path, devices_path)
    if errors:
        raise ValidationError(errors)
    if not devices:
        raise ValidationError(
            [BusinessError(DEVICE_FIELD_MISSING, "at least one device is required")]
        )
    return replicas, devices


def validate_event_stream(
    raw_stream: dict[str, Any],
    replicas: list[ReplicaSpec],
) -> list[BusinessError]:
    errors: list[BusinessError] = []
    known = {replica.replica_id for replica in replicas}
    events = raw_stream.get("events")
    if not isinstance(events, list):
        return [
            BusinessError(
                EVENT_STREAM_INVALID,
                "event stream must contain an 'events' list",
            )
        ]
    seen_event_ids: set[str] = set()
    for index, event in enumerate(events):
        if not isinstance(event, dict):
            errors.append(
                BusinessError(
                    EVENT_STREAM_INVALID,
                    f"event at index {index} is not an object",
                )
            )
            continue
        event_id = event.get("event_id")
        if not isinstance(event_id, str) or not event_id:
            errors.append(
                BusinessError(
                    EVENT_STREAM_INVALID,
                    f"event at index {index} has no valid event_id",
                )
            )
        elif event_id in seen_event_ids:
            errors.append(
                BusinessError(
                    EVENT_STREAM_INVALID,
                    f"duplicate event_id '{event_id}'",
                )
            )
        else:
            seen_event_ids.add(event_id)
        tick = event.get("tick", event.get("logical_tick"))
        if not _integer(tick, 0):
            errors.append(
                BusinessError(
                    EVENT_TICK_INVALID,
                    "event tick must be a non-negative integer",
                    tick=tick if isinstance(tick, int) else None,
                )
            )
        event_type = event.get("type", event.get("event_type"))
        if event_type not in {"request", "complete", "renew"}:
            errors.append(
                BusinessError(
                    EVENT_STREAM_INVALID,
                    "event type must be request, complete, or renew",
                    details={"event_id": event_id, "type": event_type},
                )
            )
        replica_id = event.get("replica_id")
        if not isinstance(replica_id, str) or replica_id not in known:
            errors.append(
                BusinessError(
                    EVENT_REPLICA_NOT_FOUND,
                    f"event references unknown replica '{replica_id}'",
                    replica_id=str(replica_id),
                    details={"event_id": event_id},
                )
            )
        if event_type == "renew":
            extra = event.get("extra_slices", 1)
            if not _integer(extra, 1):
                errors.append(
                    BusinessError(
                        EVENT_STREAM_INVALID,
                        "renew extra_slices must be a positive integer",
                        replica_id=str(replica_id),
                        details={"event_id": event_id},
                    )
                )
    return errors


def load_event_stream(
    path: str | Path,
    replicas: list[ReplicaSpec],
) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        stream = json.load(handle)
    errors = validate_event_stream(stream, replicas)
    if errors:
        raise ValidationError(errors)
    return stream

