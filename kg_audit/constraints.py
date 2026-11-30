"""Ontology constraint checks for completion candidates."""

from __future__ import annotations

from typing import Any, Mapping

from .graph import ConflictGroup, EdgeKey, MergedEdge
from .ontology import Ontology


def _constraint(
    constraint_id: str,
    kind: str,
    *,
    head: str,
    relation: str,
    tail: str,
    detail: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "constraint_id": constraint_id,
        "kind": kind,
        "entities": {"head": head, "relation": relation, "tail": tail},
        "detail": detail or {},
    }


def evaluate_constraints(
    key: EdgeKey,
    *,
    edges: Mapping[EdgeKey, MergedEdge],
    conflict_groups: list[ConflictGroup],
    ontology: Ontology,
) -> list[dict[str, Any]]:
    violations: list[dict[str, Any]] = []
    relation_def = ontology.relation_definition(key.relation)
    if relation_def is None:
        return violations
    relation = relation_def.name
    already_present = key in edges

    if not already_present:
        for constraint_name, limit in sorted(relation_def.cardinality.items()):
            if constraint_name == "max_per_head":
                matches = [
                    edge
                    for edge in edges
                    if edge.head == key.head and edge.relation == relation
                ]
            elif constraint_name == "max_per_tail":
                matches = [
                    edge
                    for edge in edges
                    if edge.tail == key.tail and edge.relation == relation
                ]
            elif constraint_name == "max_per_pair":
                matches = [
                    edge
                    for edge in edges
                    if edge.head == key.head
                    and edge.tail == key.tail
                    and edge.relation == relation
                ]
            else:
                continue
            if len(matches) >= limit:
                violations.append(
                    _constraint(
                        f"CARD:{relation}:{constraint_name}",
                        "cardinality",
                        head=key.head,
                        relation=relation,
                        tail=key.tail,
                        detail={
                            "limit": limit,
                            "existing_count": len(matches),
                            "existing_edges": [
                                edge.as_dict() for edge in sorted(matches)
                            ],
                        },
                    )
                )

    mutex_relations = ontology.mutex_relations(relation)
    existing_same_pair = [
        edge
        for edge in edges
        if edge.head == key.head
        and edge.tail == key.tail
        and edge.relation != relation
    ]
    for existing in sorted(existing_same_pair):
        if existing.relation not in mutex_relations:
            continue
        left, right = sorted((relation, existing.relation))
        violations.append(
            _constraint(
                f"MUTEX:{left}:{right}",
                "relation_mutex",
                head=key.head,
                relation=relation,
                tail=key.tail,
                detail={"existing_edge": existing.as_dict()},
            )
        )

    parent_relation = ontology.parent_of(relation)
    if parent_relation is not None:
        parent_key = EdgeKey(key.head, parent_relation, key.tail)
        if parent_key not in edges:
            violations.append(
                _constraint(
                    f"HIER:{relation}:{parent_relation}",
                    "relation_hierarchy",
                    head=key.head,
                    relation=relation,
                    tail=key.tail,
                    detail={
                        "required_parent_edge": parent_key.as_dict(),
                        "parent_present": False,
                    },
                )
            )

    if key.head != key.tail:
        reverse_key = EdgeKey(key.tail, relation, key.head)
        if reverse_key in edges:
            violations.append(
                _constraint(
                    f"DIRECTION-REVERSE:{relation}",
                    "direction_conflict",
                    head=key.head,
                    relation=relation,
                    tail=key.tail,
                    detail={"existing_reverse_edge": reverse_key.as_dict()},
                )
            )

    edge = edges.get(key)
    if edge is not None:
        groups_by_id = {group.group_id: group for group in conflict_groups}
        for group_id in sorted(edge.conflict_group_ids):
            group = groups_by_id.get(group_id)
            if group is None:
                continue
            violations.append(
                _constraint(
                    f"CONFLICT-GROUP:{group_id}",
                    "existing_conflict_group",
                    head=key.head,
                    relation=relation,
                    tail=key.tail,
                    detail={
                        "group_kind": group.kind,
                        "group_edges": [item.as_dict() for item in group.edges],
                    },
                )
            )

    unique: dict[str, dict[str, Any]] = {}
    for violation in violations:
        unique.setdefault(violation["constraint_id"], violation)
    return [unique[constraint_id] for constraint_id in sorted(unique)]
