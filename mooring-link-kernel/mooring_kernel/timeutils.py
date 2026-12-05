"""Deterministic logical-time helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

LOCAL_TZ = timezone(timedelta(hours=8), name="Asia/Shanghai")


def parse_logical_time(value: Any) -> datetime | None:
    """Parse ISO-8601 strings or integer/float epoch seconds.

    Return a timezone-aware datetime, or ``None`` when the value is missing or
    cannot be interpreted.
    """
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=LOCAL_TZ)
        except (OverflowError, OSError, ValueError):
            return None
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None
    try:
        parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        try:
            parsed = datetime.fromtimestamp(float(text), tz=LOCAL_TZ)
        except (ValueError, OverflowError, OSError):
            return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=LOCAL_TZ)
    return parsed.astimezone(LOCAL_TZ)


def format_logical_time(value: datetime) -> str:
    return value.astimezone(LOCAL_TZ).isoformat(timespec="seconds")


def cycle_logical_time(start_time: str, cycle_index: int, period_seconds: int) -> str:
    start = parse_logical_time(start_time)
    if start is None:
        raise ValueError(f"invalid generator start_time: {start_time!r}")
    moment = start + timedelta(seconds=(cycle_index - 1) * period_seconds)
    return format_logical_time(moment)


def cycle_index_for_time(
    event_time: str,
    start_time: str,
    period_seconds: int,
    cycle_count: int,
) -> int | None:
    event = parse_logical_time(event_time)
    start = parse_logical_time(start_time)
    if event is None or start is None or period_seconds <= 0:
        return None
    offset_seconds = (event - start).total_seconds()
    index = int(round(offset_seconds / period_seconds)) + 1
    if index < 1 or index > cycle_count:
        return None
    return index
