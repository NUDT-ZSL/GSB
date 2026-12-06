"""Small deterministic helpers shared by the pipeline."""

from __future__ import annotations

import hashlib
import json
import math
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence


def sha256_json(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def floor_minute(value: datetime) -> datetime:
    return value.replace(second=0, microsecond=0)


def format_datetime(value: datetime) -> str:
    return value.isoformat(timespec="seconds")


def minute_range(
    start: datetime, end: datetime
) -> list[datetime]:
    count = int((end - start).total_seconds() // 60) + 1
    return [start + timedelta(minutes=index) for index in range(max(0, count))]


def contiguous_ranges(
    values: Iterable[datetime],
) -> list[dict[str, str]]:
    ordered = sorted(set(values))
    if not ordered:
        return []
    ranges: list[dict[str, str]] = []
    range_start = ordered[0]
    previous = ordered[0]
    for value in ordered[1:]:
        if value - previous > timedelta(minutes=1):
            ranges.append(
                {
                    "start": format_datetime(range_start),
                    "end": format_datetime(previous),
                }
            )
            range_start = value
        previous = value
    ranges.append(
        {
            "start": format_datetime(range_start),
            "end": format_datetime(previous),
        }
    )
    return ranges


def safe_float(value: Any, default: float = math.nan) -> float:
    try:
        if value is None or value == "":
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


def safe_int(value: Any, default: int = 0) -> int:
    try:
        if value is None or value == "":
            return default
        return int(float(value))
    except (TypeError, ValueError):
        return default


def percentile(values: Sequence[float], q: float) -> float:
    if not values:
        return math.nan
    ordered = sorted(values)
    position = (len(ordered) - 1) * min(1.0, max(0.0, q))
    lower = int(math.floor(position))
    upper = int(math.ceil(position))
    if lower == upper:
        return float(ordered[lower])
    weight = position - lower
    return float(ordered[lower] * (1 - weight) + ordered[upper] * weight)


def rounded(value: Any, digits: int = 4) -> Any:
    if isinstance(value, bool):
        return value
    if isinstance(value, int):
        return value
    if isinstance(value, float):
        if not math.isfinite(value):
            return None
        return round(value, digits)
    if isinstance(value, dict):
        return {key: rounded(item, digits) for key, item in value.items()}
    if isinstance(value, list):
        return [rounded(item, digits) for item in value]
    if isinstance(value, tuple):
        return [rounded(item, digits) for item in value]
    return value


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(rounded(value), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def load_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def project_root() -> Path:
    return Path(__file__).resolve().parent.parent

