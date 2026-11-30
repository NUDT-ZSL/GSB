from __future__ import annotations

from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def parse_iso_datetime(value: str, timezone: str) -> datetime:
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=ZoneInfo(timezone))
    return parsed


def parse_config_time(value: str, config_date: str, timezone: str) -> datetime:
    parsed = parse_iso_datetime(value, timezone) if "T" in value else None
    if parsed is not None:
        return parsed
    if ":" not in value:
        raise ValueError(f"invalid clock time: {value!r}")
    parsed_time = time.fromisoformat(value)
    return datetime.combine(date.fromisoformat(config_date), parsed_time, ZoneInfo(timezone))


def minutes_between(start: datetime, end: datetime) -> float:
    return (end - start).total_seconds() / 60.0


def isoformat_in_zone(value: datetime, timezone: str) -> str:
    return value.astimezone(ZoneInfo(timezone)).isoformat(timespec="seconds")


def add_minutes(value: datetime, minutes: float) -> datetime:
    return value + timedelta(minutes=minutes)
