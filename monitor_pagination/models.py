"""Typed domain objects shared by storage and pagination code."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True, order=True)
class SortKey:
    sampled_at: str
    version_no: int
    event_id: str

    def as_dict(self) -> dict[str, Any]:
        return {
            "sampled_at": self.sampled_at,
            "version_no": self.version_no,
            "event_id": self.event_id,
        }

    @classmethod
    def from_mapping(cls, value: Any) -> "SortKey":
        if not isinstance(value, dict):
            raise ValueError("sort key must be an object")
        sampled_at = value.get("sampled_at")
        version_no = value.get("version_no")
        event_id = value.get("event_id")
        if not isinstance(sampled_at, str) or not sampled_at:
            raise ValueError("sort key sampled_at must be a non-empty string")
        if isinstance(version_no, bool) or not isinstance(version_no, int):
            raise ValueError("sort key version_no must be an integer")
        if not isinstance(event_id, str) or not event_id:
            raise ValueError("sort key event_id must be a non-empty string")
        return cls(sampled_at=sampled_at, version_no=version_no, event_id=event_id)


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    station_id: str
    pollutant: str
    sampled_at: str
    concentration: float
    validation_status: str
    commit_tick: int
    committed: bool


@dataclass(frozen=True)
class VersionRecord:
    event_id: str
    version_no: int
    kind: str
    commit_tick: int
    committed: bool
    target_version: int | None
    source_id: str
    reason: str | None
    payload: dict[str, Any]


@dataclass(frozen=True)
class VersionAssessment:
    version_no: int
    kind: str
    commit_tick: int
    committed: bool
    target_version: int | None
    source_id: str
    visible: bool
    reason_code: str
    reason: str
    payload: dict[str, Any]

    def as_dict(self, snapshot_tick: int) -> dict[str, Any]:
        return {
            "version_no": self.version_no,
            "kind": self.kind,
            "commit_tick": self.commit_tick,
            "committed": self.committed,
            "target_version": self.target_version,
            "source_id": self.source_id,
            "visible": self.visible,
            "reason_code": self.reason_code,
            "reason": self.reason,
            "snapshot_tick": snapshot_tick,
        }


@dataclass(frozen=True)
class ResolvedRow:
    event_id: str
    station_id: str
    pollutant: str
    sampled_at: str
    concentration: float
    validation_status: str
    version_no: int
    commit_tick: int
    sort_key: SortKey
    assessments: tuple[VersionAssessment, ...]

    def version_key(self) -> tuple[str, int]:
        return self.event_id, self.version_no

    def as_dict(self, snapshot_tick: int, *, decision: str | None = None) -> dict[str, Any]:
        result = {
            "event_id": self.event_id,
            "station_id": self.station_id,
            "pollutant": self.pollutant,
            "sampled_at": self.sampled_at,
            "concentration": self.concentration,
            "validation_status": self.validation_status,
            "version_no": self.version_no,
            "commit_tick": self.commit_tick,
            "sort_key": self.sort_key.as_dict(),
            "snapshot_tick": snapshot_tick,
        }
        if decision is not None:
            result["decision"] = decision
        return result


@dataclass(frozen=True)
class EventResolution:
    event_id: str
    station_id: str
    pollutant: str
    sampled_at: str
    commit_tick: int
    assessments: tuple[VersionAssessment, ...]
    visible_row: ResolvedRow | None
