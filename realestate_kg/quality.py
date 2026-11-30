from __future__ import annotations

import re
from collections import defaultdict
from typing import Any

from .config import DataBundle
from .models import EntityMention, RelationOccurrence, TextRecord
from .util import stable_id


_ABSENCE_RE = re.compile(r"暂无|待定|未提供|无学区|无价格|不详|缺失")


def build_warnings_and_partials(
    entities_by_text: dict[str, list[EntityMention]],
    relations_by_text: dict[str, list[RelationOccurrence]],
    texts_by_id: dict[str, TextRecord],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    warnings: list[dict[str, Any]] = []
    partials: list[dict[str, Any]] = []

    for text_id in sorted(entities_by_text):
        text_record = texts_by_id[text_id]
        text = text_record.text
        entities = entities_by_text[text_id]
        relations = relations_by_text.get(text_id, [])
        communities = [
            entity for entity in entities if entity.type == "小区"
        ]
        deduped_communities: dict[str, EntityMention] = {}
        for community in communities:
            deduped_communities.setdefault(community.entity_id, community)

        if not communities:
            warnings.append(
                {
                    "code": "COMMUNITY_NOT_RECOGNIZED",
                    "severity": "high",
                    "text_id": text_id,
                    "message": "文本中未识别出小区实体，无法建立可靠的小区中心关系",
                    "status": "missing",
                    "default_used": False,
                    "span": None,
                }
            )
            partials.append(
                {
                    "text_id": text_id,
                    "community_id": None,
                    "canonical_name": None,
                    "extraction_status": "partial",
                    "normalization_status": "missing",
                    "fields": {
                        "位置": {"status": "missing", "values": []},
                        "价格": {"status": "missing", "values": []},
                        "学区": {"status": "missing", "values": []},
                    },
                    "missing_fields": ["位置", "价格", "学区"],
                    "warnings": ["COMMUNITY_NOT_RECOGNIZED"],
                    "default_fill_applied": False,
                }
            )
            continue

        for community_id, community in sorted(
            deduped_communities.items(), key=lambda item: item[1].start
        ):
            if community.status == "pending_review":
                warnings.append(
                    {
                        "code": "UNKNOWN_COMMUNITY",
                        "severity": "medium",
                        "text_id": text_id,
                        "entity_id": community.entity_id,
                        "field": "小区",
                        "message": "小区名未命中实体词典，已保留独立标识并标记待核对",
                        "status": "pending_review",
                        "default_used": False,
                        "span": {
                            "start": community.start,
                            "end": community.end,
                        },
                        "text": community.text,
                    }
                )

            location_values = [
                {
                    "station_id": relation.subject.entity_id,
                    "station_name": relation.subject.canonical_name,
                    "text_id": relation.text_id,
                    "evidence_text": relation.evidence_text,
                }
                for relation in relations
                if relation.predicate == "位置"
                and relation.object.entity_id == community_id
            ]
            price_values = [
                {
                    "price_id": relation.object.entity_id,
                    "price_kind": relation.metadata.get("price_kind"),
                    "value": relation.object.canonical_name,
                    "amount_min": relation.metadata.get("amount_min"),
                    "amount_max": relation.metadata.get("amount_max"),
                    "text_id": relation.text_id,
                    "evidence_text": relation.evidence_text,
                }
                for relation in relations
                if relation.predicate == "价格"
                and relation.subject.entity_id == community_id
            ]
            school_values = [
                {
                    "school_id": relation.object.entity_id,
                    "school_name": relation.object.canonical_name,
                    "text_id": relation.text_id,
                    "evidence_text": relation.evidence_text,
                }
                for relation in relations
                if relation.predicate == "学区"
                and relation.subject.entity_id == community_id
            ]

            explicit_absence = bool(_ABSENCE_RE.search(text))
            missing_fields: list[str] = []
            if not school_values:
                missing_fields.append("学区")
                warnings.append(
                    {
                        "code": "MISSING_SCHOOL",
                        "severity": "medium",
                        "text_id": text_id,
                        "entity_id": community_id,
                        "field": "学区",
                        "message": (
                            "文本未提供可抽取的学区关系；输出保留 missing 标记，未按默认值补齐"
                        ),
                        "status": "missing",
                        "explicit_absence": explicit_absence,
                        "default_used": False,
                        "span": {
                            "start": community.start,
                            "end": community.end,
                        },
                        "text": community.text,
                    }
                )
            if not price_values:
                missing_fields.append("价格")
                warnings.append(
                    {
                        "code": "MISSING_PRICE",
                        "severity": "medium",
                        "text_id": text_id,
                        "entity_id": community_id,
                        "field": "价格",
                        "message": (
                            "文本未提供可抽取的价格关系；输出保留 missing 标记，未按默认值补齐"
                        ),
                        "status": "missing",
                        "explicit_absence": explicit_absence,
                        "default_used": False,
                        "span": {
                            "start": community.start,
                            "end": community.end,
                        },
                        "text": community.text,
                    }
                )

            partials.append(
                {
                    "text_id": text_id,
                    "community_id": community_id,
                    "canonical_name": community.canonical_name,
                    "extraction_status": (
                        "partial" if missing_fields else "complete"
                    ),
                    "normalization_status": community.status,
                    "fields": {
                        "位置": {
                            "status": "present" if location_values else "missing",
                            "values": location_values,
                        },
                        "价格": {
                            "status": "present" if price_values else "missing",
                            "values": price_values,
                        },
                        "学区": {
                            "status": "present" if school_values else "missing",
                            "values": school_values,
                        },
                    },
                    "missing_fields": missing_fields,
                    "warnings": [
                        warning["code"]
                        for warning in warnings
                        if warning.get("text_id") == text_id
                        and warning.get("entity_id") == community_id
                    ],
                    "default_fill_applied": False,
                }
            )

    warnings.sort(
        key=lambda item: (
            item["text_id"],
            item["code"],
            (item.get("span") or {}).get("start", -1),
            item.get("entity_id", ""),
            item.get("field", ""),
        )
    )
    for index, warning in enumerate(warnings, start=1):
        warning["warning_id"] = f"WRN{index:04d}"
        # Reorder warning_id to the front for predictable reading.
        warning_id = warning.pop("warning_id")
        warning_dict = {"warning_id": warning_id}
        warning_dict.update(warning)
        warning.clear()
        warning.update(warning_dict)

    partials.sort(
        key=lambda item: (item["text_id"], item.get("community_id") or "")
    )
    return warnings, partials
