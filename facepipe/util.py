"""Small deterministic I/O and numeric helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np


def ensure_finite(value: Any, *, where: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"non-finite value at {where}: {value!r}")
    return result


def clip(value: float, low: float, high: float) -> float:
    return min(max(float(value), float(low)), float(high))


def rounded(value: Any, digits: int = 8) -> Any:
    if isinstance(value, (float, np.floating)):
        result = round(float(value), digits)
        return 0.0 if result == -0.0 else result
    if isinstance(value, np.integer):
        return int(value)
    if isinstance(value, np.ndarray):
        return [rounded(item, digits) for item in value.tolist()]
    if isinstance(value, dict):
        return {str(key): rounded(item, digits) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [rounded(item, digits) for item in value]
    return value


def read_json(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        value = json.load(handle)
    if not isinstance(value, dict):
        raise ValueError(f"{path} must contain a JSON object")
    return value


def _atomic_write_bytes(path: Path, payload: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, path)


def write_json(path: Path, value: Any, *, sort_keys: bool = True) -> None:
    payload = json.dumps(
        rounded(value),
        ensure_ascii=False,
        sort_keys=sort_keys,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8") + b"\n"
    _atomic_write_bytes(path, payload)


def write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def write_bytes(path: Path, payload: bytes) -> None:
    _atomic_write_bytes(path, payload)


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def even_sample_indices(vertex_count: int, sample_count: int) -> list[int]:
    if sample_count <= 0:
        return []
    if sample_count >= vertex_count:
        return list(range(vertex_count))
    return np.linspace(0, vertex_count - 1, sample_count, dtype=np.int64).tolist()


def stratified_sample_indices(
    vertex_regions: list[str],
    sample_count: int,
) -> list[int]:
    """Choose deterministic samples that cover facial control regions first."""
    vertex_count = len(vertex_regions)
    if sample_count <= 0:
        return []
    if sample_count >= vertex_count:
        return list(range(vertex_count))
    preferred_regions = (
        "corner_L",
        "corner_R",
        "lower_lip",
        "chin",
        "cheek_L",
        "cheek_R",
        "brow_L",
        "brow_R",
    )
    regions = np.asarray(vertex_regions, dtype=object)
    per_region = max(1, sample_count // (2 * len(preferred_regions)))
    selected: set[int] = set()
    for region in preferred_regions:
        region_indices = np.flatnonzero(regions == region)
        if region_indices.size == 0:
            continue
        take = min(per_region, len(region_indices))
        if take == len(region_indices):
            selected.update(int(index) for index in region_indices)
        else:
            chosen = np.linspace(0, len(region_indices) - 1, take, dtype=np.int64)
            selected.update(int(region_indices[index]) for index in chosen)
    if len(selected) < sample_count:
        for index in even_sample_indices(vertex_count, sample_count * 2):
            selected.add(index)
            if len(selected) >= sample_count:
                break
    if len(selected) < sample_count:
        for index in range(vertex_count):
            selected.add(index)
            if len(selected) >= sample_count:
                break
    return sorted(selected)[:sample_count]


def percentile(values: Iterable[float], q: float) -> float:
    array = np.asarray(list(values), dtype=np.float64)
    if array.size == 0:
        return 0.0
    return float(np.percentile(array, q))
