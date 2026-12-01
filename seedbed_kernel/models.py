"""Data models and input validation for the seedbed kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
import math
from typing import Any, Iterable


def _finite_float(value: Any, field_name: str) -> float | None:
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise ValueError(f"{field_name} must be a number or null")
    try:
        number = float(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{field_name} must be a number or null") from exc
    if not math.isfinite(number):
        raise ValueError(f"{field_name} must be finite")
    return number


def parse_timestamp(value: Any) -> int:
    """Parse epoch seconds or an ISO-8601 timestamp into integer epoch seconds."""

    if isinstance(value, bool):
        raise ValueError("timestamp must not be a boolean")
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            raise ValueError("timestamp must be finite")
        return int(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("timestamp must not be empty")
        try:
            return int(text)
        except ValueError:
            pass
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError as exc:
            raise ValueError(f"invalid timestamp: {value!r}") from exc
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp())
    raise ValueError("timestamp must be epoch seconds or ISO-8601 text")


@dataclass(frozen=True, slots=True)
class MonitoringRecord:
    record_id: str
    pool_id: str
    timestamp: int
    dissolved_oxygen: float | None = None
    temperature: float | None = None
    ph: float | None = None
    resend: bool = False
    arrival_order: int = 0

    def __post_init__(self) -> None:
        if not str(self.record_id):
            raise ValueError("record_id must not be empty")
        if not str(self.pool_id):
            raise ValueError("pool_id must not be empty")
        object.__setattr__(self, "record_id", str(self.record_id))
        object.__setattr__(self, "pool_id", str(self.pool_id))
        object.__setattr__(self, "timestamp", int(self.timestamp))
        object.__setattr__(
            self,
            "dissolved_oxygen",
            _finite_float(self.dissolved_oxygen, "dissolved_oxygen"),
        )
        object.__setattr__(
            self, "temperature", _finite_float(self.temperature, "temperature")
        )
        object.__setattr__(self, "ph", _finite_float(self.ph, "ph"))
        object.__setattr__(self, "resend", bool(self.resend))
        object.__setattr__(self, "arrival_order", int(self.arrival_order))

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "MonitoringRecord":
        record_id = raw.get("record_id", raw.get("id"))
        pool_id = raw.get("pool_id", raw.get("pool"))
        if record_id is None or pool_id is None:
            raise ValueError("record requires record_id and pool_id")
        timestamp = raw.get("timestamp", raw.get("ts"))
        if timestamp is None:
            raise ValueError(f"record {record_id!r} requires timestamp")
        return cls(
            record_id=str(record_id),
            pool_id=str(pool_id),
            timestamp=parse_timestamp(timestamp),
            dissolved_oxygen=_finite_float(
                raw.get("dissolved_oxygen", raw.get("do")), "dissolved_oxygen"
            ),
            temperature=_finite_float(raw.get("temperature"), "temperature"),
            ph=_finite_float(raw.get("ph"), "ph"),
            resend=bool(raw.get("resend", False)),
            arrival_order=int(raw.get("arrival_order", 0)),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "record_id": self.record_id,
            "pool_id": self.pool_id,
            "timestamp": self.timestamp,
            "dissolved_oxygen": self.dissolved_oxygen,
            "temperature": self.temperature,
            "ph": self.ph,
            "resend": self.resend,
            "arrival_order": self.arrival_order,
        }


@dataclass(frozen=True, slots=True)
class QueryRequest:
    query_id: str
    window_seconds: int
    start_ts: int
    end_ts: int
    pool_ids: tuple[str, ...] = ()

    def __post_init__(self) -> None:
        if not str(self.query_id):
            raise ValueError("query_id must not be empty")
        object.__setattr__(self, "query_id", str(self.query_id))
        object.__setattr__(self, "window_seconds", int(self.window_seconds))
        object.__setattr__(self, "start_ts", int(self.start_ts))
        object.__setattr__(self, "end_ts", int(self.end_ts))
        object.__setattr__(
            self, "pool_ids", tuple(sorted({str(item) for item in self.pool_ids}))
        )
        if self.window_seconds <= 0:
            raise ValueError("window_seconds must be positive")
        if self.end_ts <= self.start_ts:
            raise ValueError("end_ts must be greater than start_ts")

    def contains(self, record: MonitoringRecord) -> bool:
        if not (self.start_ts <= record.timestamp < self.end_ts):
            return False
        return not self.pool_ids or record.pool_id in self.pool_ids

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "QueryRequest":
        query_id = raw.get("query_id", raw.get("id", "query-1"))
        window_seconds = raw.get("window_seconds", raw.get("window"))
        start_ts = raw.get("start_ts", raw.get("start"))
        end_ts = raw.get("end_ts", raw.get("end"))
        if window_seconds is None or start_ts is None or end_ts is None:
            raise ValueError("query requires window_seconds, start_ts and end_ts")
        return cls(
            query_id=str(query_id),
            window_seconds=int(window_seconds),
            start_ts=parse_timestamp(start_ts),
            end_ts=parse_timestamp(end_ts),
            pool_ids=tuple(
                str(item) for item in (raw.get("pool_ids", ()) or ())
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "query_id": self.query_id,
            "window_seconds": self.window_seconds,
            "start_ts": self.start_ts,
            "end_ts": self.end_ts,
            "pool_ids": list(self.pool_ids),
        }


@dataclass(frozen=True, slots=True)
class PartitionKey:
    pool_id: str
    window_start: int

    @property
    def partition_id(self) -> str:
        return f"{self.pool_id}@{self.window_start}"


@dataclass(frozen=True, slots=True)
class AppendBatch:
    batch_id: str
    records: tuple[MonitoringRecord, ...]

    def __post_init__(self) -> None:
        if not str(self.batch_id):
            raise ValueError("batch_id must not be empty")
        object.__setattr__(self, "batch_id", str(self.batch_id))
        object.__setattr__(self, "records", tuple(self.records))

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "AppendBatch":
        return cls(
            batch_id=str(raw.get("batch_id", raw.get("id", "append"))),
            records=tuple(
                MonitoringRecord.from_dict(item) for item in raw.get("records", ())
            ),
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "batch_id": self.batch_id,
            "records": [record.to_dict() for record in self.records],
        }


@dataclass(slots=True)
class Dataset:
    records: tuple[MonitoringRecord, ...]
    query: QueryRequest
    seed: int = 0
    scenario: str = "custom"
    append_batches: tuple[AppendBatch, ...] = ()
    profiles: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.records = tuple(self.records)
        self.append_batches = tuple(self.append_batches)
        _validate_unique_record_ids(self.records)
        for batch in self.append_batches:
            _validate_unique_record_ids(batch.records)
        _validate_unique_record_ids(
            self.records
            + tuple(record for batch in self.append_batches for record in batch.records)
        )

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "Dataset":
        if "query" not in raw:
            raise ValueError("dataset requires query")
        return cls(
            records=tuple(
                MonitoringRecord.from_dict(item)
                for item in (raw.get("records", ()) or ())
            ),
            query=QueryRequest.from_dict(raw["query"]),
            seed=int(raw.get("seed", 0)),
            scenario=str(raw.get("scenario", "custom")),
            append_batches=tuple(
                AppendBatch.from_dict(item)
                for item in (raw.get("append_batches", ()) or ())
            ),
            profiles={
                str(key): str(value)
                for key, value in raw.get("profiles", {}).items()
            },
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema_version": 1,
            "seed": self.seed,
            "scenario": self.scenario,
            "profiles": dict(sorted(self.profiles.items())),
            "query": self.query.to_dict(),
            "records": [record.to_dict() for record in self.records],
            "append_batches": [batch.to_dict() for batch in self.append_batches],
        }

    def records_with_batches(self, batch_count: int | None = None) -> tuple[MonitoringRecord, ...]:
        selected = (
            self.append_batches
            if batch_count is None
            else self.append_batches[:batch_count]
        )
        appended = tuple(
            record for batch in selected for record in batch.records
        )
        return self.records + appended


def _validate_unique_record_ids(records: Iterable[MonitoringRecord]) -> None:
    seen: set[str] = set()
    duplicates: set[str] = set()
    for record in records:
        if record.record_id in seen:
            duplicates.add(record.record_id)
        seen.add(record.record_id)
    if duplicates:
        sample = ", ".join(sorted(duplicates)[:5])
        raise ValueError(f"duplicate record_id values: {sample}")


@dataclass(frozen=True, slots=True)
class KernelConfig:
    bandwidth_mbps: float = 20.0
    cpu_budget_ms: float = 5000.0
    min_compression_ratio: float = 1.0
    min_throughput_rps: float = 0.0
    sample_max_rows: int = 512
    block_sizes: tuple[int, ...] = (4096, 8192, 16384, 32768)
    algorithms: tuple[str, ...] = (
        "store",
        "zlib-1",
        "zlib-6",
        "zlib-9",
        "bz2-9",
        "lzma-6",
    )

    def __post_init__(self) -> None:
        object.__setattr__(self, "bandwidth_mbps", float(self.bandwidth_mbps))
        object.__setattr__(self, "cpu_budget_ms", float(self.cpu_budget_ms))
        object.__setattr__(
            self, "min_compression_ratio", float(self.min_compression_ratio)
        )
        object.__setattr__(
            self, "min_throughput_rps", float(self.min_throughput_rps)
        )
        object.__setattr__(self, "sample_max_rows", int(self.sample_max_rows))
        object.__setattr__(
            self, "block_sizes", tuple(sorted({int(value) for value in self.block_sizes}))
        )
        object.__setattr__(
            self, "algorithms", tuple(str(value) for value in self.algorithms)
        )
        if self.bandwidth_mbps <= 0:
            raise ValueError("bandwidth_mbps must be positive")
        if self.cpu_budget_ms < 0:
            raise ValueError("cpu_budget_ms must not be negative")
        if self.min_compression_ratio < 0:
            raise ValueError("min_compression_ratio must not be negative")
        if self.min_throughput_rps < 0:
            raise ValueError("min_throughput_rps must not be negative")
        if self.sample_max_rows <= 0:
            raise ValueError("sample_max_rows must be positive")
        if not self.block_sizes or any(value <= 0 for value in self.block_sizes):
            raise ValueError("block_sizes must contain positive values")
        if not self.algorithms:
            raise ValueError("algorithms must not be empty")

    @property
    def bandwidth_bits_per_second(self) -> float:
        return self.bandwidth_mbps * 1_000_000.0

    def to_dict(self) -> dict[str, Any]:
        return {
            "bandwidth_mbps": self.bandwidth_mbps,
            "cpu_budget_ms": self.cpu_budget_ms,
            "min_compression_ratio": self.min_compression_ratio,
            "min_throughput_rps": self.min_throughput_rps,
            "sample_max_rows": self.sample_max_rows,
            "block_sizes": list(self.block_sizes),
            "algorithms": list(self.algorithms),
        }

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "KernelConfig":
        return cls(
            bandwidth_mbps=float(raw.get("bandwidth_mbps", 20.0)),
            cpu_budget_ms=float(raw.get("cpu_budget_ms", 5000.0)),
            min_compression_ratio=float(raw.get("min_compression_ratio", 1.0)),
            min_throughput_rps=float(raw.get("min_throughput_rps", 0.0)),
            sample_max_rows=int(raw.get("sample_max_rows", 512)),
            block_sizes=tuple(
                int(value)
                for value in raw.get(
                    "block_sizes", (4096, 8192, 16384, 32768)
                )
            ),
            algorithms=tuple(
                str(value)
                for value in raw.get(
                    "algorithms",
                    ("store", "zlib-1", "zlib-6", "zlib-9", "bz2-9", "lzma-6"),
                )
            ),
        )
