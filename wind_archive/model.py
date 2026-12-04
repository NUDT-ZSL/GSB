from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping

from .errors import ArchiveError


FORMAT_IMAGE = "wind-archive-shards/v1"
FORMAT_QUERY = "wind-archive-query/v1"
FORMAT_RESULT = "wind-archive-query-result/v1"
FORMAT_BASELINE = "wind-archive-baseline/v1"
FORMAT_DIAGNOSTIC = "wind-archive-diagnostic/v1"
FORMAT_VERIFICATION = "wind-archive-verification/v1"


def normalize_timestamp(value: Any, field: str = "collected_at") -> str:
    if not isinstance(value, str) or not value:
        raise ArchiveError(f"{field} must be a non-empty ISO-8601 string")
    text = value[:-1] + "+00:00" if value.endswith("Z") else value
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError as exc:
        raise ArchiveError(f"{field} is not a valid ISO-8601 timestamp: {value}") from exc
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    rendered = parsed.isoformat()
    return rendered[:-6] + "Z" if rendered.endswith("+00:00") else rendered


def _required_int(record: Mapping[str, Any], field: str, *, minimum: int = 0) -> int:
    value = record.get(field)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ArchiveError(f"record field {field!r} must be an integer")
    if value < minimum:
        raise ArchiveError(f"record field {field!r} must be >= {minimum}")
    return value


@dataclass(frozen=True, order=True)
class IndexKey:
    blade_id: int
    point: str
    collected_at: str

    @classmethod
    def from_record(cls, record: Mapping[str, Any]) -> "IndexKey":
        blade_id = _required_int(record, "blade_id")
        point = record.get("point")
        if not isinstance(point, str) or not point:
            raise ArchiveError("record field 'point' must be a non-empty string")
        collected_at = normalize_timestamp(record.get("collected_at"))
        return cls(blade_id=blade_id, point=point, collected_at=collected_at)

    def as_dict(self) -> dict[str, Any]:
        return {
            "blade_id": self.blade_id,
            "point": self.point,
            "collected_at": self.collected_at,
        }


def normalize_version_vector(value: Any) -> dict[str, int]:
    if not isinstance(value, Mapping) or not value:
        raise ArchiveError("record field 'version_vector' must be a non-empty object")
    normalized: dict[str, int] = {}
    for node, counter in value.items():
        if not isinstance(node, str) or not node:
            raise ArchiveError("version_vector node names must be non-empty strings")
        if isinstance(counter, bool) or not isinstance(counter, int) or counter < 0:
            raise ArchiveError(f"version_vector[{node!r}] must be a non-negative integer")
        normalized[node] = counter
    return normalized


def normalize_record(raw: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(raw, Mapping):
        raise ArchiveError("each record must be a JSON object")
    key = IndexKey.from_record(raw)

    tombstone = raw.get("tombstone")
    if not isinstance(tombstone, bool):
        raise ArchiveError("record field 'tombstone' must be a boolean")

    load_value = raw.get("load_value", raw.get("value"))
    if load_value is not None and (
        isinstance(load_value, bool) or not isinstance(load_value, (int, float))
    ):
        raise ArchiveError("record field 'load_value' must be numeric or null")
    if not tombstone and load_value is None:
        raise ArchiveError("a non-tombstone record must contain a numeric load_value")

    logical_time = _required_int(raw, "logical_time")
    return {
        "blade_id": key.blade_id,
        "point": key.point,
        "collected_at": key.collected_at,
        "load_value": load_value,
        "version_vector": normalize_version_vector(raw.get("version_vector")),
        "tombstone": tombstone,
        "logical_time": logical_time,
    }


@dataclass(frozen=True)
class QuerySpec:
    blade_start: int
    blade_end: int
    time_start: str
    time_end: str
    points: tuple[str, ...]
    unavailable_shards: tuple[dict[str, Any], ...]

    def matches(self, record: Mapping[str, Any]) -> bool:
        key = IndexKey.from_record(record)
        return (
            self.blade_start <= key.blade_id <= self.blade_end
            and self.time_start <= key.collected_at <= self.time_end
            and key.point in self.points
        )

    def as_dict(self) -> dict[str, Any]:
        return {
            "blade_id_range": {"start": self.blade_start, "end": self.blade_end},
            "time_range": {"start": self.time_start, "end": self.time_end},
            "points": list(self.points),
            "unavailable_shards": [dict(item) for item in self.unavailable_shards],
        }


def _normalize_range_object(
    value: Any, field: str, *, timestamp: bool = False
) -> tuple[Any, Any]:
    if not isinstance(value, Mapping):
        raise ArchiveError(f"query field {field!r} must be an object")
    start = value.get("start")
    end = value.get("end")
    if timestamp:
        start = normalize_timestamp(start, f"{field}.start")
        end = normalize_timestamp(end, f"{field}.end")
    else:
        if isinstance(start, bool) or not isinstance(start, int):
            raise ArchiveError(f"query field {field}.start must be an integer")
        if isinstance(end, bool) or not isinstance(end, int):
            raise ArchiveError(f"query field {field}.end must be an integer")
        if end < start:
            raise ArchiveError(f"query field {field}.end must be >= start")
    if end < start:
        raise ArchiveError(f"query field {field}.end must be >= start")
    return start, end


def _normalize_unavailable(value: Any) -> tuple[dict[str, Any], ...]:
    if value is None:
        return ()
    if not isinstance(value, list):
        raise ArchiveError("query field 'unavailable_shards' must be an array")
    entries: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in value:
        if isinstance(item, str):
            entry = {
                "shard_id": item,
                "status": "unavailable",
                "reason": "shard marked unavailable by query",
            }
        elif isinstance(item, Mapping):
            shard_id = item.get("shard_id")
            status = item.get("status", "unavailable")
            reason = item.get("reason", "shard marked unavailable by query")
            if not isinstance(shard_id, str) or not shard_id:
                raise ArchiveError("unavailable shard entry requires non-empty shard_id")
            if not isinstance(status, str) or not status:
                raise ArchiveError("unavailable shard status must be a non-empty string")
            if not isinstance(reason, str) or not reason:
                raise ArchiveError("unavailable shard reason must be a non-empty string")
            entry = {"shard_id": shard_id, "status": status, "reason": reason}
        else:
            raise ArchiveError("unavailable shards must be strings or objects")
        if entry["shard_id"] in seen:
            raise ArchiveError(f"duplicate unavailable shard: {entry['shard_id']}")
        seen.add(entry["shard_id"])
        entries.append(entry)
    return tuple(entries)


def normalize_query(raw: Mapping[str, Any]) -> QuerySpec:
    if not isinstance(raw, Mapping):
        raise ArchiveError("query request must be a JSON object")
    fmt = raw.get("format", FORMAT_QUERY)
    if fmt != FORMAT_QUERY:
        raise ArchiveError(f"unsupported query format: {fmt!r}")
    blade_start, blade_end = _normalize_range_object(
        raw.get("blade_id_range"), "blade_id_range"
    )
    time_start, time_end = _normalize_range_object(
        raw.get("time_range"), "time_range", timestamp=True
    )
    points_raw = raw.get("points")
    if not isinstance(points_raw, list) or not points_raw:
        raise ArchiveError("query field 'points' must be a non-empty array")
    points: list[str] = []
    for point in points_raw:
        if not isinstance(point, str) or not point:
            raise ArchiveError("query points must be non-empty strings")
        if point not in points:
            points.append(point)
    return QuerySpec(
        blade_start=blade_start,
        blade_end=blade_end,
        time_start=time_start,
        time_end=time_end,
        points=tuple(sorted(points)),
        unavailable_shards=_normalize_unavailable(raw.get("unavailable_shards", [])),
    )

