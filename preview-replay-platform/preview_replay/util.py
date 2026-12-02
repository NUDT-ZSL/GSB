"""通用纯函数工具：确定性序列化、哈希、分位数。"""

from __future__ import annotations

import hashlib
import json
import math
from typing import Any


def canonical_json(obj: Any) -> str:
    """键排序、无空白差异的规范 JSON 字符串，用于指纹与配置指纹。"""
    return json.dumps(obj, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def sha256_text(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def short_fingerprint(obj: Any, length: int = 16) -> str:
    return sha256_text(canonical_json(obj))[:length]


def percentile(sorted_values: list[float], p: float) -> float | None:
    """最近秩分位数（sorted_values 需已升序）；空列表返回 None。"""
    if not sorted_values:
        return None
    if p <= 0:
        return sorted_values[0]
    if p >= 1:
        return sorted_values[-1]
    index = min(len(sorted_values) - 1, max(0, math.ceil(p * len(sorted_values)) - 1))
    return sorted_values[index]


def round_int(value: float) -> int:
    return int(round(value))
