"""Deterministic UTC timestamp helpers."""

from __future__ import annotations

from calendar import timegm
from datetime import datetime, timezone


def parse_timestamp(value: str | int | datetime) -> int:
    """Parse an ISO-8601 timestamp and return whole UTC seconds."""

    if isinstance(value, datetime):
        moment = value.astimezone(timezone.utc)
        return int(timegm(moment.timetuple()))
    if isinstance(value, int):
        return value

    text = str(value).strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    moment = datetime.fromisoformat(text)
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=timezone.utc)
    return int(timegm(moment.astimezone(timezone.utc).timetuple()))


def format_timestamp(epoch_seconds: int) -> str:
    """Format whole UTC seconds as a stable ``...Z`` ISO timestamp."""

    moment = datetime.fromtimestamp(int(epoch_seconds), tz=timezone.utc)
    return moment.strftime("%Y-%m-%dT%H:%M:%SZ")


def compact_timestamp(epoch_seconds: int) -> str:
    return format_timestamp(epoch_seconds).replace("-", "").replace(":", "")
