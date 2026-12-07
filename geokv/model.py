"""Validation and canonical document representation.

The content digest intentionally excludes write sequence numbers and physical
locations.  Two network-level duplicate reports therefore have the same digest,
while a same-version report with changed readings has a different digest.
"""

from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

DIGEST_PREFIX = "sha256:"
REQUIRED_FIELDS = (
    "write_seq",
    "station_id",
    "measurement_key",
    "collected_at",
    "temperature",
    "flow",
    "alarm_level",
    "document_version",
)


def canonical_json_bytes(value: Any) -> bytes:
    """Return a stable UTF-8 JSON encoding, preserving Chinese key names."""

    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    ).encode("utf-8")


def sha256_digest(value: Any) -> str:
    if isinstance(value, bytes):
        payload = value
    else:
        payload = canonical_json_bytes(value)
    return DIGEST_PREFIX + hashlib.sha256(payload).hexdigest()


def make_document_key(station_id: str, measurement_key: str) -> str:
    return f"{station_id}/{measurement_key}"


def compute_content_digest(
    doc_key: str, document_version: int, content: dict[str, Any]
) -> str:
    return sha256_digest(
        {
            "doc_key": doc_key,
            "document_version": document_version,
            "content": content,
        }
    )


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(float(value))
    )


def normalize_timestamp(value: Any) -> str:
    """Validate an ISO-8601 timestamp and normalize it to UTC.

    A timestamp without an offset is treated as UTC.  Date-only strings are
    rejected because an acquisition instant must contain a time component.
    """

    if not isinstance(value, str) or not value.strip():
        raise ValueError("timestamp must be a non-empty ISO-8601 string")
    source = value.strip()
    if "T" not in source and "t" not in source:
        raise ValueError("timestamp must include a time component")
    parsed = datetime.fromisoformat(source.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    timespec = "microseconds" if parsed.microsecond else "seconds"
    return parsed.isoformat(timespec=timespec).replace("+00:00", "Z")


def _error(code: str, field_name: str, message: str, **extra: Any) -> dict[str, Any]:
    result: dict[str, Any] = {
        "code": code,
        "field": field_name,
        "message": message,
    }
    result.update(extra)
    return result


@dataclass
class WriteRecord:
    """A validated write before or after physical persistence."""

    write_seq: int
    doc_key: str
    document_version: int
    content: dict[str, Any]
    content_digest: str
    source_index: int = -1
    origin: str = "write"
    segment_id: int | None = None
    offset: int | None = None
    byte_length: int | None = None
    segment_filename: str | None = None
    visible: bool = False
    visibility_reason: str = ""

    def physical_dict(self) -> dict[str, Any]:
        return {
            "segment_id": self.segment_id,
            "offset": self.offset,
            "byte_length": self.byte_length,
            "segment_filename": self.segment_filename,
        }

    def clone(self) -> "WriteRecord":
        return WriteRecord(
            write_seq=self.write_seq,
            doc_key=self.doc_key,
            document_version=self.document_version,
            content=json.loads(json.dumps(self.content, ensure_ascii=False)),
            content_digest=self.content_digest,
            source_index=self.source_index,
            origin=self.origin,
            segment_id=self.segment_id,
            offset=self.offset,
            byte_length=self.byte_length,
            segment_filename=self.segment_filename,
            visible=self.visible,
            visibility_reason=self.visibility_reason,
        )

    def normalized_document(self) -> dict[str, Any]:
        return {
            "doc_key": self.doc_key,
            "station_id": self.content["station_id"],
            "measurement_key": self.content["measurement_key"],
            "collected_at": self.content["collected_at"],
            "temperature": self.content["temperature"],
            "flow": self.content["flow"],
            "alarm_level": self.content["alarm_level"],
            "document_version": self.document_version,
            "write_seq": self.write_seq,
            "content_digest": self.content_digest,
        }

    def visible_dict(self, origin: str | None = None) -> dict[str, Any]:
        result = self.normalized_document()
        result.update(self.physical_dict())
        result["origin"] = origin or self.origin
        return result

    def reference_dict(self) -> dict[str, Any]:
        return {
            "doc_key": self.doc_key,
            "document_version": self.document_version,
            "write_seq": self.write_seq,
            "temperature": self.content["temperature"],
            "flow": self.content["flow"],
            "alarm_level": self.content["alarm_level"],
            "collected_at": self.content["collected_at"],
            "content_digest": self.content_digest,
        }


def _extract_required(
    raw: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    errors: list[dict[str, Any]] = []
    missing = [name for name in REQUIRED_FIELDS if name not in raw or raw[name] is None]
    for name in missing:
        errors.append(
            _error("missing_field", name, f"required field '{name}' is missing")
        )
    if missing:
        return {}, errors

    seq = raw["write_seq"]
    if not _is_int(seq) or seq < 0:
        errors.append(
            _error(
                "invalid_write_sequence",
                "write_seq",
                "write_seq must be a non-negative integer",
                actual=seq,
            )
        )

    station_id = raw["station_id"]
    if not isinstance(station_id, str) or not station_id.strip():
        errors.append(
            _error(
                "invalid_station_id",
                "station_id",
                "station_id must be a non-empty string",
            )
        )

    measurement_key = raw["measurement_key"]
    if not isinstance(measurement_key, str) or not measurement_key.strip():
        errors.append(
            _error(
                "invalid_measurement_key",
                "measurement_key",
                "measurement_key must be a non-empty string",
            )
        )

    try:
        collected_at = normalize_timestamp(raw["collected_at"])
    except (TypeError, ValueError, OverflowError) as exc:
        collected_at = None
        errors.append(
            _error(
                "invalid_timestamp",
                "collected_at",
                f"invalid ISO-8601 acquisition time: {exc}",
                actual=raw["collected_at"],
            )
        )

    temperature = raw["temperature"]
    if not _is_number(temperature):
        errors.append(
            _error(
                "invalid_temperature",
                "temperature",
                "temperature must be a finite number",
                actual=temperature,
            )
        )

    flow = raw["flow"]
    if not _is_number(flow):
        errors.append(
            _error(
                "invalid_flow",
                "flow",
                "flow must be a finite number",
                actual=flow,
            )
        )

    alarm_level = raw["alarm_level"]
    if not (
        (_is_int(alarm_level) and alarm_level >= 0)
        or (isinstance(alarm_level, str) and alarm_level.strip())
    ):
        errors.append(
            _error(
                "invalid_alarm_level",
                "alarm_level",
                "alarm_level must be a non-negative integer or non-empty string",
                actual=alarm_level,
            )
        )

    version = raw["document_version"]
    if not _is_int(version) or version < 0:
        errors.append(
            _error(
                "invalid_document_version",
                "document_version",
                "document_version must be a non-negative integer",
                actual=version,
            )
        )

    if errors:
        return {}, errors

    return (
        {
            "write_seq": seq,
            "station_id": station_id.strip(),
            "measurement_key": measurement_key.strip(),
            "collected_at": collected_at,
            "temperature": temperature,
            "flow": flow,
            "alarm_level": alarm_level.strip() if isinstance(alarm_level, str) else alarm_level,
            "document_version": version,
        },
        [],
    )


def parse_stream(
    records: list[dict[str, Any]],
) -> dict[str, Any]:
    """Validate a document stream and exclude every invalid record.

    Sequence ordering is checked against the previous record that contains a
    valid integer sequence, even if that record has another structural error.
    Version regression is checked against the latest *accepted* version for the
    same document key, so rejected records never affect the write path.
    """

    valid_writes: list[WriteRecord] = []
    errors: list[dict[str, Any]] = []
    normalized: list[dict[str, Any]] = []
    last_seen_seq: int | None = None
    latest_version_by_key: dict[str, int] = {}

    for index, raw in enumerate(records):
        if not isinstance(raw, dict):
            errors.append(
                {
                    "record_index": index,
                    "stream_position": index + 1,
                    "write_seq": None,
                    "doc_key": None,
                    "error_code": "invalid_record",
                    "errors": [
                        _error(
                            "invalid_record",
                            "$",
                            "each stream record must be a JSON object",
                        )
                    ],
                    "raw_record": raw,
                }
            )
            continue

        extracted, field_errors = _extract_required(raw)
        seq = raw.get("write_seq")
        if _is_int(seq) and seq >= 0:
            if last_seen_seq is not None and seq <= last_seen_seq:
                field_errors.append(
                    _error(
                        "write_sequence_not_strictly_increasing",
                        "write_seq",
                        "write_seq must be strictly greater than the previous valid sequence",
                        previous=last_seen_seq,
                        actual=seq,
                    )
                )
            last_seen_seq = seq

        if not field_errors and extracted:
            doc_key = make_document_key(
                extracted["station_id"], extracted["measurement_key"]
            )
            previous_version = latest_version_by_key.get(doc_key)
            if (
                previous_version is not None
                and extracted["document_version"] < previous_version
            ):
                field_errors.append(
                    _error(
                        "version_regression",
                        "document_version",
                        "document version may not move backwards for an existing key",
                        previous_version=previous_version,
                        actual_version=extracted["document_version"],
                    )
                )

        if field_errors:
            seq_value = raw.get("write_seq")
            station = raw.get("station_id")
            point = raw.get("measurement_key")
            key_value = (
                make_document_key(station, point)
                if isinstance(station, str)
                and isinstance(point, str)
                and station.strip()
                and point.strip()
                else None
            )
            errors.append(
                {
                    "record_index": index,
                    "stream_position": index + 1,
                    "write_seq": seq_value,
                    "doc_key": key_value,
                    "error_code": field_errors[0]["code"],
                    "errors": field_errors,
                    "raw_record": raw,
                }
            )
            continue

        content = {
            "station_id": extracted["station_id"],
            "measurement_key": extracted["measurement_key"],
            "collected_at": extracted["collected_at"],
            "temperature": extracted["temperature"],
            "flow": extracted["flow"],
            "alarm_level": extracted["alarm_level"],
        }
        doc_key = make_document_key(
            extracted["station_id"], extracted["measurement_key"]
        )
        digest = compute_content_digest(
            doc_key, extracted["document_version"], content
        )
        write = WriteRecord(
            write_seq=extracted["write_seq"],
            doc_key=doc_key,
            document_version=extracted["document_version"],
            content=content,
            content_digest=digest,
            source_index=index,
            origin="write",
        )
        latest_version_by_key[doc_key] = extracted["document_version"]
        valid_writes.append(write)
        normalized.append(write.normalized_document())

    return {
        "valid_writes": valid_writes,
        "normalized_documents": normalized,
        "errors": errors,
        "input_count": len(records),
        "valid_count": len(valid_writes),
        "error_count": len(errors),
        "last_seen_write_seq": last_seen_seq,
    }
