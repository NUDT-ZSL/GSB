"""Canonical event encoding and chain-hash calculation."""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Mapping

from .errors import AuditError

ALGORITHM = "sha256-canonical-json-v1"
GENESIS_HASH = "0" * 64

EVENT_FIELDS = (
    "document_id",
    "event_id",
    "event_type",
    "logical_time",
    "operator_id",
    "payload_digest",
)

RECORD_FIELDS = ("record_seq",) + EVENT_FIELDS + ("chain_hash",)

EVENT_ALIASES = {
    "event_id": ("event_id", "事件标识", "事件ID"),
    "document_id": ("document_id", "单证编号"),
    "event_type": ("event_type", "事件类型"),
    "operator_id": ("operator_id", "操作员工号", "操作员编号"),
    "logical_time": ("logical_time", "逻辑时刻", "逻辑时间"),
    "payload_digest": ("payload_digest", "负载摘要"),
}


def canonical_json(value: Any) -> str:
    """Return the one canonical JSON representation used by all hashes."""

    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        )
    except (TypeError, ValueError) as exc:
        raise AuditError("E_AUDIT_ENCODING", f"cannot canonically encode value: {exc}") from exc


def parse_logical_time(value: Any) -> datetime:
    """Parse an ISO-8601 logical time and require an explicit timezone."""

    if not isinstance(value, str) or not value.strip():
        raise AuditError("E_AUDIT_TIME_FORMAT", "logical_time must be a non-empty ISO-8601 string")
    text = value.strip()
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise AuditError("E_AUDIT_TIME_FORMAT", f"invalid logical_time {value!r}: {exc}") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AuditError(
            "E_AUDIT_TIME_FORMAT",
            f"logical_time {value!r} must include an explicit UTC offset",
        )
    return parsed


def _read_event_field(event: Mapping[str, Any], field: str) -> str:
    present = [name for name in EVENT_ALIASES[field] if name in event]
    if not present:
        raise AuditError("E_AUDIT_EVENT_FIELD", f"missing event field: {field}")
    if len(set(present)) > 1:
        values = {str(event[name]) for name in present}
        if len(values) > 1:
            raise AuditError(
                "E_AUDIT_EVENT_FIELD",
                f"conflicting aliases for event field {field}: {', '.join(present)}",
            )
    raw = event[present[0]]
    if raw is None or isinstance(raw, (dict, list, bool)):
        raise AuditError(
            "E_AUDIT_EVENT_FIELD",
            f"event field {field} must be a string or scalar, got {type(raw).__name__}",
        )
    value = str(raw)
    if not value.strip():
        raise AuditError("E_AUDIT_EVENT_FIELD", f"event field {field} must not be empty")
    return value


def normalize_event(event: Any, index: int) -> dict[str, str]:
    """Validate one input event and return its canonical field set."""

    if not isinstance(event, Mapping):
        raise AuditError("E_AUDIT_INPUT_SHAPE", f"event at index {index} must be an object")
    normalized = {field: _read_event_field(event, field) for field in EVENT_FIELDS}
    parse_logical_time(normalized["logical_time"])
    return normalized


def event_sort_key(event: Mapping[str, Any]) -> tuple[datetime, bytes]:
    """Chronological logical-time order, then event-id UTF-8 byte order."""

    return parse_logical_time(event["logical_time"]), str(event["event_id"]).encode("utf-8")


def hash_material(previous_hash: str, record: Mapping[str, Any]) -> dict[str, Any]:
    """Build the exact object hashed for one audit record."""

    record_without_hash = {
        "record_seq": record["record_seq"],
        **{field: record[field] for field in EVENT_FIELDS},
    }
    return {"previous_hash": previous_hash, "record": record_without_hash}


def compute_chain_hash(previous_hash: str, record: Mapping[str, Any]) -> str:
    """Compute SHA-256 over canonical {previous_hash, record} JSON."""

    material = canonical_json(hash_material(previous_hash, record))
    return hashlib.sha256(material.encode("utf-8")).hexdigest()


def make_record(record_seq: int, event: Mapping[str, str], previous_hash: str) -> dict[str, Any]:
    """Create one complete audit record, including its chain hash."""

    record: dict[str, Any] = {"record_seq": record_seq}
    record.update({field: event[field] for field in EVENT_FIELDS})
    record["chain_hash"] = compute_chain_hash(previous_hash, record)
    return record


def validate_record(record: Any, line_number: int) -> dict[str, Any]:
    """Validate a persisted JSONL record and return it unchanged."""

    if not isinstance(record, dict):
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"log line {line_number} must contain one JSON object",
        )
    missing = [field for field in RECORD_FIELDS if field not in record]
    extra = sorted(set(record) - set(RECORD_FIELDS))
    if missing:
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"log line {line_number} is missing fields: {', '.join(missing)}",
        )
    if extra:
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"log line {line_number} has unknown fields: {', '.join(extra)}",
        )
    seq = record["record_seq"]
    if isinstance(seq, bool) or not isinstance(seq, int) or seq < 1:
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"log line {line_number} has invalid record_seq: {seq!r}",
        )
    for field in EVENT_FIELDS:
        if not isinstance(record[field], str) or not record[field]:
            raise AuditError(
                "E_AUDIT_LOG_FORMAT",
                f"log line {line_number} has invalid field {field}",
            )
    parse_logical_time(record["logical_time"])
    chain_hash = record["chain_hash"]
    if not isinstance(chain_hash, str) or len(chain_hash) != 64:
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"log line {line_number} has invalid chain_hash",
        )
    try:
        int(chain_hash, 16)
    except ValueError as exc:
        raise AuditError(
            "E_AUDIT_LOG_FORMAT",
            f"log line {line_number} has non-hex chain_hash",
        ) from exc
    return record
