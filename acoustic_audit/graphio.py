"""Deterministic JSON I/O and numpy -> JSON conversion."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np


def json_safe(obj: Any) -> Any:
    """Recursively convert numpy scalars/arrays to JSON-native types."""
    if isinstance(obj, np.ndarray):
        return obj.tolist()
    if isinstance(obj, (np.floating,)):
        return float(obj)
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    if isinstance(obj, dict):
        return {str(k): json_safe(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [json_safe(v) for v in obj]
    return obj


def canonical_dumps(obj: Any) -> str:
    """Stable serialization: fixed indentation, insertion order preserved.

    Non-finite floats (NaN/Infinity) are emitted as Python JSON constants so
    that boundary-sample reports remain round-trippable and deterministic.
    """
    return json.dumps(json_safe(obj), ensure_ascii=False, indent=2,
                      allow_nan=True) + "\n"


def dump_json(path: str | Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(canonical_dumps(obj), encoding="utf-8")
    return path


def load_json(path: str | Path) -> Any:
    with Path(path).open("r", encoding="utf-8") as handle:
        return json.load(handle)


def arrays_to_nested(arr: np.ndarray) -> list:
    return np.asarray(arr, dtype=np.float64).tolist()
