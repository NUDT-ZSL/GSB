"""Input contracts, tolerant field mapping, time normalization and record readers."""

from __future__ import annotations

import csv
import gzip
import json
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator


SESSION_FIELDS: dict[str, tuple[str, ...]] = {
    "session_id": (
        "session_id", "session_no", "session_code", "id", "session",
        "upload_session_id", "会话id", "会话编号", "会话标识", "会话",
    ),
    "object_key": (
        "object_key", "target_object_key", "target_key", "object_name",
        "object", "key", "archive_key", "目标对象键", "对象键", "目标键",
    ),
    "terminal_id": (
        "terminal_id", "terminal_no", "client_id", "device_id", "terminal",
        "upload_terminal", "source_terminal", "终端标识", "发起终端", "终端编号", "终端",
    ),
    "created_at": (
        "created_at", "create_time", "created_time", "creation_time",
        "opened_at", "opened_time", "start_time", "session_created_at",
        "creation_logical_time", "创建逻辑时刻", "创建时刻", "开立时刻", "创建时间",
    ),
    "declared_count": (
        "declared_shard_count", "declared_part_count", "shard_count",
        "expected_shard_count", "expected_part_count", "part_count",
        "number_of_shards", "number_of_parts", "chunk_count",
        "声明分片数", "声明的分片数", "分片数", "预期分片数",
    ),
    "declared_bytes": (
        "declared_bytes", "declared_target_bytes", "declared_total_bytes", "target_bytes",
        "target_total_bytes", "expected_bytes", "expected_total_bytes",
        "total_target_bytes", "object_bytes", "目标总字节数",
        "声明目标字节数", "声明总字节数", "目标字节数", "总字节数",
    ),
    "shard_start": (
        "shard_start", "first_shard_number", "first_part_number",
        "shard_numbering", "part_numbering", "分片起始号", "分片编号方式",
    ),
}

EVENT_FIELDS: dict[str, tuple[str, ...]] = {
    "event_id": (
        "event_id", "write_event_id", "shard_event_id", "event_no", "id",
        "分片事件id", "事件id", "写入事件id",
    ),
    "session_id": SESSION_FIELDS["session_id"],
    "shard_no": (
        "shard_no", "shard_index", "shard_number", "shard_id", "part_number",
        "part_index", "part_no", "chunk_index", "chunk_no", "sequence_number",
        "分片号", "分片序号", "分片编号", "片号",
    ),
    "size_bytes": (
        "size_bytes", "byte_size", "bytes", "size", "length", "content_length",
        "payload_bytes", "byte_count", "字节数", "分片字节数", "大小",
    ),
    "arrival_time": (
        "arrived_at", "arrival_time", "arrival_at", "received_at", "received_time",
        "event_time", "write_time", "logical_time", "timestamp", "ts", "time",
        "到达时刻", "到达时间", "写入时刻", "逻辑时刻", "时间戳",
    ),
    "sequence": (
        "sequence", "sequence_no", "seq", "event_sequence", "arrival_sequence",
        "order", "order_no", "序号", "顺序号",
    ),
    "content_hash": (
        "content_hash", "content_sha256", "sha256", "checksum", "digest",
        "etag", "content_md5", "hash", "校验摘要", "内容摘要", "内容校验",
    ),
}

REQUEST_FIELDS: dict[str, tuple[str, ...]] = {
    "request_id": (
        "request_id", "request_no", "req_id", "id", "请求id", "请求编号",
    ),
    "session_id": SESSION_FIELDS["session_id"],
    "request_type": (
        "request_type", "type", "kind", "action", "operation", "command",
        "请求类型", "类型", "动作",
    ),
    "request_time": (
        "requested_at", "request_time", "request_at", "submitted_at",
        "event_time", "logical_time", "timestamp", "ts", "time",
        "请求时刻", "请求时间", "到达时刻", "逻辑时刻",
    ),
    "sequence": EVENT_FIELDS["sequence"],
}

EXISTING_FIELDS: dict[str, tuple[str, ...]] = {
    "object_key": SESSION_FIELDS["object_key"],
    "bytes": (
        "bytes", "object_bytes", "size_bytes", "total_bytes", "byte_size",
        "成品字节数", "对象字节数", "字节数",
    ),
    "session_id": SESSION_FIELDS["session_id"],
    "status": ("status", "state", "状态"),
}


def normalize_key(key: Any) -> str:
    text = str(key).strip().lower()
    text = re.sub(r"[\s\-./\\:]+", "_", text)
    return text.strip("_")


def field_value(record: dict[str, Any], aliases: tuple[str, ...] | list[str]) -> Any:
    if not isinstance(record, dict):
        return None
    mapped = {normalize_key(key): value for key, value in record.items()}
    for alias in aliases:
        key = normalize_key(alias)
        value = mapped.get(key)
        if value is not None and value != "":
            return value
    return None


def canonical_fields(record: dict[str, Any], fields: dict[str, tuple[str, ...]]) -> dict[str, Any]:
    return {name: field_value(record, aliases) for name, aliases in fields.items()}


def as_int(value: Any, default: int | None = None) -> int | None:
    if value is None or value == "":
        return default
    if isinstance(value, bool):
        return int(value)
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        return int(value)
    text = str(value).strip().replace(",", "").replace("，", "")
    if not text:
        return default
    try:
        return int(text)
    except ValueError:
        try:
            return int(float(text))
        except ValueError:
            return default


def parse_time_ms(value: Any, unit: str | None = None) -> int | None:
    """Parse a logical timestamp into integer milliseconds.

    Numeric epoch-like values use magnitude heuristics when no unit is given.
    Small synthetic logical clocks are preserved as ticks.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return int(value) * 1000
    if isinstance(value, (int, float)):
        number = float(value)
        if unit == "seconds":
            return int(number * 1000)
        if unit == "milliseconds":
            return int(number)
        if unit in ("ticks", "tick", "logical"):
            return int(number)
        if number >= 100_000_000_000:
            return int(number)
        if number >= 1_000_000_000:
            return int(number * 1000)
        return int(number)

    text = str(value).strip()
    if not text:
        return None
    if re.fullmatch(r"[+-]?\d+(?:\.0+)?", text):
        return parse_time_ms(float(text), unit)

    iso_text = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(iso_text)
        return int(parsed.timestamp() * 1000)
    except ValueError:
        match = re.fullmatch(r"(\d{4})-(\d{2})-(\d{2})", text)
        if match:
            parsed = datetime(int(match[1]), int(match[2]), int(match[3]))
            return int(parsed.timestamp() * 1000)
    return None


@dataclass(frozen=True)
class Clock:
    time_unit: str | None = None
    timeout_ms: int | None = None
    cutoff_ms: int | None = None
    boundary: str = "gte"

    def time(self, value: Any) -> int | None:
        return parse_time_ms(value, self.time_unit)

    def is_expired(self, last_arrival_ms: int | None) -> bool:
        if self.cutoff_ms is None or self.timeout_ms is None or last_arrival_ms is None:
            return False
        age = self.cutoff_ms - last_arrival_ms
        if self.boundary == "gt":
            return age > self.timeout_ms
        return age >= self.timeout_ms


def _open_text(path: Path):
    if str(path).endswith(".gz"):
        return gzip.open(path, "rt", encoding="utf-8-sig", newline="")
    return path.open("r", encoding="utf-8-sig", newline="")


def _unwrap_json(data: Any) -> list[dict[str, Any]]:
    if isinstance(data, list):
        return [item for item in data if isinstance(item, dict)]
    if isinstance(data, dict):
        for key in (
            "sessions", "session_catalog", "session_directory", "session_list",
            "shard_events", "events", "event_stream", "write_events", "records",
            "requests", "request_sequence", "request_list", "existing_objects",
            "objects", "items",
        ):
            value = data.get(key)
            if isinstance(value, list):
                return [item for item in value if isinstance(item, dict)]
        return [data]
    raise ValueError(f"unsupported JSON document: {type(data).__name__}")


def iter_records(path: str | Path) -> Iterator[tuple[int, dict[str, Any]]]:
    """Yield stable ``(record_sequence, record)`` pairs.

    The sequence is the ordinal among successfully parsed records and is used as
    the deterministic tie breaker when a file has no explicit sequence field.
    """
    path = Path(path)
    suffix = path.name.lower()
    sequence = 0

    if suffix.endswith(".jsonl") or suffix.endswith(".ndjson") or suffix.endswith(".jsonl.gz"):
        with _open_text(path) as handle:
            for line_number, line in enumerate(handle, 1):
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                if not isinstance(record, dict):
                    continue
                sequence += 1
                record["_source_line"] = line_number
                yield sequence, record
        return

    if suffix.endswith(".json") or suffix.endswith(".json.gz"):
        with _open_text(path) as handle:
            data = json.load(handle)
        for record in _unwrap_json(data):
            sequence += 1
            record.setdefault("_source_line", sequence)
            yield sequence, record
        return

    if suffix.endswith(".csv") or suffix.endswith(".tsv") or suffix.endswith(".csv.gz"):
        with _open_text(path) as handle:
            first = handle.read(4096)
            handle.seek(0)
            delimiter = "\t" if suffix.endswith(".tsv") or first.count("\t") > first.count(",") else ","
            reader = csv.DictReader(handle, delimiter=delimiter)
            for row_number, record in enumerate(reader, 1):
                clean = {key: value for key, value in record.items() if key is not None}
                if not any(value not in (None, "") for value in clean.values()):
                    continue
                sequence += 1
                clean["_source_line"] = row_number
                yield sequence, clean
        return

    with _open_text(path) as handle:
        text = handle.read()
    stripped = text.lstrip()
    if stripped.startswith(("{", "[")):
        data = json.loads(text)
        for record in _unwrap_json(data):
            sequence += 1
            yield sequence, record
    else:
        reader = csv.DictReader(text.splitlines())
        for row_number, record in enumerate(reader, 1):
            sequence += 1
            record["_source_line"] = row_number
            yield sequence, record


def read_json(path: str | Path) -> Any:
    path = Path(path)
    with _open_text(path) as handle:
        return json.load(handle)
