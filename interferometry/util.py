from __future__ import annotations

import csv
import hashlib
import json
import math
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence


def canonical_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def sha256_json(value: Any) -> str:
    return sha256_text(canonical_json(value))


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def round_float(value: float, digits: int = 8) -> float:
    if not math.isfinite(float(value)):
        raise ValueError(f"non-finite numeric value: {value!r}")
    return float(round(float(value), digits))


def read_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def write_json(path: str | Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    path.write_text(payload + "\n", encoding="utf-8")


def write_jsonl(path: str | Path, rows: Iterable[Mapping[str, Any]]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as handle:
        for row in rows:
            handle.write(canonical_json(row) + "\n")


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    with Path(path).open("r", encoding="utf-8") as handle:
        return [json.loads(line) for line in handle if line.strip()]


def write_csv(path: str | Path, rows: Sequence[Mapping[str, Any]], fieldnames: Sequence[str] | None = None) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if fieldnames is None:
        fieldnames = list(rows[0].keys()) if rows else []
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: _csv_value(row.get(key)) for key in fieldnames})


def read_csv(path: str | Path) -> list[dict[str, str]]:
    with Path(path).open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def _csv_value(value: Any) -> Any:
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, (dict, list, tuple)):
        return canonical_json(value)
    return value


def parse_datetime(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed


def isoformat(value: datetime) -> str:
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat(timespec="seconds")


def add_seconds(value: datetime, seconds: int) -> datetime:
    from datetime import timedelta

    return value + timedelta(seconds=seconds)


def stable_sort_key(*parts: Any) -> tuple[str, ...]:
    return tuple("" if part is None else str(part) for part in parts)


def first_difference(
    left: Sequence[Mapping[str, Any]],
    right: Sequence[Mapping[str, Any]],
    key_fields: Sequence[str],
    label: str,
) -> dict[str, Any] | None:
    """Return the first differing field, with a stable sample identifier."""

    left_sorted = sorted(left, key=lambda row: tuple(str(row.get(key, "")) for key in key_fields))
    right_sorted = sorted(right, key=lambda row: tuple(str(row.get(key, "")) for key in key_fields))
    left_by_key = {
        tuple(str(row.get(key, "")) for key in key_fields): row for row in left_sorted
    }
    right_by_key = {
        tuple(str(row.get(key, "")) for key in key_fields): row for row in right_sorted
    }

    if set(left_by_key) != set(right_by_key):
        only_left = sorted(set(left_by_key) - set(right_by_key))
        only_right = sorted(set(right_by_key) - set(left_by_key))
        sample_key = (only_left or only_right)[0]
        return {
            "artifact": label,
            "sample_id": dict(zip(key_fields, sample_key)).get("sample_id", "|".join(sample_key)),
            "key": dict(zip(key_fields, sample_key)),
            "field": "__presence__",
            "left": "present" if sample_key in left_by_key else "missing",
            "right": "present" if sample_key in right_by_key else "missing",
            "only_in_left": [dict(zip(key_fields, key)) for key in only_left],
            "only_in_right": [dict(zip(key_fields, key)) for key in only_right],
        }

    for key in sorted(left_by_key):
        left_row = left_by_key[key]
        right_row = right_by_key[key]
        all_fields = sorted(set(left_row) | set(right_row))
        for field in all_fields:
            if left_row.get(field) != right_row.get(field):
                return {
                    "artifact": label,
                    "sample_id": left_row.get("sample_id") or right_row.get("sample_id") or "|".join(key),
                    "key": dict(zip(key_fields, key)),
                    "field": field,
                    "left": left_row.get(field),
                    "right": right_row.get(field),
                }
    return None


def numeric_equal(left: Any, right: Any) -> bool:
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return abs(float(left) - float(right)) <= 1e-10
    return left == right

