"""确定性序列化与通用辅助函数。"""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any


def to_native(obj: Any) -> Any:
    """把 numpy 标量/数组递归转换为 JSON 原生类型，保证输出可序列化且稳定。"""
    if hasattr(obj, "tolist"):
        return to_native(obj.tolist())
    if isinstance(obj, dict):
        return {str(key): to_native(value) for key, value in obj.items()}
    if isinstance(obj, (list, tuple)):
        return [to_native(value) for value in obj]
    if isinstance(obj, (float,)):
        if math.isnan(obj) or math.isinf(obj):
            return None
        return obj
    return obj


def write_json(path: Path | str, payload: Any, *, indent: int = 2) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = to_native(payload)
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=indent, sort_keys=False)
        handle.write("\n")
    return path


def round6(value: float | None) -> float | None:
    if value is None:
        return None
    value = float(value)
    if math.isnan(value):
        return None
    return round(value, 6)


def direction_of(old: float, new: float, tol: float = 1e-9) -> str:
    delta = new - old
    if abs(delta) <= tol:
        return "unchanged"
    return "increase" if delta > 0 else "decrease"


def stable_key(payload: Any) -> str:
    """生成稳定的去重键（键排序、浮点保留 6 位）。"""
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, default=_key_default)


def _key_default(obj: Any) -> Any:
    if hasattr(obj, "item"):
        return obj.item()
    return str(obj)
