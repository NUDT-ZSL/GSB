"""Knowledge graph loading, canonical merging and conflict grouping."""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .errors import ErrorCollector
from .io_utils import read_records
from .ontology import EntityDef, Ontology


@dataclass(frozen=True, order=True)
class EdgeKey:
    head: str
    relation: str
    tail: str

    def as_dict(self) -> dict[str, str]:
        return {"head": self.head, "relation": self.relation, "tail": self.tail}

    def display(self) -> str:
        return f"({self.head}, {self.relation}, {self.tail})"


@dataclass(frozen=True)
class SourceEvidence:
    doc_id: str
    confidence: float

    def to_dict(self) -> dict[str, Any]:
        return {"doc_id": self.doc_id, "confidence": self.confidence}


@dataclass
class MergedEdge:
    key: EdgeKey
    sources: dict[str, SourceEvidence] = field(default_factory=dict)
    conflict_group_ids: set[str] = field(default_factory=set)

    @property
    def confidence(self) -> float:
        return max((source.confidence for source in self.sources.values()), default=0.0)

    def to_dict(self) -> dict[str, Any]:
        return {
            "head": self.key.head,
            "relation": self.key.relation,
            "tail": self.key.tail,
            "confidence": self.confidence,
            "sources": [
                self.sources[doc_id].to_dict() for doc_id in sorted(self.sources)
            ],
            "conflict_group_ids": sorted(self.conflict_group_ids),
        }


@dataclass
class ConflictGroup:
    group_id: str
    kind: str
    edges: tuple[EdgeKey, ...]
    detail: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "kind": self.kind,
            "edges": [edge.as_dict() for edge in self.edges],
            "detail": self.detail,
        }


def _as_sources(record: dict[str, Any], index: int, record_type: str, errors: ErrorCollector) -> list[SourceEvidence]:
    raw_sources: list[Any] = []
    raw_sources_value = record.get("sources")
    if isinstance(raw_sources_value, list):
        raw_sources.extend(raw_sources_value)
    elif isinstance(raw_sources_value, dict):
        raw_sources.append(raw_sources_value)
    elif raw_sources_value is not None:
        errors.add(
            "E1006",
            f"{record_type} 第 {index} 条 sources 必须是数组或对象",
            record_type,
            record_index=index,
            field_name="sources",
            record=record,
        )
    if "source_doc" in record:
        raw_sources.append(
            {
                "doc_id": record.get("source_doc"),
                "confidence": record.get("confidence"),
            }
        )
    elif "doc_id" in record:
        raw_sources.append(
            {
                "doc_id": record.get("doc_id"),
                "confidence": record.get("confidence"),
            }
        )

    collected: list[SourceEvidence] = []
    for raw in raw_sources:
        if isinstance(raw, str):
            doc_id = raw
            confidence = record.get("confidence")
        elif isinstance(raw, dict):
            doc_id = raw.get("doc_id", raw.get("source_doc"))
            confidence = raw.get("confidence", record.get("confidence"))
        else:
            errors.add(
                "E1006",
                f"{record_type} 第 {index} 条来源证据结构不合法",
                record_type,
                record_index=index,
                field_name="sources",
                record=record,
            )
            continue
        if not isinstance(doc_id, str) or not doc_id.strip():
            errors.add(
                "E1005",
                f"{record_type} 第 {index} 条缺少来源文档标识",
                record_type,
                record_index=index,
                field_name="source_doc",
                record=record,
            )
            continue
        if not isinstance(confidence, (int, float)) or isinstance(confidence, bool) or not math.isfinite(float(confidence)):
            errors.add(
                "E1003",
                f"{record_type} 第 {index} 条置信度不是有限数值",
                record_type,
                record_index=index,
                field_name="confidence",
                record=record,
            )
            continue
        confidence_value = float(confidence)
        if confidence_value < 0.0 or confidence_value > 1.0:
            errors.add(
                "E1003",
                f"{record_type} 第 {index} 条置信度 {confidence_value} 超出 [0,1]",
                record_type,
                record_index=index,
                field_name="confidence",
                record=record,
            )
            continue
        collected.append(SourceEvidence(doc_id=doc_id.strip(), confidence=confidence_value))
    return collected


def _extract_types(raw: Any, *, field_name: str, entity_id: str, index: int, record_type: str, errors: ErrorCollector) -> tuple[str, ...]:
    if raw is None:
        return ()
    if isinstance(raw, str):
        values = [raw]
    elif isinstance(raw, list) and all(isinstance(item, str) for item in raw):
        values = list(raw)
    else:
        errors.add(
            "E1012",
            f"{record_type} 第 {index} 条的 {field_name} 必须是字符串或字符串数组",
            record_type,
            record_index=index,
            field_name=field_name,
            detail={"entity_id": entity_id},
        )
        return ()
    return tuple(sorted(set(values)))


def validate_record_structure(
    record: Any,
    *,
    record_type: str,
    index: int,
    errors: ErrorCollector,
) -> EdgeKey | None:
    if not isinstance(record, dict):
        errors.add(
            "E1012",
            f"{record_type} 第 {index} 条必须是 JSON 对象",
            record_type,
            record_index=index,
            record=record,
        )
        return None
    missing = [
        field
        for field in ("head", "relation", "tail")
        if not isinstance(record.get(field), str) or not record[field].strip()
    ]
    if missing:
        errors.add(
            "E1006",
            f"{record_type} 第 {index} 条缺少必填字段: {', '.join(missing)}",
            record_type,
            record_index=index,
            field_name=missing[0],
            record=record,
        )
        return None
    return EdgeKey(
        head=record["head"].strip(),
        relation=record["relation"].strip(),
        tail=record["tail"].strip(),
    )


def _validate_entity_types(
    ontology: Ontology,
    *,
    entity_id: str,
    types: Iterable[str],
    record_type: str,
    index: int,
    field_name: str,
    record: Any,
    errors: ErrorCollector,
) -> bool:
    valid = True
    for entity_type in types:
        if entity_type not in ontology.entity_types:
            errors.add(
                "E1001",
                f"实体 {entity_id} 的类型 {entity_type} 未在本体声明",
                record_type,
                record_index=index,
                field_name=field_name,
                record=record,
                detail={"entity_id": entity_id, "entity_type": entity_type},
            )
            valid = False
    return valid


def load_graph(
    paths: list[str],
    ontology: Ontology,
    errors: ErrorCollector,
    initial_entities: Mapping[str, EntityDef] | None = None,
) -> tuple[dict[EdgeKey, MergedEdge], dict[str, EntityDef], list[ConflictGroup]]:
    entities: dict[str, EntityDef] = dict(initial_entities or ontology.entities)
    edges: dict[EdgeKey, MergedEdge] = {}
    for path in paths:
        records = read_records(
            path,
            record_type="triple",
            preferred_key="triples",
            errors=errors,
        )
        for index, record in records:
            key = validate_record_structure(
                record, record_type="triple", index=index, errors=errors
            )
            if key is None:
                continue
            assert isinstance(record, dict)
            canonical_relation = ontology.canonical_relation(key.relation)
            relation_def = ontology.relations.get(canonical_relation)
            if relation_def is None:
                errors.add(
                    "E1007",
                    f"关系 {key.relation} 未在本体声明",
                    "triple",
                    record_index=index,
                    field_name="relation",
                    record=record,
                    detail={"relation": key.relation, "path": path},
                )
                continue
            if relation_def.domain_missing:
                errors.add(
                    "E1002",
                    f"关系 {canonical_relation} 缺少定义域，无法校验或训练",
                    "triple",
                    record_index=index,
                    field_name="relation",
                    record=record,
                    detail={"relation": canonical_relation, "path": path},
                )
                continue
            if relation_def.range_missing:
                errors.add(
                    "E1009",
                    f"关系 {canonical_relation} 缺少值域，无法校验或训练",
                    "triple",
                    record_index=index,
                    field_name="relation",
                    record=record,
                    detail={"relation": canonical_relation, "path": path},
                )
                continue

            inferred_types: dict[str, tuple[str, ...]] = {}
            declared_type_invalid = False
            for side, type_field in (("head", "head_type"), ("tail", "tail_type")):
                entity_id = getattr(key, side)
                error_count_before_type = len(errors.items)
                declared_types = _extract_types(
                    record.get(type_field),
                    field_name=type_field,
                    entity_id=entity_id,
                    index=index,
                    record_type="triple",
                    errors=errors,
                )
                if len(errors.items) > error_count_before_type:
                    declared_type_invalid = True
                    continue
                if declared_types:
                    if not _validate_entity_types(
                        ontology,
                        entity_id=entity_id,
                        types=declared_types,
                        record_type="triple",
                        index=index,
                        field_name=type_field,
                        record=record,
                        errors=errors,
                    ):
                        declared_type_invalid = True
                        continue
                    inferred_types[side] = declared_types
                elif entity_id in entities:
                    inferred_types[side] = entities[entity_id].types

            if "head" not in inferred_types or "tail" not in inferred_types:
                if not declared_type_invalid:
                    errors.add(
                        "E1010",
                        f"三元组 {key.display()} 的实体类型未知，需在本体实体表中声明",
                        "triple",
                        record_index=index,
                        record=record,
                        detail={"path": path},
                    )
                continue

            if not set(inferred_types["head"]).intersection(relation_def.domain):
                errors.add(
                    "E1008",
                    f"头实体 {key.head} 的类型 {sorted(inferred_types['head'])} 不满足关系 {canonical_relation} 定义域",
                    "triple",
                    record_index=index,
                    record=record,
                    detail={"relation": canonical_relation, "path": path},
                )
                continue
            if not set(inferred_types["tail"]).intersection(relation_def.range):
                errors.add(
                    "E1008",
                    f"尾实体 {key.tail} 的类型 {sorted(inferred_types['tail'])} 不满足关系 {canonical_relation} 值域",
                    "triple",
                    record_index=index,
                    record=record,
                    detail={"relation": canonical_relation, "path": path},
                )
                continue

            error_count_before_sources = len(errors.items)
            sources = _as_sources(record, index, "triple", errors)
            if not sources:
                if len(errors.items) == error_count_before_sources:
                    errors.add(
                        "E1005",
                        f"三元组 {key.display()} 缺少来源证据，不能作为训练正例",
                        "triple",
                        record_index=index,
                        record=record,
                        detail={"path": path},
                    )
                continue

            canonical_key = EdgeKey(key.head, canonical_relation, key.tail)
            existing = edges.get(canonical_key)
            if existing is None:
                existing = MergedEdge(key=canonical_key)
                edges[canonical_key] = existing
            for source in sources:
                previous = existing.sources.get(source.doc_id)
                if previous is None or source.confidence > previous.confidence:
                    existing.sources[source.doc_id] = source

            for side, types in inferred_types.items():
                entity_id = getattr(canonical_key, side)
                current = entities.get(entity_id)
                merged_types = tuple(sorted(set((current.types if current else ())).union(types)))
                label = current.label if current else None
                entities[entity_id] = EntityDef(entity_id=entity_id, types=merged_types, label=label)

    conflict_groups = _detect_conflicts(edges, ontology)
    return edges, entities, conflict_groups


def _detect_conflicts(
    edges: dict[EdgeKey, MergedEdge], ontology: Ontology
) -> list[ConflictGroup]:
    groups: list[ConflictGroup] = []

    direction_buckets: dict[tuple[str, str, str], list[EdgeKey]] = {}
    for key in edges:
        left, right = sorted((key.head, key.tail))
        direction_buckets.setdefault((left, key.relation, right), []).append(key)
    direction_index = 1
    for bucket in sorted(direction_buckets):
        keys = sorted(direction_buckets[bucket])
        if len({(key.head, key.tail) for key in keys}) > 1:
            group = ConflictGroup(
                group_id=f"CG-DIR-{direction_index:04d}",
                kind="direction_conflict",
                edges=tuple(keys),
                detail={"relation": bucket[1], "entities": [bucket[0], bucket[2]]},
            )
            groups.append(group)
            for key in keys:
                edges[key].conflict_group_ids.add(group.group_id)
            direction_index += 1

    pair_buckets: dict[tuple[str, str], list[EdgeKey]] = {}
    for key in edges:
        pair_buckets.setdefault((key.head, key.tail), []).append(key)
    mutex_index = 1
    for pair, keys in sorted(pair_buckets.items()):
        relation_to_keys: dict[str, list[EdgeKey]] = {}
        for key in sorted(keys):
            relation_to_keys.setdefault(key.relation, []).append(key)
        relations = sorted(relation_to_keys)
        for left_index, left in enumerate(relations):
            left_mutex = ontology.mutex_relations(left)
            for right in relations[left_index + 1 :]:
                if right not in left_mutex and left not in ontology.mutex_relations(right):
                    continue
                group_edges = tuple(
                    sorted(relation_to_keys[left] + relation_to_keys[right])
                )
                group = ConflictGroup(
                    group_id=f"CG-MUTEX-{mutex_index:04d}",
                    kind="relation_mutex_conflict",
                    edges=group_edges,
                    detail={
                        "entities": [pair[0], pair[1]],
                        "relations": [left, right],
                    },
                )
                groups.append(group)
                for key in group_edges:
                    edges[key].conflict_group_ids.add(group.group_id)
                mutex_index += 1
    return groups


def add_edges(
    base_edges: dict[EdgeKey, MergedEdge],
    base_entities: Mapping[str, EntityDef],
    paths: list[str],
    ontology: Ontology,
    errors: ErrorCollector,
) -> tuple[
    dict[EdgeKey, MergedEdge],
    dict[str, EntityDef],
    list[ConflictGroup],
    set[str],
    int,
]:
    """Merge a new evidence batch into a copy of the graph."""

    new_edges, new_entities, _ = load_graph(
        paths, ontology, errors, initial_entities=base_entities
    )
    merged: dict[EdgeKey, MergedEdge] = {}
    for key, edge in base_edges.items():
        merged[key] = MergedEdge(
            key=key,
            sources=dict(edge.sources),
            conflict_group_ids=set(),
        )
    affected: set[str] = set()
    for key, edge in new_edges.items():
        affected.update((key.head, key.tail))
        target = merged.get(key)
        if target is None:
            target = MergedEdge(key=key)
            merged[key] = target
        for doc_id, source in edge.sources.items():
            previous = target.sources.get(doc_id)
            if previous is None or source.confidence > previous.confidence:
                target.sources[doc_id] = source

    entities = dict(base_entities)
    for entity_id, definition in new_entities.items():
        current = entities.get(entity_id)
        types = tuple(sorted(set((current.types if current else ())).union(definition.types)))
        entities[entity_id] = EntityDef(
            entity_id=entity_id,
            types=types,
            label=definition.label or (current.label if current else None),
        )
    conflict_groups = _detect_conflicts(merged, ontology)
    return merged, entities, conflict_groups, affected, len(new_edges)


def edge_truth_set(edges: dict[EdgeKey, MergedEdge]) -> set[EdgeKey]:
    return set(edges)
