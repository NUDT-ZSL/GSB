"""Core data models shared by the generator, loader and simulator."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

SCHEMA_VERSION = "railcodec-v1"


@dataclass(frozen=True)
class StaticEntry:
    index: int
    name: str
    value: str

    def as_dict(self) -> dict[str, Any]:
        return {"index": self.index, "name": self.name, "value": self.value}


# A small domain static table.  Indexes are stable because generated scenarios
# and persisted reports refer to them directly.
STATIC_TABLE: tuple[StaticEntry, ...] = (
    StaticEntry(0, ":method", "POST"),
    StaticEntry(1, ":method", "GET"),
    StaticEntry(2, ":path", "/rail/switchyard/events"),
    StaticEntry(3, ":path", "/rail/switchyard/load-list"),
    StaticEntry(4, ":scheme", "http"),
    StaticEntry(5, "content-type", "application/json"),
    StaticEntry(6, "x-yard-protocol", "rail-event-v1"),
    StaticEntry(7, "x-priority", "normal"),
    StaticEntry(8, "x-priority", "high"),
    StaticEntry(9, "cache-control", "no-store"),
)

STATIC_EXACT_LOOKUP: dict[tuple[str, str], StaticEntry] = {
    (entry.name, entry.value): entry for entry in STATIC_TABLE
}

INSERTION_POLICIES = (
    "insert_absent",
    "always_insert",
    "protect_hot",
    "literal_only",
)

EVICTION_POLICIES = ("fifo",)


@dataclass(frozen=True)
class TableConfig:
    encoder_capacity: int
    decoder_capacity: int
    max_capacity: int
    insertion_policy: str
    eviction_policy: str = "fifo"
    hot_field_names: tuple[str, ...] = ()
    entry_overhead_bytes: int = 0
    late_threshold_seconds: int = 90

    def as_dict(self) -> dict[str, Any]:
        return {
            "encoder_dynamic_table_capacity": self.encoder_capacity,
            "decoder_dynamic_table_capacity": self.decoder_capacity,
            "max_table_capacity": self.max_capacity,
            "insertion_policy": self.insertion_policy,
            "eviction_policy": self.eviction_policy,
            "hot_field_names": list(self.hot_field_names),
            "entry_overhead_bytes": self.entry_overhead_bytes,
            "late_threshold_seconds": self.late_threshold_seconds,
        }


@dataclass(frozen=True)
class HeaderField:
    name: str
    value: str
    path: str
    raw_index: int
    representation: str | None = None
    static_index: int | None = None
    relative_index: int | None = None


@dataclass(frozen=True)
class Message:
    message_id: str
    station_code: str
    train_id: str
    job_type: str
    payload_kind: str
    event_time: str | None
    received_at: str | None
    header_fields: tuple[HeaderField, ...]
    capacity: TableConfig
    raw_index: int
    generator_tags: tuple[str, ...] = ()
    payload: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class Finding:
    code: str
    path: str
    message: str
    severity: str = "error"
    actual: Any = None
    limit: Any = None

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "path": self.path,
            "message": self.message,
            "severity": self.severity,
        }
        if self.actual is not None:
            result["actual"] = self.actual
        if self.limit is not None:
            result["limit"] = self.limit
        return result


@dataclass(frozen=True)
class Scenario:
    seed: int
    raw: dict[str, Any]
    messages: tuple[Message, ...]
    findings: tuple[Finding, ...]
    defaults: TableConfig
    station_configs: dict[str, TableConfig]
    fingerprint: str

    @property
    def errors(self) -> tuple[Finding, ...]:
        return tuple(item for item in self.findings if item.severity == "error")

    @property
    def warnings(self) -> tuple[Finding, ...]:
        return tuple(item for item in self.findings if item.severity != "error")

    @property
    def station_codes(self) -> tuple[str, ...]:
        seen: list[str] = []
        for message in self.messages:
            if message.station_code not in seen:
                seen.append(message.station_code)
        return tuple(seen)

    def config_for_station(self, station_code: str) -> TableConfig:
        return self.station_configs.get(station_code, self.defaults)
