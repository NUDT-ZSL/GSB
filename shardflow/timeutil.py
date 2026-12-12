from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any


_ISO_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?$"
)


def parse_iso_seconds(text: str) -> float:
    value = text.strip()
    if value.endswith("Z"):
        value = value[:-1] + "+00:00"
    dt = datetime.fromisoformat(value)
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return float(dt.timestamp())


def parse_time_scalar(value: Any) -> tuple[float, bool]:
    """Return (numeric value, was_iso)."""

    if value is None:
        raise ValueError("missing time value")
    if isinstance(value, (int, float)):
        return float(value), False
    text = str(value).strip()
    if not text:
        raise ValueError("empty time value")
    if _ISO_RE.match(text):
        return parse_iso_seconds(text), True
    try:
        return float(text), False
    except ValueError as exc:
        raise ValueError(f"unrecognised time value: {text!r}") from exc


def infer_time_scale(values: list[float], iso_flags: list[bool]) -> tuple[float, str]:
    """Infer whether numeric timestamps are seconds or milliseconds.

    Returns (divisor, unit).  ISO timestamps are already seconds and are
    never rescaled.
    """

    if not values:
        return 1.0, "seconds"
    numeric = [v for v, iso in zip(values, iso_flags) if not iso]
    if not numeric:
        return 1.0, "epoch_seconds"
    mn, mx = min(numeric), max(numeric)
    span = mx - mn
    if mx > 1e11:
        return 1000.0, "epoch_milliseconds"
    if mx > 1e9 and span > 86400:
        return 1.0, "epoch_seconds"
    if mx > 1e7 and span > 86400:
        return 1000.0, "relative_milliseconds"
    return 1.0, "seconds"


def human_seconds(seconds: float) -> str:
    seconds = float(seconds)
    if seconds < 60:
        return f"{seconds:.1f}s"
    if seconds < 3600:
        return f"{seconds / 60:.1f}min"
    return f"{seconds / 3600:.2f}h"
