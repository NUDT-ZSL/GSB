"""跨模块传递的数据结构。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class Station:
    station_id: str
    name: str
    region: str


@dataclass(frozen=True)
class Replica:
    replica_id: str
    priority: int
    region: str
    initial_status: str = "online"


@dataclass(frozen=True)
class ObservationEvent:
    event_id: str
    station_id: str
    observed_at: str
    value: dict[str, Any]
    source_replica: str | None = None
    operational: bool = True

    @property
    def record_key(self) -> str:
        return make_record_key(self.station_id, self.observed_at)


def make_record_key(station_id: str, observed_at: str) -> str:
    return f"{station_id}@{observed_at}"


@dataclass(frozen=True)
class VersionEntry:
    version_id: str
    station_id: str
    observed_at: str
    writer_replica: str
    seq: int
    parent_version_id: str | None
    parent_vector: dict[str, int]
    vector: dict[str, int]
    value: dict[str, Any]
    source_order: int = 0

    @property
    def record_key(self) -> str:
        return make_record_key(self.station_id, self.observed_at)


@dataclass(frozen=True)
class LogEntry:
    entry_id: str
    replica_id: str
    station_id: str
    observed_at: str
    log_seq: int
    action: str
    version: VersionEntry
    availability: bool = True
    source_order: int = 0

    @property
    def record_key(self) -> str:
        return make_record_key(self.station_id, self.observed_at)


@dataclass(frozen=True)
class RecoveryEvent:
    event_id: str
    station_id: str
    from_time: str
    to_time: str
    recovered_replica: str
    source_order: int = 0


@dataclass
class IngestReport:
    stations_accepted: int = 0
    replicas_accepted: int = 0
    observations_accepted: int = 0
    log_entries_parsed: int = 0
    versions_accepted: int = 0
    log_entries_accepted: int = 0
    rejections: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "stations_accepted": self.stations_accepted,
            "replicas_accepted": self.replicas_accepted,
            "observations_accepted": self.observations_accepted,
            "log_entries_parsed": self.log_entries_parsed,
            "versions_accepted": self.versions_accepted,
            "log_entries_accepted": self.log_entries_accepted,
            "rejections": self.rejections,
        }
