from __future__ import annotations

import hashlib
import json
from collections import Counter
from pathlib import Path
from typing import Any, Iterable

from .errors import BusinessError, ERROR_CODES
from .models import (
    DeviceDeclaration,
    EventRecord,
    LoadedInputs,
    MemberDeclaration,
    ValidationOutcome,
)


REQUIRED_FILES = (
    "members.json",
    "devices.json",
    "events.json",
    "sample_stream.jsonl",
)


def _sha256(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _read_bytes(path: Path) -> bytes:
    if not path.is_file():
        raise BusinessError(1001, f"required input file is missing: {path.name}")
    return path.read_bytes()


def _parse_json(path: Path, data: bytes) -> Any:
    try:
        return json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise BusinessError(
            1002,
            f"input JSON is invalid: {path.name}",
            {"file": path.name, "reason": str(exc)},
        ) from exc


def _as_items(value: Any, key: str) -> list[Any]:
    if isinstance(value, list):
        return value
    if isinstance(value, dict) and isinstance(value.get(key), list):
        return value[key]
    raise BusinessError(
        1002,
        f"{key} input must be a JSON list",
        {"expected_key": key},
    )


def _int_value(value: Any, default: int | None = None) -> int | None:
    if value is None:
        return default
    if isinstance(value, bool):
        raise ValueError("boolean is not an integer")
    return int(value)


def _normalize_member(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"_malformed": True, "index": index, "original": raw}
    member_id = raw.get("member_id", raw.get("id"))
    instrument_type = raw.get("instrument_type", raw.get("device_type"))
    step_samples = raw.get("step_samples", raw.get("batch_size"))
    quota = raw.get("gpu_quota_mb", raw.get("quota_mb", raw.get("gpu_quota")))
    return {
        "member_id": member_id,
        "instrument_type": instrument_type,
        "step_samples": step_samples,
        "gpu_quota_mb": quota,
        "index": index,
        "original": raw,
    }


def _normalize_device(raw: Any, index: int) -> dict[str, Any]:
    if not isinstance(raw, dict):
        return {"_malformed": True, "index": index, "original": raw}
    device_id = raw.get("device_id", raw.get("id"))
    instrument_type = raw.get("instrument_type", raw.get("device_type"))
    capacity = raw.get(
        "gpu_capacity_mb",
        raw.get("capacity_mb", raw.get("gpu_capacity")),
    )
    max_step = raw.get(
        "max_step_samples",
        raw.get("step_limit", raw.get("batch_limit", 4096)),
    )
    online_value = raw.get("online")
    if online_value is None:
        online_value = str(raw.get("status", "online")).lower() == "online"
    return {
        "device_id": device_id,
        "instrument_type": instrument_type,
        "gpu_capacity_mb": capacity,
        "max_step_samples": max_step,
        "online": bool(online_value),
        "index": index,
        "original": raw,
    }


def _rejection(
    entity: str,
    index: int,
    code: int,
    reason: str,
    identifier: Any,
    original: Any,
) -> dict[str, Any]:
    return {
        "entity": entity,
        "index": index,
        "business_code": code,
        "error_name": ERROR_CODES[code],
        "identifier": identifier,
        "reason": reason,
        "original": original,
    }


def validate_devices(
    entries: Iterable[Any],
) -> tuple[list[DeviceDeclaration], list[dict[str, Any]]]:
    normalized = [_normalize_device(raw, index) for index, raw in enumerate(entries)]
    valid_ids = [
        item["device_id"]
        for item in normalized
        if item.get("device_id") is not None and str(item["device_id"]).strip()
    ]
    duplicate_ids = {
        device_id
        for device_id, count in Counter(valid_ids).items()
        if count > 1
    }
    accepted: list[DeviceDeclaration] = []
    rejections: list[dict[str, Any]] = []
    for item in normalized:
        if item.get("_malformed"):
            rejections.append(
                _rejection(
                    "device",
                    item["index"],
                    2101,
                    "device entry is not an object",
                    None,
                    item["original"],
                )
            )
            continue
        device_id = item["device_id"]
        identifier = None if device_id is None else str(device_id).strip()
        if not identifier:
            rejections.append(
                _rejection(
                    "device",
                    item["index"],
                    2101,
                    "device_id must be a non-empty string",
                    device_id,
                    item["original"],
                )
            )
            continue
        if identifier in duplicate_ids:
            rejections.append(
                _rejection(
                    "device",
                    item["index"],
                    2102,
                    "device_id occurs more than once; all occurrences are rejected",
                    identifier,
                    item["original"],
                )
            )
            continue
        instrument_type = item["instrument_type"]
        if not isinstance(instrument_type, str) or not instrument_type.strip():
            rejections.append(
                _rejection(
                    "device",
                    item["index"],
                    2105,
                    "instrument_type must be a non-empty string",
                    identifier,
                    item["original"],
                )
            )
            continue
        try:
            capacity = _int_value(item["gpu_capacity_mb"])
            max_step = _int_value(item["max_step_samples"])
        except (TypeError, ValueError):
            capacity = None
            max_step = None
        if capacity is None or capacity <= 0:
            rejections.append(
                _rejection(
                    "device",
                    item["index"],
                    2103,
                    "gpu_capacity_mb must be a positive integer",
                    identifier,
                    item["original"],
                )
            )
            continue
        if max_step is None or max_step <= 0:
            rejections.append(
                _rejection(
                    "device",
                    item["index"],
                    2104,
                    "max_step_samples must be a positive integer",
                    identifier,
                    item["original"],
                )
            )
            continue
        accepted.append(
            DeviceDeclaration(
                device_id=identifier,
                instrument_type=instrument_type.strip(),
                gpu_capacity_mb=capacity,
                max_step_samples=max_step,
                online=item["online"],
            )
        )
    return accepted, rejections


def validate_members(
    entries: Iterable[Any],
    devices: list[DeviceDeclaration],
) -> tuple[list[MemberDeclaration], list[dict[str, Any]]]:
    normalized = [_normalize_member(raw, index) for index, raw in enumerate(entries)]
    valid_ids = [
        str(item["member_id"]).strip()
        for item in normalized
        if item.get("member_id") is not None and str(item["member_id"]).strip()
    ]
    duplicate_ids = {
        member_id
        for member_id, count in Counter(valid_ids).items()
        if count > 1
    }
    max_capacity: dict[str, int] = {}
    max_step: dict[str, int] = {}
    for device in devices:
        max_capacity[device.instrument_type] = max(
            max_capacity.get(device.instrument_type, 0),
            device.gpu_capacity_mb,
        )
        max_step[device.instrument_type] = max(
            max_step.get(device.instrument_type, 0),
            device.max_step_samples,
        )

    accepted: list[MemberDeclaration] = []
    rejections: list[dict[str, Any]] = []
    for item in normalized:
        if item.get("_malformed"):
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2007,
                    "member entry is not an object",
                    None,
                    item["original"],
                )
            )
            continue
        member_id = item["member_id"]
        identifier = None if member_id is None else str(member_id).strip()
        if not identifier:
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2007,
                    "member_id must be a non-empty string",
                    member_id,
                    item["original"],
                )
            )
            continue
        if identifier in duplicate_ids:
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2001,
                    "member_id occurs more than once; all occurrences are rejected",
                    identifier,
                    item["original"],
                )
            )
            continue
        instrument_type = item["instrument_type"]
        if (
            not isinstance(instrument_type, str)
            or instrument_type.strip() not in max_capacity
        ):
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2002,
                    "instrument_type is not present in the valid device ledger",
                    identifier,
                    item["original"],
                )
            )
            continue
        instrument_type = instrument_type.strip()
        try:
            step_samples = _int_value(item["step_samples"])
            quota = _int_value(item["gpu_quota_mb"])
        except (TypeError, ValueError):
            step_samples = None
            quota = None
        if quota is None or quota <= 0:
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2004,
                    "gpu_quota_mb must be a positive integer",
                    identifier,
                    item["original"],
                )
            )
            continue
        if step_samples is None or step_samples <= 0:
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2005,
                    "step_samples must be a positive integer",
                    identifier,
                    item["original"],
                )
            )
            continue
        if quota > max_capacity[instrument_type]:
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2003,
                    (
                        "gpu_quota_mb exceeds the maximum capacity of any "
                        f"{instrument_type} device"
                    ),
                    identifier,
                    item["original"],
                )
            )
            continue
        if step_samples > max_step[instrument_type]:
            rejections.append(
                _rejection(
                    "member",
                    item["index"],
                    2006,
                    (
                        "step_samples exceeds the maximum step size of any "
                        f"{instrument_type} device"
                    ),
                    identifier,
                    item["original"],
                )
            )
            continue
        accepted.append(
            MemberDeclaration(
                member_id=identifier,
                instrument_type=instrument_type,
                step_samples=step_samples,
                gpu_quota_mb=quota,
            )
        )
    return accepted, rejections


def _parse_events(entries: Iterable[Any]) -> list[EventRecord]:
    events: list[EventRecord] = []
    seen_ids: set[str] = set()
    previous_time: int | None = None
    for index, raw in enumerate(entries):
        if not isinstance(raw, dict):
            raise BusinessError(
                1002,
                "event entry is not an object",
                {"index": index},
            )
        event_id = raw.get("event_id", raw.get("id"))
        if not isinstance(event_id, str) or not event_id.strip():
            raise BusinessError(
                1002,
                "event_id must be a non-empty string",
                {"index": index},
            )
        event_id = event_id.strip()
        if event_id in seen_ids:
            raise BusinessError(
                1006,
                "event_id occurs more than once",
                {"event_id": event_id, "index": index},
            )
        seen_ids.add(event_id)
        try:
            logical_time = int(raw.get("logical_time", raw.get("time")))
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                1002,
                "logical_time must be an integer",
                {"event_id": event_id},
            ) from exc
        if previous_time is not None and logical_time < previous_time:
            raise BusinessError(
                1006,
                "events must be ordered by non-decreasing logical_time",
                {"event_id": event_id, "previous_time": previous_time},
            )
        previous_time = logical_time
        raw_type = str(raw.get("type", raw.get("event_type", ""))).strip().lower()
        event_type_aliases = {
            "device_failure": "device_failure",
            "failure": "device_failure",
            "device_offline": "device_failure",
            "device_join": "device_join",
            "join": "device_join",
            "candidate_join": "device_join",
            "device_online": "device_join",
        }
        event_type = event_type_aliases.get(raw_type)
        if event_type is None:
            raise BusinessError(
                1002,
                "event type must be device_failure or device_join",
                {"event_id": event_id, "type": raw.get("type")},
            )
        nested_device = raw.get("device") if isinstance(raw.get("device"), dict) else {}
        device_id = raw.get("device_id", nested_device.get("device_id"))
        if not isinstance(device_id, str) or not device_id.strip():
            raise BusinessError(
                1002,
                "event device_id must be a non-empty string",
                {"event_id": event_id},
            )
        try:
            steps = int(
                raw.get(
                    "steps_after_event",
                    raw.get("train_steps_after_event", raw.get("train_steps", 1)),
                )
            )
        except (TypeError, ValueError) as exc:
            raise BusinessError(
                1002,
                "steps_after_event must be a non-negative integer",
                {"event_id": event_id},
            ) from exc
        if steps < 0:
            raise BusinessError(
                1002,
                "steps_after_event must not be negative",
                {"event_id": event_id},
            )
        instrument_type = raw.get("instrument_type", nested_device.get("instrument_type"))
        capacity = raw.get(
            "gpu_capacity_mb",
            nested_device.get(
                "gpu_capacity_mb",
                nested_device.get("capacity_mb"),
            ),
        )
        max_step = raw.get(
            "max_step_samples",
            nested_device.get("max_step_samples"),
        )
        try:
            capacity_value = _int_value(capacity)
            max_step_value = _int_value(max_step)
        except (TypeError, ValueError):
            capacity_value = None
            max_step_value = None
        events.append(
            EventRecord(
                event_id=event_id,
                logical_time=logical_time,
                event_type=event_type,
                device_id=device_id.strip(),
                steps_after_event=steps,
                instrument_type=(
                    instrument_type.strip()
                    if isinstance(instrument_type, str)
                    else None
                ),
                gpu_capacity_mb=capacity_value,
                max_step_samples=max_step_value,
            )
        )
    return events


def _load_sample_stream(path: Path, data: bytes) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    text = data.decode("utf-8")
    stripped = text.lstrip()
    if stripped.startswith("["):
        try:
            value = json.loads(text)
        except json.JSONDecodeError as exc:
            raise BusinessError(
                1002,
                "sample_stream.jsonl contains invalid JSON",
                {"reason": str(exc)},
            ) from exc
        if not isinstance(value, list):
            raise BusinessError(1002, "sample stream JSON must be a list")
        raw_records = value
    else:
        raw_records = []
        for line_number, line in enumerate(text.splitlines(), start=1):
            if not line.strip():
                continue
            try:
                raw_records.append(json.loads(line))
            except json.JSONDecodeError as exc:
                raise BusinessError(
                    1002,
                    "sample stream contains invalid JSON line",
                    {"file": path.name, "line": line_number, "reason": str(exc)},
                ) from exc

    for expected_position, raw in enumerate(raw_records):
        if not isinstance(raw, dict):
            raise BusinessError(
                1004,
                "sample stream record is not an object",
                {"position": expected_position},
            )
        try:
            position = int(raw["position"])
            sample_index = int(raw["sample_index"])
        except (KeyError, TypeError, ValueError) as exc:
            raise BusinessError(
                1004,
                "sample stream record requires integer position and sample_index",
                {"record_index": expected_position},
            ) from exc
        if position != expected_position:
            raise BusinessError(
                1004,
                "sample stream positions must be contiguous and zero-based",
                {"expected": expected_position, "actual": position},
            )
        records.append(
            {
                "position": position,
                "sample_index": sample_index,
            }
        )
    if not records:
        raise BusinessError(1004, "sample stream is empty")
    return records


def _fingerprints(data_dir: Path) -> dict[str, str]:
    fingerprints: dict[str, str] = {}
    for path in sorted(data_dir.iterdir(), key=lambda item: item.name):
        if path.is_file() and (
            path.name.endswith(".json") or path.name.endswith(".jsonl")
        ):
            fingerprints[path.name] = _sha256(path.read_bytes())
    return fingerprints


def _verify_manifest(data_dir: Path) -> None:
    manifest_path = data_dir / "manifest.json"
    if not manifest_path.is_file():
        return
    manifest_data = manifest_path.read_bytes()
    manifest = _parse_json(manifest_path, manifest_data)
    files = manifest.get("files") if isinstance(manifest, dict) else None
    if not isinstance(files, dict):
        raise BusinessError(1003, "manifest files map is missing")
    for name, expected_hash in files.items():
        path = data_dir / name
        if not path.is_file():
            raise BusinessError(
                1003,
                f"manifest-referenced file is missing: {name}",
                {"file": name},
            )
        actual_hash = _sha256(path.read_bytes())
        if actual_hash != expected_hash:
            raise BusinessError(
                1003,
                f"manifest hash mismatch: {name}",
                {"file": name, "expected": expected_hash, "actual": actual_hash},
            )


def load_inputs(data_dir: str | Path) -> LoadedInputs:
    root = Path(data_dir)
    if not root.is_dir():
        raise BusinessError(1001, f"input directory does not exist: {root}")
    _verify_manifest(root)
    data: dict[str, bytes] = {}
    for name in REQUIRED_FILES:
        data[name] = _read_bytes(root / name)

    member_entries = _as_items(_parse_json(root / "members.json", data["members.json"]), "members")
    device_entries = _as_items(_parse_json(root / "devices.json", data["devices.json"]), "devices")
    event_entries = _as_items(_parse_json(root / "events.json", data["events.json"]), "events")
    events = _parse_events(event_entries)
    stream = _load_sample_stream(root / "sample_stream.jsonl", data["sample_stream.jsonl"])
    return LoadedInputs(
        members=member_entries,
        devices=device_entries,
        events=events,
        sample_stream=stream,
        fingerprints=_fingerprints(root),
    )


def load_and_validate(data_dir: str | Path) -> tuple[LoadedInputs, ValidationOutcome]:
    inputs = load_inputs(data_dir)
    devices, device_rejections = validate_devices(inputs.devices)
    members, member_rejections = validate_members(inputs.members, devices)
    return inputs, ValidationOutcome(
        members=members,
        devices=devices,
        rejections=device_rejections + member_rejections,
    )

