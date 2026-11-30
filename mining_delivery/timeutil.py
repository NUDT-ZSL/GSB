"""Logical time parsing shared by input validation and event ordering."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Tuple


class InvalidLogicalTime(ValueError):
    """Raised when a logical or business time cannot be compared."""


_NUMBER_RE = re.compile(r"^[+-]?\d+(?:\.\d+)?$")


def time_sort_key(value: Any) -> Tuple[int, Decimal]:
    """Return a deterministic comparison key.

    Numeric values are logical ticks and sort as numbers. ISO-8601 strings are
    normalized to UTC microseconds. Inputs within one run should not mix the
    two families; the family discriminator keeps mixed inputs deterministic.
    """

    if isinstance(value, bool) or value is None:
        raise InvalidLogicalTime("logical time must be a number or ISO-8601 string")

    if isinstance(value, (int, float)):
        try:
            return (0, Decimal(str(value)))
        except InvalidOperation as exc:
            raise InvalidLogicalTime("invalid numeric logical time") from exc

    if not isinstance(value, str) or not value.strip():
        raise InvalidLogicalTime("logical time must be a non-empty number or string")

    text = value.strip()
    if _NUMBER_RE.fullmatch(text):
        try:
            return (0, Decimal(text))
        except InvalidOperation as exc:
            raise InvalidLogicalTime("invalid numeric logical time") from exc

    iso_text = text[:-1] + "+00:00" if text.endswith(("Z", "z")) else text
    try:
        parsed = datetime.fromisoformat(iso_text)
    except ValueError as exc:
        raise InvalidLogicalTime(
            "logical time must be an integer tick or ISO-8601 datetime"
        ) from exc

    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    parsed = parsed.astimezone(timezone.utc)
    epoch = datetime(1970, 1, 1, tzinfo=timezone.utc)
    delta = parsed - epoch
    micros = (
        delta.days * 86_400_000_000
        + delta.seconds * 1_000_000
        + delta.microseconds
    )
    return (1, Decimal(micros))


def json_time(value: Any) -> Any:
    """Keep the original time representation in JSON output."""

    return value
