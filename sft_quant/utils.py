"""Deterministic I/O and serialization helpers."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable

import numpy as np


FLOAT_DIGITS = 12


def stable_json_bytes(value: Any) -> bytes:
    return json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    ).encode("utf-8")


def sha256_json(value: Any) -> str:
    return hashlib.sha256(stable_json_bytes(value)).hexdigest()


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def arrays_sha256(arrays: Iterable[np.ndarray]) -> str:
    digest = hashlib.sha256()
    for array in arrays:
        contiguous = np.ascontiguousarray(array, dtype=np.float64)
        digest.update(str(contiguous.shape).encode("ascii"))
        digest.update(contiguous.tobytes(order="C"))
    return digest.hexdigest()


def finite_float(value: float, digits: int = FLOAT_DIGITS) -> float:
    value = float(value)
    if not math.isfinite(value):
        raise ValueError(f"non-finite numeric value: {value!r}")
    rounded = round(value, digits)
    return 0.0 if rounded == 0.0 else rounded


def normalise_json(value: Any) -> Any:
    """Convert NumPy values and round floats for reproducible JSON output."""

    if isinstance(value, np.ndarray):
        return [normalise_json(item) for item in value.tolist()]
    if isinstance(value, np.generic):
        return normalise_json(value.item())
    if isinstance(value, dict):
        return {str(key): normalise_json(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [normalise_json(item) for item in value]
    if isinstance(value, float):
        return finite_float(value)
    if isinstance(value, (int, str, bool)) or value is None:
        return value
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"unsupported JSON value: {type(value)!r}")


def write_json(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        normalise_json(value),
        ensure_ascii=False,
        sort_keys=True,
        indent=2,
        allow_nan=False,
    )
    temporary = path.with_name(f".{path.name}.tmp")
    temporary.write_text(payload + "\n", encoding="utf-8")
    os.replace(temporary, path)


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def l2_norm(arrays: Iterable[np.ndarray]) -> float:
    total = 0.0
    for array in arrays:
        total += float(np.dot(array.ravel(), array.ravel()))
    return math.sqrt(total)


def vector_norm(array: np.ndarray) -> float:
    return float(np.linalg.norm(np.asarray(array, dtype=np.float64).ravel()))


def relative_path(path: Path, root: Path) -> str:
    try:
        return path.resolve().relative_to(root.resolve()).as_posix()
    except ValueError:
        return path.name
