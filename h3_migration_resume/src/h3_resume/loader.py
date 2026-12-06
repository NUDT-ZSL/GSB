from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .domain import coerce_id, normalize_config, valid_id
from .errors import LoadError, LoadIssue
from .util import canonical_json, read_json, sha256_bytes


@dataclass
class Bundle:
    root: Path
    config: dict[str, Any]
    artifacts: list[dict[str, Any]]
    artifact_by_id: dict[str, dict[str, Any]]
    connections: list[dict[str, Any]]
    connection_by_id: dict[str, dict[str, Any]]
    events: list[dict[str, Any]]
    events_by_connection: dict[str, list[dict[str, Any]]]
    streams: list[dict[str, Any]]
    streams_by_connection: dict[str, list[dict[str, Any]]]
    validations: list[dict[str, Any]]
    validation_by_id: dict[str, dict[str, Any]]
    validation_by_change: dict[str, dict[str, Any]]
    expected: dict[str, Any] | None = None
    fingerprint: str = ""


def issue(
    issues: list[LoadIssue],
    code: str,
    message: str,
    field_path: str,
    *,
    conn_id: str | None = None,
    stream_id: str | None = None,
    artifact_id: str | None = None,
) -> None:
    issues.append(
        LoadIssue(
            code=code,
            message=message,
            field_path=field_path,
            conn_id=conn_id,
            stream_id=stream_id,
            artifact_id=artifact_id,
        )
    )


def load_list_file(path: Path, list_key: str) -> list[Any]:
    if path.suffix == ".jsonl":
        rows: list[Any] = []
        with path.open("r", encoding="utf-8") as handle:
            for line_number, line in enumerate(handle, start=1):
                if not line.strip():
                    continue
                try:
                    rows.append(json.loads(line))
                except json.JSONDecodeError as exc:
                    raise LoadError(
                        [
                            LoadIssue(
                                code="invalid_json",
                                message=f"第 {line_number} 行 JSON 解析失败: {exc.msg}",
                                field_path=f"{path.name}[line {line_number}]",
                            )
                        ]
                    ) from exc
        return rows
    data = read_json(path)
    if isinstance(data, list):
        return data
    if isinstance(data, dict) and isinstance(data.get(list_key), list):
        return data[list_key]
    raise LoadError(
        [
            LoadIssue(
                code="invalid_document",
                message=f"文件必须是数组或包含 {list_key!r} 数组的对象",
                field_path=path.name,
            )
        ]
    )


def first_existing(root: Path, candidates: list[str]) -> Path | None:
    for name in candidates:
        path = root / name
        if path.exists():
            return path
    return None


def integer_value(value: Any, default: int | None = None) -> int | None:
    if value is None:
        return default
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, str):
        try:
            return int(value.strip())
        except ValueError:
            return None
    return None


def event_sort_key(event: dict[str, Any]) -> tuple[Any, ...]:
    return (
        event["logical_time"],
        0 if event["type"] == "address_change" else 1,
        event.get("sequence", 0),
        event["connection_id"],
        event.get("change_id") or event.get("event_id") or "",
    )


def load_bundle(input_dir: str | Path) -> Bundle:
    root = Path(input_dir)
    if not root.is_dir():
        raise LoadError(
            [LoadIssue("input_not_found", f"输入目录不存在: {root}", field_path="$")]
        )

    issues: list[LoadIssue] = []
    config_path = root / "config.json"
    try:
        config = normalize_config(read_json(config_path) if config_path.exists() else None)
    except (ValueError, json.JSONDecodeError) as exc:
        raise LoadError([LoadIssue("invalid_config", str(exc), field_path="config.json")]) from exc

    artifacts_path = first_existing(root, ["artifacts.json", "artifact_catalog.json"])
    connections_path = first_existing(root, ["connections.json", "connection_registry.json"])
    events_path = first_existing(
        root, ["events.jsonl", "events.json", "connection_events.jsonl", "connection_events.json"]
    )
    streams_path = first_existing(root, ["streams.json", "request_streams.json", "stream_registry.json"])
    validations_path = first_existing(
        root, ["validations.json", "path_validations.json", "validation_samples.json"]
    )

    artifacts_raw = _load_or_issue(issues, artifacts_path, "artifacts", "artifacts.json", "missing_file")
    connections_raw = _load_or_issue(issues, connections_path, "connections", "connections.json", "missing_file")
    events_raw = _load_or_issue(issues, events_path, "events", "events.jsonl", "missing_file")
    streams_raw = _load_or_issue(issues, streams_path, "streams", "streams.json", "missing_file")
    validations_raw = _load_or_issue(issues, validations_path, "validations", "validations.json", "missing_file")

    artifacts, artifact_by_id = _parse_artifacts(issues, artifacts_raw)
    connections, connection_by_id = _parse_connections(issues, connections_raw)
    events, events_by_connection = _parse_events(issues, events_raw, events_path, connection_by_id)
    streams, streams_by_connection = _parse_streams(
        issues, streams_raw, streams_path, connection_by_id, artifact_by_id
    )
    validations, validation_by_id, validation_by_change = _parse_validations(
        issues, validations_raw, validations_path, connection_by_id, events
    )
    _cross_validate_events(issues, events, validation_by_id)

    expected = None
    expected_path = root / "expected.json"
    if expected_path.exists():
        try:
            expected = read_json(expected_path)
        except json.JSONDecodeError as exc:
            issue(issues, "invalid_expected_truth", f"expected.json 解析失败: {exc.msg}", "expected.json")

    if issues:
        raise LoadError(issues)

    fingerprint_payload = {
        "config": config,
        "artifacts": [
            {key: value for key, value in artifact.items() if not key.endswith("by_id") and not key.endswith("by_index")}
            for artifact in artifacts
        ],
        "connections": connections,
        "events": [
            {key: value for key, value in event.items() if key != "_input_index"}
            for event in sorted(events, key=event_sort_key)
        ],
        "streams": [{key: value for key, value in stream.items() if key != "shard"} for stream in streams],
        "validations": validations,
    }
    fingerprint = sha256_bytes(canonical_json(fingerprint_payload).encode("utf-8"))

    return Bundle(
        root=root,
        config=config,
        artifacts=artifacts,
        artifact_by_id=artifact_by_id,
        connections=connections,
        connection_by_id=connection_by_id,
        events=events,
        events_by_connection=events_by_connection,
        streams=streams,
        streams_by_connection=streams_by_connection,
        validations=validations,
        validation_by_id=validation_by_id,
        validation_by_change=validation_by_change,
        expected=expected,
        fingerprint=fingerprint,
    )


def _load_or_issue(
    issues: list[LoadIssue],
    path: Path | None,
    list_key: str,
    display_name: str,
    code: str,
) -> list[Any]:
    if path is None:
        issue(issues, code, f"缺少必需输入文件 {display_name}", display_name)
        return []
    try:
        return load_list_file(path, list_key)
    except LoadError as exc:
        issues.extend(exc.issues)
        return []


def _parse_artifacts(
    issues: list[LoadIssue], artifacts_raw: list[Any]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    artifacts: list[dict[str, Any]] = []
    artifact_by_id: dict[str, dict[str, Any]] = {}
    for index, raw_artifact in enumerate(artifacts_raw):
        field_path = f"artifacts[{index}]"
        if not isinstance(raw_artifact, dict):
            issue(issues, "invalid_record", "产物记录必须是对象", field_path)
            continue
        artifact_id = coerce_id(raw_artifact.get("artifact_id") or raw_artifact.get("id"))
        if artifact_id is None or not valid_id(artifact_id):
            issue(issues, "invalid_artifact_id", "产物 ID 非法或为空", f"{field_path}.artifact_id")
            continue
        if artifact_id in artifact_by_id:
            issue(issues, "duplicate_artifact_id", f"重复产物 ID: {artifact_id}", f"{field_path}.artifact_id", artifact_id=artifact_id)
            continue
        size = integer_value(raw_artifact.get("size_bytes", raw_artifact.get("size")), 0)
        if size is None or size < 0:
            issue(issues, "invalid_artifact_size", "size_bytes 必须是非负整数", f"{field_path}.size_bytes", artifact_id=artifact_id)
            size = 0
        shards_raw = raw_artifact.get("shards")
        if not isinstance(shards_raw, list) or not shards_raw:
            issue(issues, "missing_shards", "产物必须包含非空 shards 数组", f"{field_path}.shards", artifact_id=artifact_id)
            shards_raw = []
        shards: list[dict[str, Any]] = []
        seen_shard_ids: set[str] = set()
        seen_indexes: set[int] = set()
        for shard_index, raw_shard in enumerate(shards_raw):
            shard_path = f"{field_path}.shards[{shard_index}]"
            if not isinstance(raw_shard, dict):
                issue(issues, "invalid_record", "分片记录必须是对象", shard_path, artifact_id=artifact_id)
                continue
            index_value = integer_value(raw_shard.get("index", shard_index), shard_index)
            if index_value is None or index_value < 0:
                issue(issues, "invalid_shard_index", "分片 index 必须是非负整数", f"{shard_path}.index", artifact_id=artifact_id)
                continue
            shard_id = coerce_id(raw_shard.get("shard_id") or raw_shard.get("id") or f"{artifact_id}#{index_value:03d}")
            if shard_id is None or not valid_id(shard_id):
                issue(issues, "invalid_shard_id", "分片 ID 非法", f"{shard_path}.shard_id", artifact_id=artifact_id)
                continue
            start = integer_value(raw_shard.get("start", raw_shard.get("start_byte")), 0)
            end = integer_value(raw_shard.get("end", raw_shard.get("end_byte")), size)
            if start is None or end is None or start < 0 or end <= start:
                issue(issues, "invalid_shard_range", "分片范围必须满足 0 <= start < end", f"{shard_path}.start/end", artifact_id=artifact_id)
                continue
            if end > size:
                issue(issues, "shard_out_of_bounds", f"分片结束字节 {end} 超出产物大小 {size}", f"{shard_path}.end", artifact_id=artifact_id)
            if index_value in seen_indexes:
                issue(issues, "duplicate_shard_index", f"分片 index 重复: {index_value}", f"{shard_path}.index", artifact_id=artifact_id)
            if shard_id in seen_shard_ids:
                issue(issues, "duplicate_shard_id", f"分片 ID 重复: {shard_id}", f"{shard_path}.shard_id", artifact_id=artifact_id)
            seen_indexes.add(index_value)
            seen_shard_ids.add(shard_id)
            length = end - start
            declared_length = integer_value(raw_shard.get("length_bytes", raw_shard.get("length")), length)
            if declared_length is not None and declared_length != length:
                issue(issues, "shard_length_mismatch", f"length_bytes={declared_length} 与范围长度 {length} 不一致", f"{shard_path}.length_bytes", artifact_id=artifact_id)
            shard = dict(raw_shard)
            shard.update({"shard_id": shard_id, "index": index_value, "start": start, "end": end, "length": length})
            shards.append(shard)
        artifact = dict(raw_artifact)
        artifact.update({"artifact_id": artifact_id, "size_bytes": size, "shards": shards})
        artifact["shard_by_id"] = {shard["shard_id"]: shard for shard in shards}
        artifact["shard_by_index"] = {shard["index"]: shard for shard in shards}
        artifacts.append(artifact)
        artifact_by_id[artifact_id] = artifact
    return artifacts, artifact_by_id


def _parse_connections(
    issues: list[LoadIssue], connections_raw: list[Any]
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]]]:
    connections: list[dict[str, Any]] = []
    connection_by_id: dict[str, dict[str, Any]] = {}
    for index, raw_connection in enumerate(connections_raw):
        field_path = f"connections[{index}]"
        if not isinstance(raw_connection, dict):
            issue(issues, "invalid_record", "连接记录必须是对象", field_path)
            continue
        connection_id = coerce_id(raw_connection.get("connection_id") or raw_connection.get("id"))
        if connection_id is None or not valid_id(connection_id):
            issue(issues, "invalid_connection_id", "连接 ID 非法或为空", f"{field_path}.connection_id")
            continue
        if connection_id in connection_by_id:
            issue(issues, "duplicate_connection_id", f"重复连接 ID: {connection_id}", f"{field_path}.connection_id", conn_id=connection_id)
            continue
        initial_path = raw_connection.get("initial_path") or raw_connection.get("path")
        if not isinstance(initial_path, dict):
            issue(issues, "missing_initial_path", "缺少 initial_path 对象", f"{field_path}.initial_path", conn_id=connection_id)
            initial_path = {}
        for address_field, alias in (("local_address", "local_addr"), ("remote_address", "remote_addr")):
            value = initial_path.get(address_field)
            if not isinstance(value, str) or not value.strip():
                alias_value = initial_path.get(alias)
                if isinstance(alias_value, str) and alias_value.strip():
                    initial_path[address_field] = alias_value.strip()
                else:
                    issue(issues, "invalid_path_address", f"initial_path.{address_field} 必须是非空字符串", f"{field_path}.initial_path.{address_field}", conn_id=connection_id)
        session_parameters = raw_connection.get("session_parameters") or {}
        if not isinstance(session_parameters, dict):
            issue(issues, "invalid_session_parameters", "session_parameters 必须是对象", f"{field_path}.session_parameters", conn_id=connection_id)
            session_parameters = {}
        declared_time = integer_value(raw_connection.get("declared_time_ms", raw_connection.get("declared_time")), 0)
        if declared_time is None or declared_time < 0:
            issue(issues, "invalid_logical_time", "declared_time 必须是非负整数", f"{field_path}.declared_time", conn_id=connection_id)
            declared_time = 0
        connection = dict(raw_connection)
        connection.update(
            {
                "connection_id": connection_id,
                "initial_path": initial_path,
                "session_parameters": session_parameters,
                "declared_time_ms": declared_time,
            }
        )
        connections.append(connection)
        connection_by_id[connection_id] = connection
    return connections, connection_by_id


def _parse_events(
    issues: list[LoadIssue],
    events_raw: list[Any],
    events_path: Path | None,
    connection_by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    display = events_path.name if events_path else "events"
    events: list[dict[str, Any]] = []
    event_ids: set[str] = set()
    change_ids: set[str] = set()
    events_by_connection: dict[str, list[dict[str, Any]]] = {}
    for index, raw_event in enumerate(events_raw):
        field_path = f"{display}[{index}]"
        if not isinstance(raw_event, dict):
            issue(issues, "invalid_record", "事件必须是对象", field_path)
            continue
        event_type = raw_event.get("type") or raw_event.get("event_type")
        if event_type not in {"address_change", "stream_progress"}:
            issue(issues, "unknown_event_type", f"不支持的事件类型: {event_type!r}", f"{field_path}.type")
            continue
        logical_time = integer_value(
            raw_event.get("logical_time_ms", raw_event.get("logical_time", raw_event.get("time_ms", raw_event.get("time"))))
        )
        if logical_time is None or logical_time < 0:
            issue(issues, "invalid_logical_time", "事件逻辑时刻必须是非负整数", f"{field_path}.logical_time")
            continue
        connection_id = coerce_id(raw_event.get("connection_id"))
        if connection_id is None or not valid_id(connection_id):
            issue(issues, "invalid_connection_id", "事件缺少合法 connection_id", f"{field_path}.connection_id")
            continue
        if connection_id not in connection_by_id:
            issue(issues, "event_connection_not_declared", f"事件指向未声明连接: {connection_id}", f"{field_path}.connection_id", conn_id=connection_id)
        event_id = coerce_id(raw_event.get("event_id"))
        if event_id is not None:
            if event_id in event_ids:
                issue(issues, "duplicate_event_id", f"重复事件 ID: {event_id}", f"{field_path}.event_id", conn_id=connection_id)
            event_ids.add(event_id)
        event = dict(raw_event)
        event.update({"type": event_type, "logical_time": logical_time, "connection_id": connection_id, "_input_index": index})
        if event_type == "address_change":
            change_id = coerce_id(raw_event.get("change_id", raw_event.get("migration_id")))
            if change_id is None or not valid_id(change_id):
                issue(issues, "invalid_change_id", "地址变更事件缺少合法 change_id", f"{field_path}.change_id", conn_id=connection_id)
            elif change_id in change_ids:
                issue(issues, "duplicate_change_id", f"重复地址变更 ID: {change_id}", f"{field_path}.change_id", conn_id=connection_id)
            else:
                change_ids.add(change_id)
                event["change_id"] = change_id
            sequence = integer_value(raw_event.get("sequence"), index + 1)
            event["sequence"] = sequence if sequence is not None and sequence > 0 else index + 1
            new_path = raw_event.get("new_path") or raw_event.get("path")
            if not isinstance(new_path, dict):
                issue(issues, "missing_new_path", "地址变更缺少 new_path 对象", f"{field_path}.new_path", conn_id=connection_id)
            else:
                for address_field, alias in (("local_address", "local_addr"), ("remote_address", "remote_addr")):
                    if not isinstance(new_path.get(address_field), str) or not new_path[address_field].strip():
                        alias_value = new_path.get(alias)
                        if isinstance(alias_value, str) and alias_value.strip():
                            new_path[address_field] = alias_value.strip()
                        else:
                            issue(issues, "invalid_path_address", f"new_path.{address_field} 必须是非空字符串", f"{field_path}.new_path.{address_field}", conn_id=connection_id)
                event["new_path"] = new_path
            if raw_event.get("old_path") is not None and not isinstance(raw_event.get("old_path"), dict):
                issue(issues, "invalid_old_path", "old_path 必须是对象", f"{field_path}.old_path", conn_id=connection_id)
        else:
            stream_id = coerce_id(raw_event.get("stream_id"))
            if stream_id is None or not valid_id(stream_id):
                issue(issues, "invalid_stream_id", "进度事件缺少合法 stream_id", f"{field_path}.stream_id", conn_id=connection_id)
            else:
                event["stream_id"] = stream_id
            sent = integer_value(raw_event.get("sent_bytes"), 0) or 0
            acked = integer_value(raw_event.get("acked_bytes", raw_event.get("confirmed_bytes")), 0) or 0
            if sent < 0 or acked < 0:
                issue(issues, "invalid_byte_count", "进度字节数不能为负", f"{field_path}.sent_bytes/acked_bytes", conn_id=connection_id, stream_id=stream_id)
            event["sent_bytes"] = sent
            event["acked_bytes"] = acked
        events.append(event)
        events_by_connection.setdefault(connection_id, []).append(event)
    events.sort(key=event_sort_key)
    return events, {cid: sorted(rows, key=event_sort_key) for cid, rows in events_by_connection.items()}


def _parse_streams(
    issues: list[LoadIssue],
    streams_raw: list[Any],
    streams_path: Path | None,
    connection_by_id: dict[str, dict[str, Any]],
    artifact_by_id: dict[str, dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    display = streams_path.name if streams_path else "streams"
    streams: list[dict[str, Any]] = []
    streams_by_connection: dict[str, list[dict[str, Any]]] = {}
    seen_stream_ids: set[str] = set()
    for index, raw_stream in enumerate(streams_raw):
        field_path = f"{display}[{index}]"
        if not isinstance(raw_stream, dict):
            issue(issues, "invalid_record", "流登记必须是对象", field_path)
            continue
        stream_id = coerce_id(raw_stream.get("stream_id") or raw_stream.get("id"))
        if stream_id is None or not valid_id(stream_id):
            issue(issues, "invalid_stream_id", "流 ID 非法或为空", f"{field_path}.stream_id")
            continue
        connection_id = coerce_id(raw_stream.get("connection_id"))
        if connection_id is None or not valid_id(connection_id):
            issue(issues, "invalid_connection_id", "流登记缺少合法 connection_id", f"{field_path}.connection_id", stream_id=stream_id)
            connection_id = None
        elif connection_id not in connection_by_id:
            issue(issues, "stream_connection_not_declared", f"流指向未声明连接: {connection_id}", f"{field_path}.connection_id", conn_id=connection_id, stream_id=stream_id)
        if stream_id in seen_stream_ids:
            issue(issues, "duplicate_stream_id", f"重复流 ID: {stream_id}", f"{field_path}.stream_id", conn_id=connection_id, stream_id=stream_id)
        seen_stream_ids.add(stream_id)
        artifact_id = coerce_id(raw_stream.get("artifact_id"))
        if artifact_id is None or not valid_id(artifact_id) or artifact_id not in artifact_by_id:
            issue(issues, "unknown_artifact", f"流引用了未声明产物: {artifact_id!r}", f"{field_path}.artifact_id", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
            artifact_id = artifact_id or ""
        artifact = artifact_by_id.get(artifact_id)
        shard = _resolve_shard_reference(issues, raw_stream, field_path, artifact, connection_id, stream_id, artifact_id)
        sent_bytes = integer_value(raw_stream.get("sent_bytes", raw_stream.get("sent")), 0)
        acked_bytes = integer_value(raw_stream.get("acked_bytes", raw_stream.get("acknowledged_bytes", raw_stream.get("confirmed_bytes"))), 0)
        if sent_bytes is None or sent_bytes < 0:
            issue(issues, "invalid_byte_count", "sent_bytes 必须是非负整数", f"{field_path}.sent_bytes", conn_id=connection_id, stream_id=stream_id)
            sent_bytes = 0
        if acked_bytes is None or acked_bytes < 0:
            issue(issues, "invalid_byte_count", "acked_bytes 必须是非负整数", f"{field_path}.acked_bytes", conn_id=connection_id, stream_id=stream_id)
            acked_bytes = 0
        if shard is not None:
            if sent_bytes > shard["length"]:
                issue(issues, "shard_byte_out_of_bounds", f"sent_bytes={sent_bytes} 超过分片长度 {shard['length']}", f"{field_path}.sent_bytes", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
            if acked_bytes > shard["length"]:
                issue(issues, "shard_byte_out_of_bounds", f"acked_bytes={acked_bytes} 超过分片长度 {shard['length']}", f"{field_path}.acked_bytes", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
        if acked_bytes > sent_bytes:
            issue(issues, "ack_exceeds_sent", f"acked_bytes={acked_bytes} 大于 sent_bytes={sent_bytes}", f"{field_path}.acked_bytes", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
        opened_at = integer_value(raw_stream.get("opened_at_ms", raw_stream.get("opened_at")), 0)
        if opened_at is None or opened_at < 0:
            issue(issues, "invalid_logical_time", "opened_at 必须是非负整数", f"{field_path}.opened_at", conn_id=connection_id, stream_id=stream_id)
            opened_at = 0
        state = raw_stream.get("state", "active")
        if not isinstance(state, str) or not state.strip():
            issue(issues, "invalid_stream_state", "state 必须是非空字符串", f"{field_path}.state", conn_id=connection_id, stream_id=stream_id)
            state = "active"
        stream = dict(raw_stream)
        stream.update({"stream_id": stream_id, "connection_id": connection_id, "artifact_id": artifact_id, "sent_bytes": sent_bytes, "acked_bytes": acked_bytes, "opened_at": opened_at, "state": state.strip().lower(), "shard": shard})
        streams.append(stream)
        if connection_id is not None:
            streams_by_connection.setdefault(connection_id, []).append(stream)
    return streams, streams_by_connection


def _resolve_shard_reference(
    issues: list[LoadIssue],
    raw_stream: dict[str, Any],
    field_path: str,
    artifact: dict[str, Any] | None,
    connection_id: str | None,
    stream_id: str,
    artifact_id: str,
) -> dict[str, Any] | None:
    shard_id = coerce_id(raw_stream.get("shard_id"))
    shard_index = integer_value(raw_stream.get("shard_index"))
    if artifact is None:
        return None
    shard = artifact["shard_by_id"].get(shard_id) if shard_id is not None else None
    if shard_id is not None and shard is None:
        issue(issues, "shard_reference_not_found", f"产物 {artifact_id} 中不存在分片 {shard_id}", f"{field_path}.shard_id", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
    indexed = artifact["shard_by_index"].get(shard_index) if shard_index is not None else None
    if shard_index is not None and indexed is None:
        valid_indexes = sorted(artifact["shard_by_index"])
        issue(issues, "shard_out_of_bounds", f"分片 index {shard_index} 越界，合法 index: {valid_indexes}", f"{field_path}.shard_index", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
    if shard is None:
        shard = indexed
    elif indexed is not None and shard["shard_id"] != indexed["shard_id"]:
        issue(issues, "shard_reference_mismatch", "shard_id 与 shard_index 指向不同分片", f"{field_path}.shard_id/shard_index", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
    if shard is None and shard_id is None and shard_index is None:
        issue(issues, "missing_shard_reference", "流必须引用 shard_id 或 shard_index", f"{field_path}.shard_id/shard_index", conn_id=connection_id, stream_id=stream_id, artifact_id=artifact_id)
    return shard


def _parse_validations(
    issues: list[LoadIssue],
    validations_raw: list[Any],
    validations_path: Path | None,
    connection_by_id: dict[str, dict[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[list[dict[str, Any]], dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    display = validations_path.name if validations_path else "validations"
    validations: list[dict[str, Any]] = []
    validation_by_id: dict[str, dict[str, Any]] = {}
    validation_by_change: dict[str, dict[str, Any]] = {}
    change_events = {event.get("change_id"): event for event in events if event["type"] == "address_change"}
    for index, raw_validation in enumerate(validations_raw):
        field_path = f"{display}[{index}]"
        if not isinstance(raw_validation, dict):
            issue(issues, "invalid_record", "验证样本必须是对象", field_path)
            continue
        validation_id = coerce_id(raw_validation.get("validation_id") or raw_validation.get("id"))
        if validation_id is None or not valid_id(validation_id):
            issue(issues, "invalid_validation_id", "验证样本 ID 非法或为空", f"{field_path}.validation_id")
            continue
        if validation_id in validation_by_id:
            issue(issues, "duplicate_validation_id", f"重复验证样本 ID: {validation_id}", f"{field_path}.validation_id")
        connection_id = coerce_id(raw_validation.get("connection_id"))
        if connection_id is None or not valid_id(connection_id) or connection_id not in connection_by_id:
            issue(issues, "validation_connection_not_declared", f"验证样本指向未声明连接: {connection_id!r}", f"{field_path}.connection_id", conn_id=connection_id)
        change_id = coerce_id(raw_validation.get("change_id", raw_validation.get("migration_id")))
        change_event = change_events.get(change_id) if change_id is not None else None
        if change_id is None or change_event is None:
            issue(issues, "validation_change_not_found", f"验证样本引用的地址变更不存在: {change_id!r}", f"{field_path}.change_id", conn_id=connection_id)
        elif change_id in validation_by_change:
            issue(issues, "duplicate_validation_for_change", f"地址变更 {change_id} 对应多个验证样本", f"{field_path}.change_id", conn_id=connection_id)
        challenge_time = integer_value(raw_validation.get("challenge_time_ms", raw_validation.get("challenge_time")), change_event["logical_time"] if change_event else 0)
        response_time = integer_value(raw_validation.get("response_time_ms", raw_validation.get("response_time")))
        raw_timeout_ms = raw_validation.get("timeout_ms")
        timeout_ms = integer_value(raw_timeout_ms)
        if challenge_time is None or challenge_time < 0:
            issue(issues, "invalid_logical_time", "challenge_time 必须是非负整数", f"{field_path}.challenge_time", conn_id=connection_id)
            challenge_time = 0
        if response_time is not None and response_time < challenge_time:
            issue(issues, "response_before_challenge", "response_time 早于 challenge_time", f"{field_path}.response_time", conn_id=connection_id)
        if raw_timeout_ms is not None and (timeout_ms is None or timeout_ms <= 0):
            issue(issues, "invalid_timeout", "timeout_ms 必须是正整数", f"{field_path}.timeout_ms", conn_id=connection_id)
            timeout_ms = config["validation_timeout_ms"]
        elif timeout_ms is None:
            timeout_ms = config["validation_timeout_ms"]
        reported_verdict = str(raw_validation.get("reported_verdict", raw_validation.get("verdict", raw_validation.get("result", "pending")))).strip().lower()
        validation = dict(raw_validation)
        validation.update({
            "validation_id": validation_id,
            "connection_id": connection_id,
            "change_id": change_id,
            "challenge_time": challenge_time,
            "response_time": response_time,
            "timeout_ms": timeout_ms,
            "reported_verdict": reported_verdict,
        })
        validations.append(validation)
        validation_by_id[validation_id] = validation
        if change_id is not None:
            validation_by_change[change_id] = validation
    return validations, validation_by_id, validation_by_change


def _cross_validate_events(issues: list[LoadIssue], events: list[dict[str, Any]], validation_by_id: dict[str, dict[str, Any]]) -> None:
    for event in events:
        if event["type"] != "address_change":
            continue
        validation_id = coerce_id(event.get("validation_id"))
        if validation_id is not None and validation_id not in validation_by_id:
            issue(issues, "event_validation_not_found", f"事件引用的验证样本不存在: {validation_id}", "events[*].validation_id", conn_id=event["connection_id"])
