"""Canonical, lossless record serialization used by both execution paths."""

from __future__ import annotations

import hashlib
import json
from typing import Iterable

from .models import MonitoringRecord


def record_to_json_line(record: MonitoringRecord) -> bytes:
    payload = {
        "ao": record.dissolved_oxygen,
        "arr": record.arrival_order,
        "id": record.record_id,
        "ph": record.ph,
        "pool": record.pool_id,
        "resend": 1 if record.resend else 0,
        "t": record.timestamp,
        "temp": record.temperature,
    }
    return (
        json.dumps(
            payload,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=True,
            separators=(",", ":"),
        ).encode("utf-8")
        + b"\n"
    )


def serialize_records(records: Iterable[MonitoringRecord]) -> bytes:
    return b"".join(record_to_json_line(record) for record in records)


def deserialize_records(data: bytes) -> list[MonitoringRecord]:
    records: list[MonitoringRecord] = []
    for line_number, line in enumerate(data.splitlines(), start=1):
        if not line.strip():
            continue
        try:
            payload = json.loads(line)
            records.append(
                MonitoringRecord(
                    record_id=payload["id"],
                    pool_id=payload["pool"],
                    timestamp=int(payload["t"]),
                    dissolved_oxygen=payload.get("ao"),
                    temperature=payload.get("temp"),
                    ph=payload.get("ph"),
                    resend=bool(payload.get("resend", 0)),
                    arrival_order=int(payload.get("arr", payload.get("arrival_order", 0))),
                )
            )
        except (KeyError, TypeError, ValueError, json.JSONDecodeError) as exc:
            raise ValueError(f"invalid serialized record on line {line_number}") from exc
    return records


def split_ndjson_blocks(data: bytes, block_size: int) -> list[bytes]:
    """Split NDJSON bytes at row boundaries without exceeding block_size when possible."""

    if block_size <= 0:
        raise ValueError("block_size must be positive")
    if not data:
        return []
    blocks: list[bytes] = []
    current: list[bytes] = []
    current_size = 0
    for line in data.splitlines(keepends=True):
        line_size = len(line)
        if current and current_size + line_size > block_size:
            blocks.append(b"".join(current))
            current = []
            current_size = 0
        current.append(line)
        current_size += line_size
        if current_size >= block_size:
            blocks.append(b"".join(current))
            current = []
            current_size = 0
    if current:
        blocks.append(b"".join(current))
    return blocks


def sha256_hex(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def canonical_json(data: object) -> str:
    return json.dumps(
        data,
        ensure_ascii=False,
        allow_nan=False,
        sort_keys=True,
        separators=(",", ":"),
    )
