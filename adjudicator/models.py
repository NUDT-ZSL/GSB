from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any


UTC = timezone.utc


def parse_timestamp(value: Any) -> datetime:
    """Parse an ISO logical timestamp or integral/float Unix seconds."""
    if isinstance(value, bool):
        raise ValueError("时间戳不能是布尔值")
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(float(value), tz=UTC)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("时间戳不能为空")
        if text.endswith("Z"):
            text = text[:-1] + "+00:00"
        try:
            dt = datetime.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("时间戳须为 ISO-8601 或 Unix 秒") from exc
    else:
        raise ValueError("时间戳类型非法")
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    return dt.astimezone(UTC)


def format_timestamp(value: datetime) -> str:
    return value.astimezone(UTC).isoformat(timespec="seconds").replace("+00:00", "Z")


def parse_date(value: Any) -> date:
    """Parse an inclusive date boundary, accepting a date-only ISO string."""
    if isinstance(value, bool):
        raise ValueError("日期不能是布尔值")
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError("日期不能为空")
        if "T" in text or " " in text:
            try:
                return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
            except ValueError as exc:
                raise ValueError("日期须为 ISO-8601") from exc
        try:
            return date.fromisoformat(text)
        except ValueError as exc:
            raise ValueError("日期须为 YYYY-MM-DD") from exc
    raise ValueError("日期类型非法")


def format_date(value: date) -> str:
    return value.isoformat()


def parse_integer(value: Any, *, minimum: int | None = None, field_name: str = "数值") -> int:
    if isinstance(value, bool):
        raise ValueError(f"{field_name}不能是布尔值")
    if isinstance(value, int):
        result = value
    elif isinstance(value, float):
        if not value.is_integer():
            raise ValueError(f"{field_name}须为整数")
        result = int(value)
    elif isinstance(value, str):
        text = value.strip()
        if not text:
            raise ValueError(f"{field_name}不能为空")
        try:
            result = int(text, 10)
        except ValueError as exc:
            raise ValueError(f"{field_name}须为十进制整数") from exc
    else:
        raise ValueError(f"{field_name}类型非法")
    if minimum is not None and result < minimum:
        raise ValueError(f"{field_name}不得小于 {minimum}")
    return result


@dataclass(frozen=True, slots=True)
class Instance:
    instance_id: str
    org_id: str
    version: int
    coverage_start: date
    coverage_end: date
    lease_seconds: int
    registered_at: datetime
    grace_seconds: int

    @property
    def coverage_width_days(self) -> int:
        return (self.coverage_end - self.coverage_start).days

    @property
    def initial_expires_at(self) -> datetime:
        from datetime import timedelta

        return self.registered_at + timedelta(seconds=self.lease_seconds)

    def coverage_dict(self) -> dict[str, str]:
        return {
            "start": format_date(self.coverage_start),
            "end": format_date(self.coverage_end),
        }

    def identity_dict(self) -> dict[str, Any]:
        return {
            "instance_id": self.instance_id,
            "org_id": self.org_id,
            "version": self.version,
            "coverage": self.coverage_dict(),
        }


@dataclass(frozen=True, slots=True)
class RenewalEvent:
    instance_id: str
    at: datetime
    event_seq: int
    result: str
    source_index: int = field(compare=False, default=0)

    @property
    def succeeded(self) -> bool:
        return self.result == "success"


@dataclass(slots=True)
class ParsedInput:
    instances: dict[str, Instance]
    events: list[RenewalEvent]
    errors: list[dict[str, Any]]
    default_grace_seconds: int
    org_ids: list[str]

    @property
    def events_by_time(self) -> dict[datetime, list[RenewalEvent]]:
        grouped: dict[datetime, list[RenewalEvent]] = {}
        for event in self.events:
            grouped.setdefault(event.at, []).append(event)
        for values in grouped.values():
            values.sort(key=lambda item: (item.event_seq, item.source_index))
        return grouped
