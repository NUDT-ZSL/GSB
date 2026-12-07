"""Small shared utilities for deterministic reports."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import numpy as np


EMBEDDING_DTYPE_NAMES = {"float16", "float32", "float64"}
ROUNDING_MODE = "round_to_nearest_even"


class InputError(ValueError):
    """Raised when an input cannot be interpreted safely."""


def dtype_from_name(name: str) -> np.dtype:
    if name not in EMBEDDING_DTYPE_NAMES:
        raise InputError(f"unsupported dtype: {name!r}")
    return np.dtype(name)


def json_write(path: Path, value: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="\n") as stream:
        json.dump(
            value,
            stream,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        stream.write("\n")


def json_read(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as stream:
        return json.load(stream)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def canonical_json_sha256(value: Any) -> str:
    payload = json.dumps(
        value,
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def as_float(value: Any) -> float:
    number = float(value)
    if not np.isfinite(number):
        raise InputError(f"non-finite number is not allowed: {number!r}")
    return number
