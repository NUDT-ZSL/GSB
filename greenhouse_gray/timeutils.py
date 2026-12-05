"""Logical-time parsing and formatting helpers."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def parse_logical_time(value: Any) -> int:
    """Parse an ISO-8601 string or numeric epoch into UTC milliseconds."""
    if isinstance(value, bool):
        raise ValueError("boolean is not a logical time")
    if isinstance(value, (int, float)):
        number = float(value)
        if number < 0:
            raise ValueError("logical time cannot be negative")
        if number < 10_000_000_000:
            return int(round(number * 1000))
        return int(round(number))
    if not isinstance(value, str):
        raise ValueError(f"unsupported logical time type: {type(value).__name__}")

    text = value.strip()
    if not text:
        raise ValueError("empty logical time")
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"

    parsed = datetime.fromisoformat(text)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return int((parsed.astimezone(timezone.utc) - EPOCH) / timedelta(milliseconds=1))


def format_logical_time(epoch_ms: int) -> str:
    """Format UTC epoch milliseconds as an ISO-8601 string with ``Z``."""
    moment = EPOCH + timedelta(milliseconds=int(epoch_ms))
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def current_utc_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace(
        "+00:00", "Z"
    )
