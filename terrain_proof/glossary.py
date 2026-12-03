"""地形类型与地物关系术语表的加载、校验与查询。"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path


class GlossaryError(Exception):
    """术语表缺失或格式不符时抛出，由上层捕获并记录，不中断整体审校。"""


@dataclass(frozen=True)
class RelationSpec:
    relation: str
    pos: str
    direction: str
    requires_object: bool
    aliases: tuple[str, ...]

    @property
    def surface_forms(self) -> tuple[str, ...]:
        return (self.relation, *self.aliases)


@dataclass
class Glossary:
    terrain_terms: set[str]
    relations: dict[str, RelationSpec]
    surface_to_relation: dict[str, RelationSpec]
    canonical_facts: set[tuple[str, str, str]]
    raw: dict = field(default_factory=dict)

    def is_terrain(self, form: str) -> bool:
        return form in self.terrain_terms

    def lookup_relation(self, form: str) -> RelationSpec | None:
        return self.surface_to_relation.get(form)

    def canonical_direction(self, subject: str, relation: str, obj: str) -> str | None:
        """返回标准事实登记的方向；无登记事实时返回 None（不臆断）。"""
        if (subject, relation, obj) in self.canonical_facts:
            return "forward"
        if (obj, relation, subject) in self.canonical_facts:
            return "reverse"
        return None

    def terrain_list(self) -> list[str]:
        return sorted(self.terrain_terms)


def _require(mapping: dict, key: str, path: Path) -> object:
    if key not in mapping:
        raise GlossaryError(f"术语表 {path} 缺少必需字段: {key}")
    return mapping[key]


def load_glossary(path: str | Path) -> Glossary:
    path = Path(path)
    if not path.exists():
        raise GlossaryError(f"术语表文件不存在: {path}")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise GlossaryError(f"术语表 JSON 解析失败 {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise GlossaryError(f"术语表根节点必须是对象: {path}")

    terrain_terms: set[str] = set()
    for item in _require(data, "terrain_types", path):
        if not isinstance(item, dict) or "term" not in item:
            raise GlossaryError(f"terrain_types 条目格式不符（需含 term）: {item}")
        terrain_terms.add(item["term"])
        for alias in item.get("aliases", []):
            terrain_terms.add(alias)

    relations: dict[str, RelationSpec] = {}
    surface_to_relation: dict[str, RelationSpec] = {}
    for item in _require(data, "relations", path):
        if not isinstance(item, dict) or "relation" not in item:
            raise GlossaryError(f"relations 条目格式不符（需含 relation）: {item}")
        spec = RelationSpec(
            relation=item["relation"],
            pos=item.get("pos", "REL"),
            direction=item.get("direction", "subject_to_object"),
            requires_object=bool(item.get("requires_object", True)),
            aliases=tuple(item.get("aliases", [])),
        )
        if spec.direction not in {"subject_to_object", "symmetric"}:
            raise GlossaryError(
                f"关系 {spec.relation} 的 direction 非法: {spec.direction}"
            )
        relations[spec.relation] = spec
        for surface in spec.surface_forms:
            if surface in surface_to_relation:
                raise GlossaryError(f"关系词表面形式重复登记: {surface}")
            surface_to_relation[surface] = spec

    canonical_facts: set[tuple[str, str, str]] = set()
    for item in data.get("canonical_facts", []):
        if not isinstance(item, dict) or not {"subject", "relation", "object"} <= item.keys():
            raise GlossaryError(
                f"canonical_facts 条目格式不符（需含 subject/relation/object）: {item}"
            )
        canonical_facts.add((item["subject"], item["relation"], item["object"]))

    return Glossary(
        terrain_terms=terrain_terms,
        relations=relations,
        surface_to_relation=surface_to_relation,
        canonical_facts=canonical_facts,
        raw=data,
    )
