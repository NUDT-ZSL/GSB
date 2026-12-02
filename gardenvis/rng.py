"""确定性随机流与内容版本哈希。

所有场景随机数都来自 ``numpy.random.Generator`` 且按固定顺序抽取；
版本标识使用 SHA-256 对规范字节序列求值，保证跨进程、跨运行可复现。
"""
from __future__ import annotations

import hashlib
import json
from typing import Any, Iterable

import numpy as np


def fnv1a_32(text: str, seed: int = 0x811C9DC5) -> int:
    """FNV-1a 32 位字符串哈希，用于从主种子派生分层子种子。"""
    h = seed & 0xFFFFFFFF
    for ch in text.encode("utf-8"):
        h ^= ch
        h = (h * 0x01000193) & 0xFFFFFFFF
    return h


def derive_seed(master_seed: int, *parts: Any) -> int:
    """把主种子与用途标签混合成一个 32 位无符号子种子。"""
    tag = "|".join(str(p) for p in parts)
    return fnv1a_32(f"{master_seed}::{tag}")


def make_rng(master_seed: int, *parts: Any) -> np.random.Generator:
    """为某个生成层创建独立、确定的 ``np.random.Generator``。"""
    return np.random.default_rng(derive_seed(master_seed, *parts))


def canonical_json(obj: Any) -> bytes:
    """排序键、无空白的规范 JSON 字节（浮点按 repr 精确序列化）。"""
    return json.dumps(
        obj, ensure_ascii=False, sort_keys=True, separators=(",", ":"),
        default=_json_default,
    ).encode("utf-8")


def _json_default(o: Any) -> Any:
    if isinstance(o, np.ndarray):
        return {"__ndarray__": o.dtype.str, "data": o.tobytes().hex()}
    if isinstance(o, (np.integer,)):
        return int(o)
    if isinstance(o, (np.floating,)):
        return float(o)
    raise TypeError(f"不可序列化的类型: {type(o)!r}")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def hash_arrays(arrays: Iterable[np.ndarray], labels: Iterable[str] | None = None) -> str:
    """对若干数组的原始字节与形状求 SHA-256。"""
    h = hashlib.sha256()
    if labels is None:
        labels = (f"a{i}" for i in range(len(arrays)))
    for label, arr in zip(labels, arrays):
        a = np.ascontiguousarray(arr)
        h.update(str(label).encode("utf-8"))
        h.update(str(a.shape).encode("ascii"))
        h.update(str(a.dtype.str).encode("ascii"))
        h.update(a.tobytes())
    return h.hexdigest()[:16]


def hash_json(obj: Any) -> str:
    return sha256_bytes(canonical_json(obj))[:16]


def stable_int_ids(values: Iterable[str]) -> dict[str, int]:
    """把字符串标识映射为稳定的连续整数 id（按字典序）。"""
    return {name: i for i, name in enumerate(sorted(set(values)))}
