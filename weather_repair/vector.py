"""稀疏版本向量与严格逐分量偏序。"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Mapping

from .constants import (
    RELATION_CONCURRENT,
    RELATION_DOMINATED_BY,
    RELATION_DOMINATES,
    RELATION_EQUAL,
)


class VectorFormatError(ValueError):
    pass


def normalize_vector(raw: Mapping[str, Any] | None) -> dict[str, int]:
    if raw is None:
        return {}
    if not isinstance(raw, Mapping):
        raise VectorFormatError("版本向量必须是对象")
    result: dict[str, int] = {}
    for replica_id, value in raw.items():
        if not isinstance(replica_id, str) or not replica_id:
            raise VectorFormatError("版本向量分量标识必须是非空字符串")
        if isinstance(value, bool) or not isinstance(value, int):
            raise VectorFormatError(f"副本 {replica_id} 的分量必须是整数")
        if value < 0:
            raise VectorFormatError(f"副本 {replica_id} 的分量不得为负数")
        if value:
            result[replica_id] = value
    return result


@dataclass(frozen=True)
class VersionVector:
    components: dict[str, int] = field(default_factory=dict)

    def __post_init__(self) -> None:
        object.__setattr__(self, "components", normalize_vector(self.components))

    @classmethod
    def from_raw(cls, raw: Mapping[str, Any] | None) -> "VersionVector":
        return cls(components=normalize_vector(raw))

    def get(self, replica_id: str) -> int:
        return self.components.get(replica_id, 0)

    def merge(self, *others: "VersionVector") -> "VersionVector":
        merged = dict(self.components)
        for other in others:
            for replica_id, value in other.components.items():
                merged[replica_id] = max(merged.get(replica_id, 0), value)
        return VersionVector(merged)

    def advance(self, replica_id: str, amount: int = 1) -> "VersionVector":
        if amount <= 0:
            raise VectorFormatError("向量推进量必须为正整数")
        result = dict(self.components)
        result[replica_id] = result.get(replica_id, 0) + amount
        return VersionVector(result)

    def as_dict(self) -> dict[str, int]:
        return dict(sorted(self.components.items()))

    def total(self) -> int:
        return sum(self.components.values())

    def __eq__(self, other: object) -> bool:
        return isinstance(other, VersionVector) and self.components == other.components

    def __hash__(self) -> int:
        return hash(tuple(sorted(self.components.items())))


@dataclass(frozen=True)
class ComponentDelta:
    replica_id: str
    left: int
    right: int

    @property
    def delta(self) -> int:
        return self.left - self.right

    def as_dict(self) -> dict[str, Any]:
        return {
            "replica_id": self.replica_id,
            "left": self.left,
            "right": self.right,
            "delta": self.delta,
        }


@dataclass(frozen=True)
class VersionRelation:
    relation: str
    left: VersionVector
    right: VersionVector
    left_greater: tuple[ComponentDelta, ...] = ()
    right_greater: tuple[ComponentDelta, ...] = ()

    @property
    def concurrent(self) -> bool:
        return self.relation == RELATION_CONCURRENT

    @property
    def dominates(self) -> bool:
        return self.relation == RELATION_DOMINATES

    @property
    def equal(self) -> bool:
        return self.relation == RELATION_EQUAL

    def support(self) -> dict[str, Any]:
        return {
            "left_vector": self.left.as_dict(),
            "right_vector": self.right.as_dict(),
            "left_greater_components": [delta.as_dict() for delta in self.left_greater],
            "right_greater_components": [delta.as_dict() for delta in self.right_greater],
            "left_only_total": sum(delta.delta for delta in self.left_greater),
            "right_only_total": sum(-delta.delta for delta in self.right_greater),
        }

    def as_dict(self) -> dict[str, Any]:
        result = {"relation": self.relation}
        result.update(self.support())
        return result


def _component_deltas(
    left: VersionVector, right: VersionVector
) -> tuple[tuple[ComponentDelta, ...], tuple[ComponentDelta, ...]]:
    names = sorted(set(left.components) | set(right.components))
    left_greater: list[ComponentDelta] = []
    right_greater: list[ComponentDelta] = []
    for replica_id in names:
        left_value = left.get(replica_id)
        right_value = right.get(replica_id)
        if left_value > right_value:
            left_greater.append(ComponentDelta(replica_id, left_value, right_value))
        elif right_value > left_value:
            right_greater.append(ComponentDelta(replica_id, left_value, right_value))
    return tuple(left_greater), tuple(right_greater)


def compare_versions(
    left: VersionVector | Mapping[str, Any] | None,
    right: VersionVector | Mapping[str, Any] | None,
) -> VersionRelation:
    """只比较版本向量分量，观测时刻不参与关系判定。"""
    left_vector = left if isinstance(left, VersionVector) else VersionVector.from_raw(left)
    right_vector = (
        right if isinstance(right, VersionVector) else VersionVector.from_raw(right)
    )
    left_greater, right_greater = _component_deltas(left_vector, right_vector)
    if not left_greater and not right_greater:
        relation = RELATION_EQUAL
    elif left_greater and not right_greater:
        relation = RELATION_DOMINATES
    elif right_greater and not left_greater:
        relation = RELATION_DOMINATED_BY
    else:
        relation = RELATION_CONCURRENT
    return VersionRelation(relation, left_vector, right_vector, left_greater, right_greater)


def vector_max(vectors: list[VersionVector]) -> VersionVector:
    merged = VersionVector()
    for vector in vectors:
        merged = merged.merge(vector)
    return merged


def strict_componentwise_gte(
    child: VersionVector | Mapping[str, Any] | None,
    parent: VersionVector | Mapping[str, Any] | None,
) -> bool:
    child_vector = child if isinstance(child, VersionVector) else VersionVector.from_raw(child)
    parent_vector = (
        parent if isinstance(parent, VersionVector) else VersionVector.from_raw(parent)
    )
    return all(child_vector.get(name) >= value for name, value in parent_vector.components.items())
