"""Load and validate batch events, alerts and instance-to-batch mappings."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .domain import normalize_event_type, normalize_severity
from .io_utils import (
    clean_text,
    endpoint_key,
    parse_batch_seq,
    parse_logical_time,
    read_json,
    read_jsonl_records,
)


@dataclass
class LoadResult:
    batch_events: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[dict[str, Any]] = field(default_factory=list)
    mappings: list[dict[str, Any]] = field(default_factory=list)
    errors: list[dict[str, Any]] = field(default_factory=list)
    manifest: dict[str, Any] = field(default_factory=dict)
    truth: dict[str, Any] = field(default_factory=dict)
    paths: dict[str, Path] = field(default_factory=dict)


def _error(
    *,
    stream: str,
    source_file: str | Path,
    source_line: int | None,
    code: str,
    message: str,
    field_path: str,
    batch_id: Any = None,
    alert_id: Any = None,
    instance_id: Any = None,
) -> dict[str, Any]:
    return {
        "stream": stream,
        "source_file": str(source_file),
        "source_line": source_line,
        "batch_id": clean_text(batch_id),
        "alert_id": clean_text(alert_id),
        "instance_id": clean_text(instance_id),
        "field_path": field_path,
        "code": code,
        "message": message,
    }


def _resolve_paths(
    input_dir: str | Path | None,
    batch_events_path: str | Path | None,
    alerts_path: str | Path | None,
    mapping_path: str | Path | None,
) -> dict[str, Path]:
    base = Path(input_dir) if input_dir else Path.cwd()
    return {
        "batch_events": Path(batch_events_path) if batch_events_path else base / "batch_events.jsonl",
        "alerts": Path(alerts_path) if alerts_path else base / "alerts.jsonl",
        "instance_mapping": Path(mapping_path) if mapping_path else base / "instance_mapping.jsonl",
        "manifest": base / "manifest.json",
        "truth": base / "truth.json",
    }


def _load_mappings(path: Path, errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records, parse_errors = read_jsonl_records(path)
    errors.extend(parse_errors)
    mappings: list[dict[str, Any]] = []
    seen_instance_keys: set[tuple[str, str]] = set()

    for line_number, record in records:
        mapping_id = clean_text(record.get("mapping_id") or record.get("id"))
        release_id = clean_text(record.get("release_id")) or "default"
        batch_id = clean_text(record.get("batch_id"))
        instance_id = clean_text(record.get("instance_id"))
        endpoint = clean_text(record.get("endpoint"))

        record_errors: list[dict[str, Any]] = []
        if not batch_id:
            record_errors.append(
                _error(stream="instance_mapping", source_file=path, source_line=line_number,
                       code="MAPPING_BATCH_ID_EMPTY", message="归属映射的 batch_id 不能为空",
                       field_path="batch_id", instance_id=instance_id)
            )
        if not instance_id:
            record_errors.append(
                _error(stream="instance_mapping", source_file=path, source_line=line_number,
                       code="MAPPING_INSTANCE_ID_EMPTY", message="归属映射的 instance_id 不能为空",
                       field_path="instance_id", batch_id=batch_id)
            )
        if not endpoint:
            record_errors.append(
                _error(stream="instance_mapping", source_file=path, source_line=line_number,
                       code="MAPPING_ENDPOINT_EMPTY", message="归属映射的 endpoint 不能为空",
                       field_path="endpoint", batch_id=batch_id, instance_id=instance_id)
            )
        if record_errors:
            errors.extend(record_errors)
            continue

        key = (release_id, instance_id or "")
        if key in seen_instance_keys:
            errors.append(
                _error(stream="instance_mapping", source_file=path, source_line=line_number,
                       code="MAPPING_INSTANCE_DUPLICATE",
                       message=f"实例 {instance_id} 在发布 {release_id} 中存在多条归属映射",
                       field_path="instance_id", batch_id=batch_id, instance_id=instance_id)
            )
            continue
        seen_instance_keys.add(key)

        normalized = dict(record)
        normalized.update(
            {
                "mapping_id": mapping_id or f"MAP-LINE-{line_number}",
                "release_id": release_id,
                "batch_id": batch_id,
                "instance_id": instance_id,
                "endpoint": endpoint,
                "endpoint_key": endpoint_key(endpoint),
                "batch_seq": parse_batch_seq(batch_id, record.get("batch_seq") or record.get("sequence")),
                "traffic_state": clean_text(record.get("traffic_state")) or "active",
            }
        )
        mappings.append(normalized)
    return mappings


def _load_batch_events(path: Path, errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records, parse_errors = read_jsonl_records(path)
    errors.extend(parse_errors)
    events: list[dict[str, Any]] = []

    for line_number, record in records:
        event_id = clean_text(record.get("event_id") or record.get("id"))
        release_id = clean_text(record.get("release_id")) or "default"
        raw_batch_id = record.get("batch_id")
        batch_id = clean_text(raw_batch_id)
        instance_id = clean_text(record.get("instance_id"))
        event_type = normalize_event_type(record.get("event_type"))

        record_errors: list[dict[str, Any]] = []
        if not batch_id:
            record_errors.append(
                _error(stream="batch_events", source_file=path, source_line=line_number,
                       code="BATCH_ID_EMPTY",
                       message="批次事件的 batch_id 不能为空",
                       field_path="batch_id",
                       batch_id=raw_batch_id if isinstance(raw_batch_id, str) else None,
                       instance_id=instance_id)
            )
        if not instance_id:
            record_errors.append(
                _error(stream="batch_events", source_file=path, source_line=line_number,
                       code="INSTANCE_ID_EMPTY",
                       message="批次事件的 instance_id 不能为空",
                       field_path="instance_id", batch_id=batch_id)
            )
        if event_type is None:
            raw_type = record.get("event_type")
            record_errors.append(
                _error(stream="batch_events", source_file=path, source_line=line_number,
                       code="EVENT_TYPE_NOT_ALLOWED",
                       message=(
                           "事件类型必须属于 created/ready/probe_failed/terminated，"
                           f"实际为 {raw_type!r}"
                       ),
                       field_path="event_type", batch_id=batch_id, instance_id=instance_id)
            )
        logical_time: float | None = None
        try:
            logical_time = parse_logical_time(record.get("logical_time") or record.get("logical_clock") or record.get("time"))
        except (ValueError, TypeError) as exc:
            record_errors.append(
                _error(stream="batch_events", source_file=path, source_line=line_number,
                       code="LOGICAL_TIME_INVALID", message=str(exc),
                       field_path="logical_time", batch_id=batch_id, instance_id=instance_id)
            )

        if record_errors:
            errors.extend(record_errors)
            continue

        normalized = dict(record)
        normalized.update(
            {
                "event_id": event_id or f"BE-LINE-{line_number}",
                "release_id": release_id,
                "batch_id": batch_id,
                "instance_id": instance_id,
                "event_type": event_type,
                "logical_time": logical_time,
                "source_line": line_number,
                "batch_seq": parse_batch_seq(
                    batch_id, record.get("batch_seq") or record.get("batch_sequence")
                ),
            }
        )
        events.append(normalized)

    # Stable sort by logical time; Python's sort preserves input order for ties.
    events.sort(key=lambda event: event["logical_time"])
    for sequence, event in enumerate(events, start=1):
        event["sequence"] = sequence
    return events


def _load_alerts(path: Path, endpoint_index: dict[str, list[dict[str, Any]]],
                 errors: list[dict[str, Any]]) -> list[dict[str, Any]]:
    records, parse_errors = read_jsonl_records(path)
    errors.extend(parse_errors)
    alerts: list[dict[str, Any]] = []

    for line_number, record in records:
        alert_id = clean_text(record.get("alert_id") or record.get("id"))
        release_id = clean_text(record.get("release_id")) or "default"
        endpoint = clean_text(record.get("endpoint") or record.get("service_endpoint"))
        severity = normalize_severity(record.get("severity") or record.get("level"))

        trigger_raw = (
            record.get("trigger_time")
            or record.get("triggered_at")
            or record.get("start_time")
            or record.get("first_seen")
        )
        recover_raw = (
            record.get("recover_time")
            or record.get("recovered_at")
            or record.get("end_time")
            or record.get("resolved_at")
        )

        record_errors: list[dict[str, Any]] = []
        if not alert_id:
            record_errors.append(
                _error(
                    stream="alerts", source_file=path, source_line=line_number,
                    code="ALERT_ID_EMPTY", message="告警的 alert_id 不能为空",
                    field_path="alert_id",
                )
            )
        if not endpoint:
            record_errors.append(
                _error(stream="alerts", source_file=path, source_line=line_number,
                       code="ALERT_ENDPOINT_EMPTY", message="告警的 endpoint 不能为空",
                       field_path="endpoint", alert_id=alert_id)
            )
        elif endpoint_key(endpoint) not in endpoint_index:
            record_errors.append(
                _error(stream="alerts", source_file=path, source_line=line_number,
                       code="ALERT_ENDPOINT_NOT_IN_MAPPING",
                       message=f"告警端点 {endpoint!r} 无法在实例归属映射中找到",
                       field_path="endpoint", alert_id=alert_id)
            )
        if severity is None:
            record_errors.append(
                _error(stream="alerts", source_file=path, source_line=line_number,
                       code="SEVERITY_NOT_ALLOWED",
                       message=(
                           "严重级别必须属于 critical/high/warning/info 或其中文别名，"
                           f"实际为 {record.get('severity')!r}"
                       ),
                       field_path="severity", alert_id=alert_id)
            )
        trigger_time: float | None = None
        recover_time: float | None = None
        try:
            trigger_time = parse_logical_time(trigger_raw)
        except (ValueError, TypeError) as exc:
            record_errors.append(
                _error(stream="alerts", source_file=path, source_line=line_number,
                       code="ALERT_TRIGGER_TIME_INVALID", message=str(exc),
                       field_path="trigger_time", alert_id=alert_id)
            )
        try:
            recover_time = parse_logical_time(recover_raw)
        except (ValueError, TypeError) as exc:
            record_errors.append(
                _error(stream="alerts", source_file=path, source_line=line_number,
                       code="ALERT_RECOVER_TIME_INVALID", message=str(exc),
                       field_path="recover_time", alert_id=alert_id)
            )
        if (
            trigger_time is not None and recover_time is not None
            and recover_time < trigger_time
        ):
            record_errors.append(
                _error(stream="alerts", source_file=path, source_line=line_number,
                       code="ALERT_RECOVER_BEFORE_TRIGGER",
                       message="告警恢复时刻不能早于触发时刻",
                       field_path="recover_time", alert_id=alert_id)
            )

        if record_errors:
            errors.extend(record_errors)
            continue

        normalized = dict(record)
        normalized.update(
            {
                "alert_id": alert_id,
                "release_id": release_id,
                "endpoint": endpoint,
                "endpoint_key": endpoint_key(endpoint),
                "severity": severity,
                "trigger_time": trigger_time,
                "recover_time": recover_time,
                "alert_type": clean_text(record.get("alert_type") or record.get("type")) or "unknown",
                "category": clean_text(record.get("category")) or "unknown",
                "source_line": line_number,
            }
        )
        alerts.append(normalized)

    alerts.sort(key=lambda alert: (alert["trigger_time"], alert["alert_id"]))
    return alerts


def load_inputs(
    input_dir: str | Path | None = None,
    *,
    batch_events_path: str | Path | None = None,
    alerts_path: str | Path | None = None,
    mapping_path: str | Path | None = None,
) -> LoadResult:
    paths = _resolve_paths(input_dir, batch_events_path, alerts_path, mapping_path)
    for name in ("batch_events", "alerts", "instance_mapping"):
        if not paths[name].exists():
            raise FileNotFoundError(f"缺少输入文件: {paths[name]}")

    errors: list[dict[str, Any]] = []
    mappings = _load_mappings(paths["instance_mapping"], errors)
    endpoint_index: dict[str, list[dict[str, Any]]] = {}
    for mapping in mappings:
        endpoint_index.setdefault(mapping["endpoint_key"], []).append(mapping)

    batch_events = _load_batch_events(paths["batch_events"], errors)
    alerts = _load_alerts(paths["alerts"], endpoint_index, errors)

    manifest: dict[str, Any] = {}
    truth: dict[str, Any] = {}
    if paths["manifest"].exists():
        try:
            manifest = read_json(paths["manifest"])
        except Exception as exc:  # manifest is optional metadata
            errors.append(_error(
                stream="manifest", source_file=paths["manifest"], source_line=None,
                code="MANIFEST_READ_FAILED", message=str(exc), field_path="$",
            ))
    if paths["truth"].exists():
        try:
            truth = read_json(paths["truth"])
        except Exception as exc:
            errors.append(_error(
                stream="truth", source_file=paths["truth"], source_line=None,
                code="TRUTH_READ_FAILED", message=str(exc), field_path="$",
            ))

    return LoadResult(
        batch_events=batch_events,
        alerts=alerts,
        mappings=mappings,
        errors=errors,
        manifest=manifest if isinstance(manifest, dict) else {},
        truth=truth if isinstance(truth, dict) else {},
        paths=paths,
    )
