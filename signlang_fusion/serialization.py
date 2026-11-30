"""Canonical JSON helpers for byte-stable reports."""

from __future__ import annotations

import hashlib
import json
import math
import os
from pathlib import Path
from typing import Any

import numpy as np


def _clean_float(value: float, digits: int = 12) -> float:
    if not math.isfinite(value):
        raise ValueError(f"report contains a non-finite float: {value!r}")
    rounded = round(float(value), digits)
    if rounded == 0.0:
        return 0.0
    return rounded


def canonicalize(value: Any, *, digits: int = 12) -> Any:
    if isinstance(value, dict):
        return {
            str(key): canonicalize(item, digits=digits)
            for key, item in sorted(value.items(), key=lambda pair: str(pair[0]))
        }
    if isinstance(value, (list, tuple)):
        return [canonicalize(item, digits=digits) for item in value]
    if isinstance(value, np.ndarray):
        return canonicalize(value.tolist(), digits=digits)
    if isinstance(value, np.generic):
        return canonicalize(value.item(), digits=digits)
    if isinstance(value, bool) or value is None or isinstance(value, str):
        return value
    if isinstance(value, int):
        return int(value)
    if isinstance(value, float):
        return _clean_float(value, digits=digits)
    return value


def canonical_json_bytes(value: Any, *, digits: int = 12) -> bytes:
    payload = canonicalize(value, digits=digits)
    text = json.dumps(
        payload,
        ensure_ascii=False,
        indent=2,
        sort_keys=True,
        allow_nan=False,
        separators=(",", ": "),
    )
    return (text + "\n").encode("utf-8")


def write_bytes_atomic(path: str | Path, payload: bytes) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    temporary = destination.with_name(destination.name + ".tmp")
    temporary.write_bytes(payload)
    os.replace(temporary, destination)


def write_json_atomic(path: str | Path, value: Any, *, digits: int = 12) -> None:
    write_bytes_atomic(path, canonical_json_bytes(value, digits=digits))


def sha256_bytes(payload: bytes) -> str:
    return hashlib.sha256(payload).hexdigest()


def sha256_json(value: Any, *, digits: int = 12) -> str:
    return sha256_bytes(canonical_json_bytes(value, digits=digits))


def sha256_arrays(arrays: dict[str, np.ndarray]) -> str:
    digest = hashlib.sha256()
    for name in sorted(arrays):
        array = np.ascontiguousarray(arrays[name])
        header = f"{name}|{array.dtype.str}|{array.shape}|".encode("utf-8")
        digest.update(header)
        digest.update(array.tobytes(order="C"))
    return digest.hexdigest()
