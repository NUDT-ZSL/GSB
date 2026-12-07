"""Load and serialize local JSON scenario files."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .models import (
    ConfigError,
    PoolConfig,
    RetentionEvent,
    Scenario,
    VolumeConfig,
    WriteRequest,
    validate_scenario,
)


def _as_mapping(value: Any, where: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise ConfigError(f"{where} must be a JSON object")
    return value


def _as_list(value: Any, where: str) -> list[Any]:
    if not isinstance(value, list):
        raise ConfigError(f"{where} must be a JSON array")
    return value


def _integer(value: Any, where: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{where} must be an integer")
    return value


def _string(value: Any, where: str) -> str:
    if not isinstance(value, str):
        raise ConfigError(f"{where} must be a string")
    if not value:
        raise ConfigError(f"{where} must not be empty")
    return value


def _optional_integer(value: Any, where: str) -> int | None:
    if value is None:
        return None
    return _integer(value, where)


def _field(mapping: dict[str, Any], names: tuple[str, ...], where: str) -> Any:
    for name in names:
        if name in mapping:
            return mapping[name]
    raise ConfigError(f"{where} is missing field {names[0]!r}")


def _parse_pool(data: Any) -> PoolConfig:
    pool = _as_mapping(data, "pool")
    physical = _integer(
        _field(
            pool,
            (
                "physical_capacity_bytes",
                "physical_capacity",
                "capacity_bytes",
                "capacity",
            ),
            "pool",
        ),
        "pool.physical_capacity_bytes",
    )
    threshold = _integer(
        pool.get(
            "exhaustion_threshold_bytes",
            pool.get("exhaustion_threshold", 0),
        ),
        "pool.exhaustion_threshold_bytes",
    )
    return PoolConfig(physical, threshold)


def _parse_volume(data: Any, index: int) -> VolumeConfig:
    where = f"volumes[{index}]"
    volume = _as_mapping(data, where)
    volume_id = _string(
        _field(volume, ("volume_id", "id"), where), f"{where}.volume_id"
    )
    capacity = _integer(
        _field(
            volume,
            (
                "declared_capacity_bytes",
                "declared_capacity",
                "capacity_bytes",
                "capacity",
            ),
            where,
        ),
        f"{where}.declared_capacity_bytes",
    )
    priority = _integer(volume.get("priority", 0), f"{where}.priority")
    return VolumeConfig(volume_id, capacity, priority)


def _parse_retention_event(data: Any, index: int, where: str) -> RetentionEvent:
    item_where = f"{where}[{index}]"
    item = _as_mapping(data, item_where)
    event_seq = _integer(
        _field(item, ("event_seq", "seq"), item_where), f"{item_where}.event_seq"
    )
    batch_value = item.get("batch_seq", item.get("batch", 0))
    if isinstance(batch_value, int) and not isinstance(batch_value, bool):
        batch_seq = batch_value
    else:
        batch_seq = 0
    volume_id = _string(
        _field(item, ("volume_id", "volume"), item_where), f"{item_where}.volume_id"
    )
    kind = _string(
        item.get("kind", item.get("type", "snapshot")),
        f"{item_where}.kind",
    )
    retained_bytes = _integer(
        _field(
            item,
            ("retained_bytes", "retained", "bytes"),
            item_where,
        ),
        f"{item_where}.retained_bytes",
    )
    return RetentionEvent(event_seq, batch_seq, volume_id, kind, retained_bytes)


def _parse_write_request(
    data: Any,
    index: int,
    batch_seq_hint: int | None = None,
) -> WriteRequest:
    where = f"write_requests[{index}]"
    item = _as_mapping(data, where)
    request_seq = _integer(
        _field(item, ("request_seq", "seq"), where), f"{where}.request_seq"
    )
    raw_batch = item.get("batch")
    if "batch_seq" in item:
        batch_seq = _integer(item["batch_seq"], f"{where}.batch_seq")
    elif isinstance(raw_batch, int) and not isinstance(raw_batch, bool):
        batch_seq = raw_batch
    elif batch_seq_hint is not None:
        batch_seq = batch_seq_hint
    else:
        batch_seq = 1
    raw_label = item.get("batch_label")
    if raw_label is None and isinstance(raw_batch, str):
        raw_label = raw_batch
    batch_label = _string(
        raw_label if raw_label is not None else f"B{batch_seq}",
        f"{where}.batch",
    )
    volume_id = _string(
        _field(item, ("volume_id", "volume"), where), f"{where}.volume_id"
    )
    bytes_value = _integer(
        _field(item, ("bytes", "size", "bytes_count"), where),
        f"{where}.bytes",
    )
    write_type = _string(
        item.get(
            "write_type",
            item.get("type", item.get("kind", "long_term_copy")),
        ),
        f"{where}.write_type",
    )
    return WriteRequest(
        request_seq,
        batch_seq,
        batch_label,
        volume_id,
        bytes_value,
        write_type,
    )


def _infer_batch_sequences(
    request_items: list[Any],
) -> dict[int, int]:
    """Assign stable batch numbers to label-only requests by first appearance."""

    label_sequences: dict[str, int] = {}
    hints: dict[int, int] = {}
    next_sequence = 1
    for index, item in enumerate(request_items):
        if not isinstance(item, dict):
            continue
        if "batch_seq" in item:
            value = item["batch_seq"]
            if isinstance(value, int) and not isinstance(value, bool):
                next_sequence = max(next_sequence, value + 1)
            continue
        raw_batch = item.get("batch")
        if isinstance(raw_batch, int) and not isinstance(raw_batch, bool):
            next_sequence = max(next_sequence, raw_batch + 1)
            continue
        label = item.get("batch_label")
        if label is None and isinstance(raw_batch, str):
            label = raw_batch
        if not isinstance(label, str) or not label:
            continue
        if label not in label_sequences:
            label_sequences[label] = next_sequence
            next_sequence += 1
        hints[index] = label_sequences[label]
    return hints


def scenario_from_dict(data: Any) -> Scenario:
    root = _as_mapping(data, "scenario")
    pool = _parse_pool(_field(root, ("pool",), "scenario"))
    volumes = tuple(
        _parse_volume(item, index)
        for index, item in enumerate(_as_list(root.get("volumes"), "volumes"))
    )
    events = tuple(
        _parse_retention_event(item, index, "retention_events")
        for index, item in enumerate(
            _as_list(root.get("retention_events", []), "retention_events")
        )
    )
    request_items = _as_list(root.get("write_requests", []), "write_requests")
    batch_hints = _infer_batch_sequences(request_items)
    requests = tuple(
        _parse_write_request(item, index, batch_hints.get(index))
        for index, item in enumerate(request_items)
    )
    incremental = None
    if "incremental_snapshot" in root and root["incremental_snapshot"] is not None:
        incremental = _parse_retention_event(
            root["incremental_snapshot"], 0, "incremental_snapshot"
        )

    description_value = root.get("description", "")
    description = (
        description_value.strip()
        if isinstance(description_value, str)
        else _string(description_value, "description")
    )
    scenario = Scenario(
        seed=_optional_integer(
            root.get("seed", root.get("random_seed")), "seed"
        ),
        pool=pool,
        volumes=volumes,
        retention_events=events,
        write_requests=requests,
        description=description,
        incremental_snapshot=incremental,
    )
    validate_scenario(scenario)
    return scenario


def load_scenario(path: str | Path) -> Scenario:
    with Path(path).open("r", encoding="utf-8") as handle:
        try:
            data = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"invalid JSON in {path}: {exc}") from exc
    return scenario_from_dict(data)


def event_to_dict(event: RetentionEvent) -> dict[str, Any]:
    return {
        "event_seq": event.event_seq,
        "batch_seq": event.batch_seq,
        "volume": event.volume_id,
        "kind": event.kind,
        "retained_bytes": event.retained_bytes,
    }


def request_to_dict(request: WriteRequest) -> dict[str, Any]:
    return {
        "request_seq": request.request_seq,
        "batch_seq": request.batch_seq,
        "batch": request.batch_label,
        "volume": request.volume_id,
        "bytes": request.bytes,
        "write_type": request.write_type,
    }


def scenario_to_dict(scenario: Scenario) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "seed": scenario.seed,
        "description": scenario.description,
        "pool": {
            "physical_capacity_bytes": scenario.pool.physical_capacity_bytes,
            "exhaustion_threshold_bytes": scenario.pool.exhaustion_threshold_bytes,
        },
        "volumes": [
            {
                "volume_id": volume.volume_id,
                "declared_capacity_bytes": volume.declared_capacity_bytes,
                "priority": volume.priority,
            }
            for volume in scenario.volumes
        ],
        "retention_events": [
            event_to_dict(event) for event in scenario.retention_events
        ],
        "write_requests": [
            request_to_dict(request) for request in scenario.write_requests
        ],
    }
    if scenario.incremental_snapshot is not None:
        payload["incremental_snapshot"] = event_to_dict(
            scenario.incremental_snapshot
        )
    return payload


def write_scenario(path: str | Path, scenario: Scenario) -> None:
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    with Path(path).open("w", encoding="utf-8") as handle:
        json.dump(scenario_to_dict(scenario), handle, ensure_ascii=False, indent=2)
        handle.write("\n")
