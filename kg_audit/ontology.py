"""Ontology model and structural validation helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from .errors import AuditInputError


@dataclass(frozen=True)
class RelationDef:
    name: str
    domain: tuple[str, ...]
    range: tuple[str, ...]
    cardinality: dict[str, int] = field(default_factory=dict)
    mutex: tuple[str, ...] = ()
    parent_relation: str | None = None
    aliases: tuple[str, ...] = ()
    label: str | None = None

    @property
    def domain_missing(self) -> bool:
        return not self.domain

    @property
    def range_missing(self) -> bool:
        return not self.range


@dataclass(frozen=True)
class EntityDef:
    entity_id: str
    types: tuple[str, ...]
    label: str | None = None


class Ontology:
    def __init__(
        self,
        *,
        name: str,
        version: str,
        entity_types: set[str],
        relations: dict[str, RelationDef],
        entities: dict[str, EntityDef],
        relation_hierarchy: dict[str, str],
        relation_aliases: dict[str, str],
    ) -> None:
        self.name = name
        self.version = version
        self.entity_types = entity_types
        self.relations = relations
        self.entities = entities
        self.relation_hierarchy = relation_hierarchy
        self.relation_aliases = relation_aliases

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "Ontology":
        if not isinstance(payload, dict):
            raise AuditInputError("E1013", "本体根节点必须是 JSON 对象")

        raw_types = payload.get("entity_types", [])
        if not isinstance(raw_types, list) or not all(isinstance(x, str) for x in raw_types):
            raise AuditInputError("E1013", "ontology.entity_types 必须是字符串数组")
        entity_types = set(raw_types)

        raw_relations = payload.get("relations", {})
        if not isinstance(raw_relations, dict):
            raise AuditInputError("E1013", "ontology.relations 必须是对象")

        relations: dict[str, RelationDef] = {}
        relation_aliases: dict[str, str] = {}
        for name, raw in raw_relations.items():
            if not isinstance(name, str) or not isinstance(raw, dict):
                raise AuditInputError("E1013", "关系定义必须是 名称->对象 结构")
            domain_raw = raw.get("domain", [])
            range_raw = raw.get("range", [])
            if not isinstance(domain_raw, (list, tuple)) or not all(
                isinstance(x, str) for x in domain_raw
            ):
                raise AuditInputError("E1013", f"关系 {name} 的 domain 必须是字符串数组")
            if not isinstance(range_raw, (list, tuple)) or not all(
                isinstance(x, str) for x in range_raw
            ):
                raise AuditInputError("E1013", f"关系 {name} 的 range 必须是字符串数组")

            cardinality_raw = raw.get("cardinality", {})
            if isinstance(cardinality_raw, int) and not isinstance(cardinality_raw, bool):
                cardinality = {"max_per_head": cardinality_raw}
            elif isinstance(cardinality_raw, dict):
                cardinality = {}
                for key, value in cardinality_raw.items():
                    if key not in {"max_per_head", "max_per_tail", "max_per_pair"}:
                        continue
                    if not isinstance(value, int) or isinstance(value, bool) or value < 0:
                        raise AuditInputError(
                            "E1013", f"关系 {name} 的基数约束 {key} 必须是非负整数"
                        )
                    cardinality[key] = value
            else:
                raise AuditInputError("E1013", f"关系 {name} 的 cardinality 不合法")

            mutex_raw = raw.get("mutex", [])
            aliases_raw = raw.get("aliases", [])
            if not isinstance(mutex_raw, (list, tuple)) or not all(
                isinstance(x, str) for x in mutex_raw
            ):
                raise AuditInputError("E1013", f"关系 {name} 的 mutex 必须是字符串数组")
            if not isinstance(aliases_raw, (list, tuple)) or not all(
                isinstance(x, str) for x in aliases_raw
            ):
                raise AuditInputError("E1013", f"关系 {name} 的 aliases 必须是字符串数组")

            parent = raw.get("parent_relation")
            if parent is not None and not isinstance(parent, str):
                raise AuditInputError("E1013", f"关系 {name} 的 parent_relation 必须是字符串")

            relations[name] = RelationDef(
                name=name,
                domain=tuple(domain_raw),
                range=tuple(range_raw),
                cardinality=cardinality,
                mutex=tuple(mutex_raw),
                parent_relation=parent,
                aliases=tuple(aliases_raw),
                label=raw.get("label"),
            )
            for alias in aliases_raw:
                if alias in relation_aliases or alias in raw_relations:
                    raise AuditInputError("E1013", f"关系别名 {alias} 重复")
                relation_aliases[alias] = name

        entities: dict[str, EntityDef] = {}
        raw_entities = payload.get("entities", {})
        if not isinstance(raw_entities, dict):
            raise AuditInputError("E1013", "ontology.entities 必须是对象")
        for entity_id, raw in raw_entities.items():
            if not isinstance(entity_id, str):
                raise AuditInputError("E1013", "实体标识必须是字符串")
            if isinstance(raw, str):
                raw = {"types": [raw]}
            if not isinstance(raw, dict):
                raise AuditInputError("E1013", f"实体 {entity_id} 的定义必须是对象")
            types_raw = raw.get("types", raw.get("type", []))
            if isinstance(types_raw, str):
                types_raw = [types_raw]
            if not isinstance(types_raw, list) or not all(
                isinstance(x, str) for x in types_raw
            ):
                raise AuditInputError("E1013", f"实体 {entity_id} 的 types 不合法")
            for entity_type in types_raw:
                if entity_type not in entity_types:
                    raise AuditInputError(
                        "E1013",
                        f"实体 {entity_id} 引用了未声明类型 {entity_type}",
                    )
            entities[entity_id] = EntityDef(
                entity_id=entity_id,
                types=tuple(sorted(set(types_raw))),
                label=raw.get("label"),
            )

        relation_hierarchy: dict[str, str] = {}
        raw_hierarchy = payload.get("relation_hierarchy", {})
        if not isinstance(raw_hierarchy, dict):
            raise AuditInputError("E1013", "ontology.relation_hierarchy 必须是对象")
        for child, parent in raw_hierarchy.items():
            if isinstance(parent, dict):
                parent = parent.get("parent")
            if not isinstance(child, str) or not isinstance(parent, str):
                raise AuditInputError("E1013", "层级关系必须为 子关系->父关系")
            relation_hierarchy[relation_aliases.get(child, child)] = (
                relation_aliases.get(parent, parent)
            )

        for relation in relations.values():
            for relation_type in relation.domain + relation.range:
                if relation_type not in entity_types:
                    raise AuditInputError(
                        "E1013",
                        f"关系 {relation.name} 引用了未声明实体类型 {relation_type}",
                    )
            if relation.parent_relation is not None:
                relation_hierarchy[relation.name] = relation_aliases.get(
                    relation.parent_relation, relation.parent_relation
                )

        return cls(
            name=str(payload.get("name", "unnamed_ontology")),
            version=str(payload.get("version", "0")),
            entity_types=entity_types,
            relations=relations,
            entities=entities,
            relation_hierarchy=relation_hierarchy,
            relation_aliases=relation_aliases,
        )

    def canonical_relation(self, relation: str) -> str:
        return self.relation_aliases.get(relation, relation)

    def relation_definition(self, relation: str) -> RelationDef | None:
        return self.relations.get(self.canonical_relation(relation))

    def parent_of(self, relation: str) -> str | None:
        canonical = self.canonical_relation(relation)
        parent = self.relation_hierarchy.get(canonical)
        return self.canonical_relation(parent) if parent is not None else None

    def mutex_relations(self, relation: str) -> set[str]:
        canonical = self.canonical_relation(relation)
        own = self.relations.get(canonical)
        result = (
            {self.canonical_relation(item) for item in own.mutex}
            if own
            else set()
        )
        for name, definition in self.relations.items():
            if canonical in {
                self.canonical_relation(item) for item in definition.mutex
            }:
                result.add(name)
        result.discard(canonical)
        return result

    def types_for(self, entity_id: str) -> tuple[str, ...]:
        entity = self.entities.get(entity_id)
        return entity.types if entity else ()

    def relation_allowed_types(self, relation: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
        definition = self.relation_definition(relation)
        if definition is None:
            return (), ()
        return definition.domain, definition.range
