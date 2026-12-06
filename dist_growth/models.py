"""Data models used by the loader and analysis pipeline."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True)
class LoadIssue:
    path: str
    code: str
    message: str
    severity: str = "error"
    instance_id: str | None = None
    role: str | None = None
    metric: str | None = None
    instance_ids: tuple[str, ...] | None = None

    def to_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "severity": self.severity,
            "path": self.path,
            "code": self.code,
            "message": self.message,
        }
        if self.instance_id is not None:
            result["instance_id"] = self.instance_id
        if self.role is not None:
            result["role"] = self.role
        if self.metric is not None:
            result["metric"] = self.metric
        if self.instance_ids is not None:
            result["instance_ids"] = list(self.instance_ids)
        return result


@dataclass(frozen=True)
class TelemetryPoint:
    timestamp: int
    value: int

    def to_dict(self) -> dict[str, int]:
        return {"timestamp": self.timestamp, "value": self.value}


@dataclass
class TelemetryRecord:
    instance_id: str
    role: str
    metric: str
    timestamp: int
    value: int
    source_index: int


@dataclass(frozen=True)
class RoleDefinition:
    role: str
    instances: tuple[str, ...]
    quotas: dict[str, int]
    deviation_threshold: float
    source_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "role": self.role,
            "instances": list(self.instances),
            "quotas": dict(self.quotas),
            "deviation_threshold": self.deviation_threshold,
        }


@dataclass
class Series:
    instance_id: str
    role: str
    metric: str
    points: list[TelemetryPoint]
    quota: int | None
    deviation_threshold: float

    @property
    def sorted_points(self) -> list[TelemetryPoint]:
        return sorted(self.points, key=lambda point: point.timestamp)

    def to_dict(self, include_points: bool = True) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "instance_id": self.instance_id,
            "role": self.role,
            "metric": self.metric,
            "quota": self.quota,
            "deviation_threshold": self.deviation_threshold,
            "point_count": len(self.points),
            "first_timestamp": self.sorted_points[0].timestamp if self.points else None,
            "last_timestamp": self.sorted_points[-1].timestamp if self.points else None,
        }
        if include_points:
            payload["points"] = [
                point.to_dict() for point in self.sorted_points
            ]
        return payload


@dataclass(frozen=True)
class EventRecord:
    event_id: str
    event_type: str
    original_event_type: str
    logical_time: int
    instances: tuple[str, ...]
    source_index: int

    def to_dict(self) -> dict[str, Any]:
        return {
            "event_id": self.event_id,
            "event_type": self.event_type,
            "original_event_type": self.original_event_type,
            "logical_time": self.logical_time,
            "instances": list(self.instances),
        }


@dataclass
class LoadResult:
    series: list[Series] = field(default_factory=list)
    roles: dict[str, RoleDefinition] = field(default_factory=dict)
    events: list[EventRecord] = field(default_factory=list)
    issues: list[LoadIssue] = field(default_factory=list)
    telemetry_record_count: int = 0

    @property
    def errors(self) -> list[LoadIssue]:
        return [issue for issue in self.issues if issue.severity == "error"]

    def series_by_role_metric(self) -> list[dict[str, Any]]:
        groups: dict[tuple[str, str], list[Series]] = {}
        for series in self.series:
            groups.setdefault((series.role, series.metric), []).append(series)
        result = []
        for (role, metric), grouped in sorted(groups.items()):
            result.append(
                {
                    "role": role,
                    "metric": metric,
                    "series": [
                        item.to_dict(include_points=True)
                        for item in sorted(grouped, key=lambda item: item.instance_id)
                    ],
                }
            )
        return result

    def load_report(self) -> dict[str, Any]:
        error_list = [issue.to_dict() for issue in self.errors]
        warning_list = [
            issue.to_dict()
            for issue in self.issues
            if issue.severity != "error"
        ]
        return {
            "valid": not error_list,
            "telemetry_record_count": self.telemetry_record_count,
            "valid_series_count": len(self.series),
            "role_count": len(self.roles),
            "event_count": len(self.events),
            "error_count": len(error_list),
            "warning_count": len(warning_list),
            "errors": error_list,
            "warnings": warning_list,
            "series_by_role_metric": self.series_by_role_metric(),
            "events": [event.to_dict() for event in self.events],
        }

