"""版本向量标准化与偏序运算。"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

VersionVector = dict[str, int]

RELATION_SUCCESSOR = "causal_successor"
RELATION_PREDECESSOR = "causal_predecessor"
RELATION_CONCURRENT = "concurrent"
RELATION_EQUAL = "equal"

RELATION_LABELS = {
    RELATION_SUCCESSOR: "因果后继",
    RELATION_PREDECESSOR: "因果前驱",
    RELATION_CONCURRENT: "并发",
    RELATION_EQUAL: "相等",
}


def normalize_version_vector(
    raw: Any,
    *,
    context: str = "version_vector",
    error_type: type[Exception] | None = None,
) -> VersionVector:
    """把外部版本向量转换为 ``{站点编号: 非负整数}``。"""
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        if error_type is not None:
            raise error_type(f"{context} 必须是对象", details={"value": raw})
        raise ValueError(f"{context} 必须是对象")

    normalized: VersionVector = {}
    for site_id, counter in raw.items():
        if not isinstance(site_id, str) or not site_id.strip():
            if error_type is not None:
                raise error_type(
                    f"{context} 包含空站点编号", details={"site_id": site_id}
                )
            raise ValueError(f"{context} 包含空站点编号")
        if isinstance(counter, bool) or not isinstance(counter, int) or counter < 0:
            if error_type is not None:
                raise error_type(
                    f"{context} 中 {site_id} 的计数必须是非负整数",
                    details={"site_id": site_id, "counter": counter},
                )
            raise ValueError(f"{context}[{site_id}] 必须是非负整数")
        normalized[site_id.strip()] = counter
    return normalized


def vector_get(vector: VersionVector, site_id: str) -> int:
    return int(vector.get(site_id, 0))


def dominates(left: VersionVector, right: VersionVector) -> bool:
    """``left`` 的每个分量都不小于 ``right``。"""
    return all(
        vector_get(left, site_id) >= vector_get(right, site_id)
        for site_id in set(left) | set(right)
    )


def strictly_dominates(left: VersionVector, right: VersionVector) -> bool:
    """``left >= right`` 且至少一个分量严格更大。"""
    if not dominates(left, right):
        return False
    return any(
        vector_get(left, site_id) > vector_get(right, site_id)
        for site_id in set(left) | set(right)
    )


def compare_vectors(left: VersionVector, right: VersionVector) -> str:
    """返回两个版本向量的偏序关系。

    ``left`` 是待判定更新，``right`` 是当前已合并状态。
    """
    left_strict = strictly_dominates(left, right)
    right_strict = strictly_dominates(right, left)
    if left_strict and not right_strict:
        return RELATION_SUCCESSOR
    if right_strict and not left_strict:
        return RELATION_PREDECESSOR
    if not left_strict and not right_strict:
        return RELATION_EQUAL if left == right else RELATION_CONCURRENT
    return RELATION_CONCURRENT


def merge_vectors(*vectors: VersionVector) -> VersionVector:
    """逐分量取最大值，形成可交换的合并版本向量。"""
    merged: VersionVector = {}
    for vector in vectors:
        for site_id, counter in vector.items():
            merged[site_id] = max(merged.get(site_id, 0), counter)
    return dict(sorted(merged.items()))


def canonical_vector(vector: VersionVector) -> dict[str, int]:
    return {key: int(vector[key]) for key in sorted(vector)}
