from __future__ import annotations

from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from .config import Catalog, Exclusion, Relation, _exclusions_from_items, _relations_from_items, load_json


@dataclass(frozen=True)
class HierarchyData:
    version: str
    relations: tuple[Relation, ...]
    exclusions: tuple[Exclusion, ...]
    declared_labels: tuple[str, ...]


@dataclass
class HierarchyValidation:
    ok: bool
    first_violation: dict[str, Any] | None
    violations: list[dict[str, Any]] = field(default_factory=list)

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "business_code": None if self.ok else "E_HIER",
            "first_violation": self.first_violation,
            "violations": self.violations,
        }


@dataclass
class CorrectionResult:
    labels: list[str]
    thresholded_labels: list[str]
    corrections: list[dict[str, Any]]
    violations: list[dict[str, Any]]


def load_hierarchy(path: str | Path) -> HierarchyData:
    data = load_json(path)
    if not isinstance(data, dict):
        raise ValueError("hierarchy constraints must be a JSON object")
    if isinstance(data.get("constraints"), dict):
        data = {**data, **data["constraints"]}
    version = str(data.get("version") or "hierarchy-unknown")
    relations: list[Relation] = []
    for key in (
        "parent_rules",
        "parent_relations",
        "parent_child",
        "parent_child_relations",
        "hierarchy",
        "hierarchy_rules",
    ):
        relations.extend(_relations_from_items(data.get(key, []), "H"))
    exclusions: list[Exclusion] = []
    for key in (
        "exclusion_rules",
        "mutual_exclusions",
        "mutually_exclusive",
        "mutual_exclusion_rules",
        "exclusions",
        "exclusive_labels",
    ):
        exclusions.extend(_exclusions_from_items(data.get(key, []), "X"))
    labels = tuple(str(label).strip() for label in data.get("labels", []) if str(label).strip())
    return HierarchyData(version, tuple(relations), tuple(exclusions), labels)


def _dedupe_relations(relations: list[Relation]) -> list[Relation]:
    result: list[Relation] = []
    seen: set[tuple[str, str]] = set()
    for relation in relations:
        key = relation.parent, relation.child
        if key in seen:
            continue
        seen.add(key)
        result.append(relation)
    return result


def _dedupe_exclusions(exclusions: list[Exclusion]) -> list[Exclusion]:
    result: list[Exclusion] = []
    seen: set[tuple[str, str, str]] = set()
    for exclusion in exclusions:
        key = exclusion.left, exclusion.right, exclusion.rule_id
        if key in seen:
            continue
        seen.add(key)
        result.append(exclusion)
    return result


def merge_hierarchy(catalog: Catalog, hierarchy: HierarchyData) -> HierarchyData:
    relations = _dedupe_relations([*catalog.parent_relations, *hierarchy.relations])
    exclusions = _dedupe_exclusions([*catalog.exclusions, *hierarchy.exclusions])
    declared = tuple(sorted(set(hierarchy.declared_labels) | catalog.known_labels))
    return HierarchyData(hierarchy.version, tuple(relations), tuple(exclusions), declared)


def _cycle_violation(relations: list[Relation]) -> dict[str, Any] | None:
    graph: dict[str, list[tuple[str, str]]] = defaultdict(list)
    for relation in relations:
        graph[relation.child].append((relation.parent, relation.rule_id))
    state: dict[str, int] = defaultdict(int)

    def visit(node: str, path: list[str]) -> tuple[list[str], str] | None:
        state[node] = 1
        for parent, rule_id in graph.get(node, []):
            if state[parent] == 1:
                start = path.index(parent)
                return path[start:] + [parent], rule_id
            if state[parent] == 0:
                found = visit(parent, path + [parent])
                if found:
                    return found
        state[node] = 2
        return None

    nodes = sorted({relation.parent for relation in relations} | {relation.child for relation in relations})
    for node in nodes:
        found = visit(node, [node]) if state[node] == 0 else None
        if found:
            path, rule_id = found
            return {
                "type": "hierarchy_cycle",
                "rule_id": rule_id,
                "path": path,
                "detail": "父级关系成环：" + " -> ".join(path),
            }
    return None


def validate_hierarchy(catalog: Catalog, hierarchy: HierarchyData) -> HierarchyValidation:
    merged = merge_hierarchy(catalog, hierarchy)
    known = catalog.known_labels
    violations: list[dict[str, Any]] = []

    relation_source = list(hierarchy.relations) if hierarchy.relations else list(merged.relations)
    exclusion_source = list(hierarchy.exclusions) if hierarchy.exclusions else list(merged.exclusions)

    for relation in relation_source:
        if relation.child not in known:
            violations.append(
                {
                    "type": "unknown_child",
                    "rule_id": relation.rule_id,
                    "labels": [relation.child, relation.parent],
                    "detail": f"子类 {relation.child!r} 不在种质质量特征对照表中",
                }
            )
        if relation.parent not in known:
            violations.append(
                {
                    "type": "unknown_parent",
                    "rule_id": relation.rule_id,
                    "labels": [relation.child, relation.parent],
                    "detail": f"引用了不存在的父级 {relation.parent!r}",
                }
            )

    for exclusion in exclusion_source:
        for label in (exclusion.left, exclusion.right):
            if label not in known:
                violations.append(
                    {
                        "type": "unknown_exclusion_label",
                        "rule_id": exclusion.rule_id,
                        "labels": [exclusion.left, exclusion.right],
                        "detail": f"互斥规则引用了不存在的标签 {label!r}",
                    }
                )

    cycle = _cycle_violation(relation_source)
    if cycle:
        violations.append(cycle)

    directed = {(item.left, item.right) for item in exclusion_source}
    reported_pairs: set[tuple[str, str]] = set()
    for exclusion in exclusion_source:
        if exclusion.symmetric_declared:
            continue
        reverse = (exclusion.right, exclusion.left)
        pair = tuple(sorted((exclusion.left, exclusion.right)))
        if reverse not in directed and pair not in reported_pairs:
            reported_pairs.add(pair)
            violations.append(
                {
                    "type": "asymmetric_exclusion",
                    "rule_id": exclusion.rule_id,
                    "labels": [exclusion.left, exclusion.right],
                    "detail": f"互斥关系 {exclusion.left!r} -> {exclusion.right!r} 缺少反向声明",
                }
            )

    unique: list[dict[str, Any]] = []
    seen: set[tuple[Any, ...]] = set()
    for violation in violations:
        key = (
            violation.get("type"),
            violation.get("rule_id"),
            tuple(violation.get("labels", [])),
            tuple(violation.get("path", [])),
        )
        if key in seen:
            continue
        seen.add(key)
        unique.append(violation)
    first = unique[0] if unique else None
    return HierarchyValidation(ok=not unique, first_violation=first, violations=unique)


class HierarchyCorrector:
    def __init__(self, catalog: Catalog, hierarchy: HierarchyData) -> None:
        merged = merge_hierarchy(catalog, hierarchy)
        self.version = merged.version
        self.relations = list(merged.relations)
        self.exclusions = list(merged.exclusions)
        self.known_labels = catalog.known_labels
        self.parents_by_child: dict[str, list[Relation]] = defaultdict(list)
        self.children_by_parent: dict[str, list[Relation]] = defaultdict(list)
        for relation in self.relations:
            self.parents_by_child[relation.child].append(relation)
            self.children_by_parent[relation.parent].append(relation)
        self.exclusion_pairs: dict[frozenset[str], list[Exclusion]] = defaultdict(list)
        for exclusion in self.exclusions:
            if exclusion.left == exclusion.right:
                continue
            self.exclusion_pairs[frozenset((exclusion.left, exclusion.right))].append(exclusion)

    @staticmethod
    def _probability(probabilities: dict[str, float], label: str) -> float:
        return float(probabilities.get(label, 0.0))

    def correct(
        self, labels: list[str], probabilities: dict[str, float]
    ) -> CorrectionResult:
        current = set(labels)
        violations: list[dict[str, Any]] = []
        corrections: list[dict[str, Any]] = []

        parent_changed = True
        while parent_changed:
            parent_changed = False
            for child in sorted(current):
                relations = self.parents_by_child.get(child, [])
                missing = [relation for relation in relations if relation.parent not in current]
                if not missing:
                    continue
                for relation in missing:
                    violations.append(
                        {
                            "type": "missing_parent",
                            "rule_id": relation.rule_id,
                            "labels": [child, relation.parent],
                            "detail": f"子类 {child!r} 存在但父类 {relation.parent!r} 缺失",
                            "probabilities": {
                                child: self._probability(probabilities, child),
                                relation.parent: self._probability(probabilities, relation.parent),
                            },
                        }
                    )
                chosen = max(
                    missing,
                    key=lambda relation: (
                        self._probability(probabilities, relation.parent),
                        -self.relations.index(relation),
                    ),
                )
                current.add(chosen.parent)
                parent_changed = True
                corrections.append(
                    {
                        "action": "add_parent",
                        "label": chosen.parent,
                        "because_of": child,
                        "rule_id": chosen.rule_id,
                        "probability": self._probability(probabilities, chosen.parent),
                        "selection": "missing parent with highest probability",
                    }
                )

        for parent in sorted(current):
            relations = self.children_by_parent.get(parent, [])
            if not relations:
                continue
            if any(relation.child in current for relation in relations):
                continue
            first = sorted(relations, key=lambda relation: (relation.rule_id, relation.child))[0]
            violations.append(
                {
                    "type": "missing_child",
                    "rule_id": first.rule_id,
                    "labels": [parent, *sorted(relation.child for relation in relations)],
                    "detail": f"父类 {parent!r} 存在但没有直接子类；子类具体身份不唯一，交由人工复核",
                    "probabilities": {parent: self._probability(probabilities, parent)},
                    "auto_corrected": False,
                }
            )

        changed = True
        while changed:
            changed = False
            for pair, exclusions in sorted(
                self.exclusion_pairs.items(), key=lambda item: sorted(item[0])
            ):
                if not all(label in current for label in pair):
                    continue
                left, right = sorted(pair)
                conflict_rules = sorted(exclusions, key=lambda item: (item.rule_id, item.left, item.right))
                violations.append(
                    {
                        "type": "mutual_exclusion",
                        "rule_id": conflict_rules[0].rule_id,
                        "rule_ids": sorted({item.rule_id for item in conflict_rules}),
                        "labels": [left, right],
                        "detail": f"互斥标签同时存在：{left!r} 与 {right!r}",
                        "probabilities": {
                            left: self._probability(probabilities, left),
                            right: self._probability(probabilities, right),
                        },
                    }
                )
                left_probability = self._probability(probabilities, left)
                right_probability = self._probability(probabilities, right)
                keep, remove = (left, right) if left_probability >= right_probability else (right, left)
                current.remove(remove)
                corrections.append(
                    {
                        "action": "remove_conflict",
                        "label": remove,
                        "because_of": keep,
                        "rule_id": conflict_rules[0].rule_id,
                        "rule_ids": sorted({item.rule_id for item in conflict_rules}),
                        "kept_probability": self._probability(probabilities, keep),
                        "removed_probability": self._probability(probabilities, remove),
                        "selection": "keep mutually exclusive label with higher probability; tie keeps lexical first",
                    }
                )
                changed = True
                break

        unique_violations: list[dict[str, Any]] = []
        seen_violations: set[tuple[Any, ...]] = set()
        for violation in violations:
            key = (
                violation.get("type"),
                violation.get("rule_id"),
                tuple(violation.get("labels", [])),
            )
            if key in seen_violations:
                continue
            seen_violations.add(key)
            unique_violations.append(violation)

        thresholded = sorted(set(labels))
        corrected = sorted(current)
        diff = {
            "added": sorted(current - set(labels)),
            "removed": sorted(set(labels) - current),
        }
        return CorrectionResult(
            labels=corrected,
            thresholded_labels=thresholded,
            corrections=corrections,
            violations=unique_violations,
        )
