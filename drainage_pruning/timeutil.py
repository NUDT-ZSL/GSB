"""Timestamp normalization and partition-day boundary helpers."""

from __future__ import annotations

from datetime import date, datetime, time, timedelta


class TimestampError(ValueError):
    """Raised when a runtime timestamp cannot be understood."""


def parse_timestamp(value: str, *, end_of_day: bool = False) -> datetime:
    text = str(value).strip()
    if not text:
        raise TimestampError("时间不能为空")

    normalized = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(normalized)
    except ValueError as exc:
        raise TimestampError(f"无法解析时间: {value!r}") from exc

    if parsed.tzinfo is not None:
        parsed = parsed.astimezone().replace(tzinfo=None)

    if len(text) == 10 and text[4] == "-" and text[7] == "-":
        parsed = datetime.combine(
            parsed.date(),
            time(23, 59, 59, 999999) if end_of_day else time.min,
        )
    return parsed.replace(microsecond=0) if parsed.microsecond == 0 else parsed


def normalize_timestamp(value: str | datetime) -> str:
    parsed = value if isinstance(value, datetime) else parse_timestamp(str(value))
    if parsed.microsecond:
        return parsed.strftime("%Y-%m-%d %H:%M:%S.%f")
    return parsed.strftime("%Y-%m-%d %H:%M:%S")


def timestamp_sort_key(value: object) -> tuple[str, str]:
    text = "" if value is None else str(value)
    try:
        parsed = parse_timestamp(text)
    except TimestampError:
        return ("", text)
    return (normalize_timestamp(parsed), text)


def day_start(day: date) -> datetime:
    return datetime.combine(day, time.min)


def day_end_inclusive(day: date) -> datetime:
    return datetime.combine(day, time(23, 59, 59, 999999))


def day_end_marker(day: date) -> datetime:
    """The business notion of a partition's last second (23:59:59)."""
    return datetime.combine(day, time(23, 59, 59))


def day_intersects_window(day: date, start: datetime, end: datetime) -> bool:
    start_day = day_start(day)
    next_day = day_start(day + timedelta(days=1))
    return start <= day_end_inclusive(day) and end >= start_day and end < next_day


def boundary_endpoints(day: date, start: datetime, end: datetime) -> list[str]:
    endpoints: list[str] = []
    if start == day_start(day):
        endpoints.append("start")
    if day_end_marker(day) <= end < day_start(day + timedelta(days=1)):
        endpoints.append("end")
    return endpoints


def iter_days(start: datetime, end: datetime) -> list[date]:
    if end < start:
        return []
    current = start.date()
    last = end.date()
    result: list[date] = []
    while current <= last:
        if day_intersects_window(current, start, end):
            result.append(current)
        current += timedelta(days=1)
    return result

