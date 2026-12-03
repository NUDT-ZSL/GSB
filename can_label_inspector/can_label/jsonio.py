"""Deterministic JSON serialization and small file helpers."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

FLOAT_ROUND = 3


def to_native(obj: Any) -> Any:
    """Recursively convert numpy scalars/arrays and round floats for stable bytes."""
    if isinstance(obj, dict):
        return {str(k): to_native(v) for k, v in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_native(v) for v in obj]
    if isinstance(obj, np.ndarray):
        return to_native(obj.tolist())
    if isinstance(obj, (np.integer,)):
        return int(obj)
    if isinstance(obj, (np.floating,)):
        return round(float(obj), FLOAT_ROUND)
    if isinstance(obj, float):
        return round(obj, FLOAT_ROUND)
    if isinstance(obj, (np.bool_,)):
        return bool(obj)
    return obj


def dumps_canonical(obj: Any) -> str:
    payload = to_native(obj)
    return json.dumps(
        payload,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"


def write_json(path: str | Path, obj: Any) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = dumps_canonical(obj).encode("utf-8")
    with open(path, "wb") as handle:
        handle.write(data)
    return path


def load_json(path: str | Path) -> Any:
    path = Path(path)
    if not path.is_file():
        from .errors import InputNotFoundError

        raise InputNotFoundError(f"文件不存在: {path}")
    with open(path, "r", encoding="utf-8") as handle:
        try:
            return json.load(handle)
        except json.JSONDecodeError as exc:
            from .errors import InvalidConfigError

            raise InvalidConfigError(f"JSON 解析失败 {path}: {exc}") from exc
