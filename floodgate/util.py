"""Small deterministic JSON, hashing, time, and numeric helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


METRIC_ORDER = ("water_level", "gate_opening", "flow")
METRIC_ALIASES = {
    "water_level": "water_level",
    "water-level": "water_level",
    "waterlevel": "water_level",
    "level": "water_level",
    "wl": "water_level",
    "水位": "water_level",
    "gate_opening": "gate_opening",
    "gate-opening": "gate_opening",
    "opening": "gate_opening",
    "gate": "gate_opening",
    "go": "gate_opening",
    "开度": "gate_opening",
    "闸门开度": "gate_opening",
    "flow": "flow",
    "discharge": "flow",
    "流量": "flow",
}


def normalize_metric(value: Any) -> str:
    if value is None:
        return ""
    key = str(value).strip().lower()
    return METRIC_ALIASES.get(key, key)


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str]) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def stable_text(*parts: Any) -> str:
    """Return a deterministic digest suitable for IDs and pseudo-noise."""
    payload = "\x1f".join(str(part) for part in parts).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def stable_noise(*parts: Any) -> float:
    """Stable pseudo-random number in [0, 1), independent of Python RNG."""
    digest = stable_text("noise", *parts)
    return int(digest[:16], 16) / float(16**16)


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def json_dumps_pretty(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    ) + "\n"


def atomic_write_text(path: str | os.PathLike[str], text: str) -> None:
    """Write a complete file then atomically replace the destination."""
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(
        prefix=f".{destination.name}.", dir=str(destination.parent), text=True
    )
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, destination)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def atomic_write_json(path: str | os.PathLike[str], value: Any) -> None:
    atomic_write_text(path, json_dumps_pretty(value))


def append_json_line(handle: Any, value: Any) -> None:
    handle.write(canonical_json(value))
    handle.write("\n")
    handle.flush()
    os.fsync(handle.fileno())


def read_json_lines(path: str | os.PathLike[str]) -> list[dict[str, Any]]:
    """Read JSONL while accepting a top-level JSON array as a convenience."""
    text = Path(path).read_text(encoding="utf-8")
    if not text.strip():
        return []
    stripped = text.lstrip()
    if stripped.startswith("["):
        value = json.loads(text)
        if not isinstance(value, list):
            raise ValueError(f"{path}: expected a JSON array")
        return [item for item in value if isinstance(item, dict)]

    records: list[dict[str, Any]] = []
    for line_number, line in enumerate(text.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError as error:
            raise ValueError(f"{path}:{line_number}: invalid JSON: {error}") from error
        if not isinstance(value, dict):
            raise ValueError(f"{path}:{line_number}: expected a JSON object")
        records.append(value)
    return records


def read_json_lines_lenient(path: str | os.PathLike[str]) -> tuple[list[dict[str, Any]], int]:
    """Read JSONL, ignoring a corrupted trailing line from an interrupted append.

    Only invalid lines are skipped. The count of skipped lines is returned so
    callers can surface a warning rather than silently hiding malformed input.
    """
    source = Path(path)
    if not source.exists():
        return [], 0
    text = source.read_text(encoding="utf-8")
    if not text.strip():
        return [], 0
    if text.lstrip().startswith("["):
        return read_json_lines(path), 0
    records: list[dict[str, Any]] = []
    skipped = 0
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            value = json.loads(line)
        except json.JSONDecodeError:
            skipped += 1
            continue
        if isinstance(value, dict):
            records.append(value)
        else:
            skipped += 1
    return records, skipped


def ensure_newline_terminated(path: str | os.PathLike[str]) -> None:
    """Make an append-only file safe to continue after a truncated last write."""
    destination = Path(path)
    if not destination.exists() or destination.stat().st_size == 0:
        return
    with open(destination, "rb+") as handle:
        handle.seek(-1, os.SEEK_END)
        if handle.read(1) != b"\n":
            handle.write(b"\n")
            handle.flush()
            os.fsync(handle.fileno())


def clamp(value: float, lower: float, upper: float) -> float:
    return max(lower, min(upper, value))


def median(values: Iterable[float]) -> float | None:
    ordered = sorted(values)
    if not ordered:
        return None
    middle = len(ordered) // 2
    if len(ordered) % 2:
        return ordered[middle]
    return (ordered[middle - 1] + ordered[middle]) / 2.0


def confidence_label(confidence: float | None) -> str:
    if confidence is None or confidence <= 0:
        return "none"
    if confidence >= 0.75:
        return "high"
    if confidence >= 0.5:
        return "medium"
    return "low"


def parse_clock(value: Any) -> float | None:
    """Convert an ISO timestamp or numeric clock to seconds for comparison."""
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip()
    try:
        return float(text)
    except ValueError:
        pass
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.timestamp()


def iso_time(timestamp: float, tz_offset_hours: int = 8) -> str:
    tz = timezone.utc if tz_offset_hours == 0 else None
    if tz is None:
        from datetime import timedelta

        tz = timezone(timedelta(hours=tz_offset_hours))
    return datetime.fromtimestamp(timestamp, tz=tz).isoformat(timespec="seconds")


def round_value(value: float, digits: int = 6) -> float:
    if not math.isfinite(value):
        raise ValueError("non-finite numeric value")
    return round(float(value), digits)

