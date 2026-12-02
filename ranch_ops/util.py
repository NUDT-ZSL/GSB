"""Small deterministic helpers used by the generator and analyzer."""

from __future__ import annotations

import hashlib
import json
import math
import os
import tempfile
from pathlib import Path
from typing import Any, Iterable


def stable_json(value: Any) -> str:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )


def json_array(values: Iterable[Any]) -> str:
    return stable_json(list(values))


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def nearest_rank(values: Iterable[float], percentile: float) -> float | None:
    """Nearest-rank quantile with no interpolation.

    ``percentile`` is in the range [0, 100]. The result is rounded to three
    decimals at the boundary so floating point summation order cannot leak
    into the snapshot.
    """
    ordered = sorted(float(value) for value in values)
    if not ordered:
        return None
    if percentile <= 0:
        return round(ordered[0], 3)
    index = max(0, math.ceil(percentile / 100.0 * len(ordered)) - 1)
    return round(ordered[min(index, len(ordered) - 1)], 3)


def rounded(value: float | None, digits: int = 3) -> float | None:
    if value is None:
        return None
    return round(float(value), digits)


def clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def sample_ids_for_rows(rows: Iterable[dict[str, Any]]) -> list[str]:
    return sorted(str(row["sample_id"]) for row in rows)


def atomic_write_bytes(path: str | Path, data: bytes) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except FileNotFoundError:
            pass
        raise


def atomic_write_text(path: str | Path, text: str) -> None:
    atomic_write_bytes(path, text.encode("utf-8"))


def jsonl_bytes(rows: Iterable[dict[str, Any]]) -> bytes:
    return b"".join((stable_json(row) + "\n").encode("utf-8") for row in rows)
