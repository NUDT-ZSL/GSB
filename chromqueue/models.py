from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Mapping


def canonical_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_hex(value: bytes | str) -> str:
    if isinstance(value, str):
        value = value.encode("utf-8")
    return hashlib.sha256(value).hexdigest()


@dataclass(frozen=True, slots=True)
class ChromatogramBatch:
    instrument_id: str
    batch_id: str
    start_time: str
    end_time: str
    data_bytes: int
    digest: str

    @classmethod
    def from_mapping(cls, value: Mapping[str, Any]) -> "ChromatogramBatch":
        try:
            instrument_id = str(value["instrument_id"]).strip()
            batch_id = str(value["batch_id"]).strip()
            start_time = str(value["start_time"]).strip()
            end_time = str(value["end_time"]).strip()
            data_bytes = int(value["data_bytes"])
            digest = str(value["digest"]).strip().lower()
        except (KeyError, TypeError, ValueError) as exc:
            raise ValueError(f"invalid chromatogram batch: {exc}") from exc

        if not instrument_id:
            raise ValueError("instrument_id must not be empty")
        if not batch_id:
            raise ValueError("batch_id must not be empty")
        if not 0 <= data_bytes:
            raise ValueError("data_bytes must be a non-negative integer")
        if len(digest) != 64 or any(ch not in "0123456789abcdef" for ch in digest):
            raise ValueError("digest must be a 64-character SHA-256 hex string")

        try:
            start = datetime.fromisoformat(start_time)
            end = datetime.fromisoformat(end_time)
        except ValueError as exc:
            raise ValueError(f"invalid ISO-8601 timestamp: {exc}") from exc
        if start.tzinfo is None or end.tzinfo is None:
            raise ValueError("start_time and end_time must include a timezone")
        if start > end:
            raise ValueError("start_time must not be later than end_time")

        return cls(
            instrument_id=instrument_id,
            batch_id=batch_id,
            start_time=start_time,
            end_time=end_time,
            data_bytes=data_bytes,
            digest=digest,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "instrument_id": self.instrument_id,
            "batch_id": self.batch_id,
            "start_time": self.start_time,
            "end_time": self.end_time,
            "data_bytes": self.data_bytes,
            "digest": self.digest,
        }


@dataclass(frozen=True, slots=True)
class PersistedBatch:
    sequence: int
    segment_id: int
    offset: int
    record_bytes: int
    batch: ChromatogramBatch

    def location_dict(self) -> dict[str, Any]:
        return {
            "sequence": self.sequence,
            "batch_id": self.batch.batch_id,
            "digest": self.batch.digest,
            "segment_id": self.segment_id,
            "offset": self.offset,
            "record_bytes": self.record_bytes,
            "data_bytes": self.batch.data_bytes,
        }


@dataclass(frozen=True, slots=True)
class FlushProgress:
    current_segment_id: int | None
    persisted_segments: int
    persisted_batches: int
    persisted_bytes: int
    buffered_batches: int
    buffered_bytes: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "current_segment_id": self.current_segment_id,
            "persisted_segments": self.persisted_segments,
            "persisted_batches": self.persisted_batches,
            "persisted_bytes": self.persisted_bytes,
            "buffered_batches": self.buffered_batches,
            "buffered_bytes": self.buffered_bytes,
        }


@dataclass(frozen=True, slots=True)
class FlushReport:
    trigger: str
    segment_id: int
    records_flushed: int
    positions: list[dict[str, Any]]
    before: FlushProgress
    after: FlushProgress
    segment_size: int
    segment_digest: str
    new_segment_id: int | None

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": "flush",
            "trigger": self.trigger,
            "segment_id": self.segment_id,
            "records_flushed": self.records_flushed,
            "positions": self.positions,
            "before": self.before.to_dict(),
            "after": self.after.to_dict(),
            "segment_size": self.segment_size,
            "segment_digest": self.segment_digest,
            "new_segment_id": self.new_segment_id,
        }


@dataclass(frozen=True, slots=True)
class RotationReport:
    old_segment_id: int
    new_segment_id: int
    reason: str
    old_segment_digest: str
    old_segment_size: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "event": "rotate",
            "old_segment_id": self.old_segment_id,
            "new_segment_id": self.new_segment_id,
            "reason": self.reason,
            "old_segment_digest": self.old_segment_digest,
            "old_segment_size": self.old_segment_size,
        }


@dataclass(frozen=True, slots=True)
class EnqueueResult:
    status: str
    batch_id: str
    sequence: int | None
    segment_id: int | None
    offset: int | None
    record_bytes: int | None
    data_bytes: int
    digest: str
    existing_digest: str | None = None
    incoming_digest: str | None = None
    flush_report: FlushReport | None = None
    rotation_report: RotationReport | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "event": "enqueue",
            "status": self.status,
            "batch_id": self.batch_id,
            "sequence": self.sequence,
            "segment_id": self.segment_id,
            "offset": self.offset,
            "record_bytes": self.record_bytes,
            "data_bytes": self.data_bytes,
            "digest": self.digest,
        }
        if self.existing_digest is not None:
            result["existing_digest"] = self.existing_digest
        if self.incoming_digest is not None:
            result["incoming_digest"] = self.incoming_digest
        if self.flush_report is not None:
            result["flush"] = self.flush_report.to_dict()
        if self.rotation_report is not None:
            result["rotation"] = self.rotation_report.to_dict()
        return result


@dataclass(frozen=True, slots=True)
class CompletionResult:
    status: str
    batch_id: str
    sequence: int | None
    digest: str
    existing_digest: str | None = None
    incoming_digest: str | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "event": "completion",
            "status": self.status,
            "batch_id": self.batch_id,
            "sequence": self.sequence,
            "digest": self.digest,
        }
        if self.existing_digest is not None:
            result["existing_digest"] = self.existing_digest
        if self.incoming_digest is not None:
            result["incoming_digest"] = self.incoming_digest
        return result


@dataclass(frozen=True, slots=True)
class ConsistencyReport:
    matches: bool
    incremental: dict[str, Any]
    full_replay: dict[str, Any]
    mismatches: list[dict[str, Any]]

    def to_dict(self) -> dict[str, Any]:
        return {
            "matches": self.matches,
            "incremental": self.incremental,
            "full_replay": self.full_replay,
            "mismatches": self.mismatches,
        }
