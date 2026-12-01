from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any


BUILTIN_CLAUSE_TYPES: list[dict[str, Any]] = [
    {
        "id": "rent_adjustment",
        "label": "租金调整",
        "topic": "rent",
        "extractor": "rent",
        "keywords": ["租金调整", "租金递增", "递增", "租金", "市场评估价", "评估价", "上涨"],
        "heading_keywords": ["租金调整", "租金", "递增", "评估价"],
        "required_elements": ["rent_amount", "adjustment_method"],
    },
    {
        "id": "termination",
        "label": "终止条件",
        "topic": "termination",
        "extractor": "termination",
        "keywords": ["合同终止", "终止条件", "终止", "解除合同", "解除", "违约", "逾期"],
        "heading_keywords": ["终止", "解除", "违约"],
        "required_elements": ["termination_trigger"],
    },
    {
        "id": "lease_term",
        "label": "租赁期限",
        "topic": "lease_term",
        "extractor": "generic",
        "keywords": ["租赁期限", "租期", "租赁期间", "期限"],
        "heading_keywords": ["租赁期限", "租期", "租赁期间"],
        "required_elements": ["lease_period"],
    },
    {
        "id": "deposit",
        "label": "保证金",
        "topic": "deposit",
        "extractor": "generic",
        "keywords": ["保证金", "押金", "履约保证金"],
        "heading_keywords": ["保证金", "押金"],
        "required_elements": [],
    },
    {
        "id": "payment",
        "label": "付款",
        "topic": "payment",
        "extractor": "generic",
        "keywords": ["付款方式", "支付方式", "租金支付", "付款", "支付"],
        "heading_keywords": ["付款方式", "支付方式", "租金支付", "付款"],
        "required_elements": [],
    },
    {
        "id": "property",
        "label": "租赁标的",
        "topic": "property",
        "extractor": "generic",
        "keywords": ["租赁标的", "房屋", "商铺", "物业", "地址"],
        "heading_keywords": ["租赁标的", "房屋", "商铺", "物业"],
        "required_elements": [],
    },
]

BUILTIN_RELATION_TEMPLATES: dict[str, Any] = {
    "relation_type_aliases": {
        "修改": "modify",
        "变更": "modify",
        "调整": "modify",
        "替代": "replace",
        "取代": "replace",
        "替换": "replace",
        "补充": "supplement",
    },
    "templates": [
        {
            "id": "self_verb_target",
            "relation_type": "auto",
            "pattern": (
                r"(?P<source>本(?:补充)?协议(?:第[零〇○一二三四五六七八九十百两0-9]+条)?|本条)"
                r"[^。；\n]{0,60}?"
                r"(?P<relation>修改|变更|调整|替代|取代|替换|补充)"
                r"[^。；\n]{0,40}?"
                r"(?P<target>(?:主合同|原合同|本(?:补充)?协议|补充协议[一二三四五六七八九十0-9]*)?"
                r"第[零〇○一二三四五六七八九十百两0-9]+条)"
            ),
        },
        {
            "id": "source_target_relation_noun",
            "relation_type": "auto",
            "pattern": (
                r"(?P<source>本(?:补充)?协议(?:第[零〇○一二三四五六七八九十百两0-9]+条)?|本条)"
                r"[^。；\n]{0,25}?(?:系|是|作为)?(?:对)?"
                r"(?P<target>(?:主合同|原合同|本(?:补充)?协议|补充协议[一二三四五六七八九十0-9]*)?"
                r"第[零〇○一二三四五六七八九十百两0-9]+条)"
                r"[^。；\n]{0,25}?(?:的)?"
                r"(?P<relation>修改|变更|调整|替代|取代|替换|补充)"
            ),
        },
        {
            "id": "target_passive_source",
            "relation_type": "auto",
            "pattern": (
                r"(?P<target>(?:主合同|原合同|补充协议[一二三四五六七八九十0-9]*)?"
                r"第[零〇○一二三四五六七八九十百两0-9]+条)"
                r"[^。；\n]{0,35}?(?:由|经|被)"
                r"(?P<source>本(?:补充)?协议(?:第[零〇○一二三四五六七八九十百两0-9]+条)?|本条)"
                r"[^。；\n]{0,20}?"
                r"(?P<relation>修改|变更|调整|替代|取代|替换|补充)"
            ),
        },
    ],
    "review_cues": ["修改", "变更", "调整", "替代", "取代", "替换", "补充"],
}


@dataclass
class ClauseType:
    type_id: str
    label: str
    topic: str
    extractor: str
    keywords: list[str]
    heading_keywords: list[str]
    required_elements: list[str]


@dataclass
class RelationTemplate:
    template_id: str
    pattern: str
    relation_type: str = "auto"
    source_default: str = "self"
    description: str = ""


@dataclass
class ReviewConfig:
    clause_types: list[ClauseType]
    relation_templates: list[RelationTemplate]
    relation_aliases: dict[str, str]
    review_cues: list[str]
    annotations_path: Path | None
    warnings: list[str] = field(default_factory=list)

    def type_for_topic(self, topic: str) -> list[ClauseType]:
        return [item for item in self.clause_types if item.topic == topic]


def _load_json(path: Path) -> Any:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _find_one(root: Path, names: list[str]) -> Path | None:
    for name in names:
        path = root / name
        if path.is_file():
            return path
    return None


def _normalize_clause_types(raw: Any) -> list[ClauseType]:
    if isinstance(raw, dict):
        if any(key in raw for key in ("clause_types", "types", "items")):
            raw_types = (
                raw.get("clause_types") or raw.get("types") or raw.get("items") or []
            )
        else:
            raw_types = raw
    else:
        raw_types = raw
    if isinstance(raw_types, dict):
        expanded = []
        for type_id, value in raw_types.items():
            if isinstance(value, dict):
                expanded.append({"id": type_id, **value})
            elif isinstance(value, list):
                expanded.append({"id": type_id, "keywords": value})
            else:
                expanded.append({"id": type_id, "label": str(value)})
        raw_types = expanded
    result: list[ClauseType] = []
    for item in raw_types:
        if isinstance(item, list):
            item = {"keywords": item}
        if not isinstance(item, dict):
            continue
        type_id = str(
            item.get("id") or item.get("type_id") or item.get("type") or item.get("name") or ""
        ).strip()
        if not type_id:
            continue
        label = str(item.get("label") or item.get("name") or type_id)
        inferred_text = f"{type_id} {label}"
        topic_value = item.get("topic") or item.get("matter")
        extractor_value = item.get("extractor") or item.get("element_extractor")
        if not topic_value:
            if "租金" in inferred_text:
                topic_value = "rent"
            elif "终止" in inferred_text or "解除" in inferred_text:
                topic_value = "termination"
            else:
                topic_value = type_id
        if not extractor_value:
            if "租金" in inferred_text:
                extractor_value = "rent"
            elif "终止" in inferred_text or "解除" in inferred_text:
                extractor_value = "termination"
            else:
                extractor_value = "generic"
        topic = str(topic_value)
        extractor = str(extractor_value)
        keywords = [str(value) for value in item.get("keywords", []) if str(value).strip()]
        heading_keywords = [
            str(value) for value in item.get("heading_keywords", []) if str(value).strip()
        ]
        if "required_elements" in item:
            required = [str(value) for value in item.get("required_elements", [])]
        elif extractor == "rent":
            required = ["rent_amount", "adjustment_method"]
        elif extractor == "termination":
            required = ["termination_trigger"]
        else:
            required = []
        result.append(
            ClauseType(
                type_id=type_id,
                label=label,
                topic=topic,
                extractor=extractor,
                keywords=keywords,
                heading_keywords=heading_keywords,
                required_elements=required,
            )
        )
    return result


def _normalize_relation_library(raw: Any) -> tuple[list[RelationTemplate], dict[str, str], list[str]]:
    if isinstance(raw, list):
        templates_raw = raw
        aliases: dict[str, str] = {}
        cues = list(BUILTIN_RELATION_TEMPLATES["review_cues"])
    else:
        templates_raw = raw.get("templates") or raw.get("relations") or []
        aliases = {
            str(key): str(value)
            for key, value in (raw.get("relation_type_aliases") or raw.get("aliases") or {}).items()
        }
        cues = [str(value) for value in raw.get("review_cues", [])]
    templates: list[RelationTemplate] = []
    for index, item in enumerate(templates_raw):
        if not isinstance(item, dict):
            continue
        pattern = item.get("pattern") or item.get("regex")
        if not isinstance(pattern, str):
            continue
        template_id = str(item.get("id") or item.get("template_id") or f"template-{index + 1}")
        templates.append(
            RelationTemplate(
                template_id=template_id,
                pattern=pattern,
                relation_type=str(item.get("relation_type") or item.get("predicate") or "auto"),
                source_default=str(item.get("source_default") or "self"),
                description=str(item.get("description") or ""),
            )
        )
    return templates, aliases, cues


def load_config(contract_dir: Path) -> ReviewConfig:
    warnings: list[str] = []

    clause_path = _find_one(
        contract_dir,
        ["clause_types.json", "clause_type_lexicon.json", "clause_lexicon.json", "types.json"],
    )
    if clause_path is None:
        clause_types = _normalize_clause_types(BUILTIN_CLAUSE_TYPES)
        warnings.append("未找到条款类型词表，已使用内置词表")
    else:
        clause_types = _normalize_clause_types(_load_json(clause_path))
        if not clause_types:
            clause_types = _normalize_clause_types(BUILTIN_CLAUSE_TYPES)
            warnings.append(f"条款类型词表为空: {clause_path.name}，已使用内置词表")

    relation_path = _find_one(
        contract_dir,
        ["relation_templates.json", "relation_library.json", "relations.json", "templates.json"],
    )
    if relation_path is None:
        templates, aliases, cues = _normalize_relation_library(BUILTIN_RELATION_TEMPLATES)
        warnings.append("未找到关系模板库，已使用内置模板")
    else:
        templates, aliases, cues = _normalize_relation_library(_load_json(relation_path))
        if not templates:
            templates, aliases, cues = _normalize_relation_library(BUILTIN_RELATION_TEMPLATES)
            warnings.append(f"关系模板库为空: {relation_path.name}，已使用内置模板")

    merged_aliases = dict(BUILTIN_RELATION_TEMPLATES["relation_type_aliases"])
    merged_aliases.update(aliases)
    if not cues:
        cues = list(BUILTIN_RELATION_TEMPLATES["review_cues"])

    annotations_path = _find_one(
        contract_dir,
        ["annotations.json", "annotation.json", "gold_relations.json", "labeled_samples.json"],
    )

    return ReviewConfig(
        clause_types=clause_types,
        relation_templates=templates,
        relation_aliases=merged_aliases,
        review_cues=cues,
        annotations_path=annotations_path,
        warnings=warnings,
    )
