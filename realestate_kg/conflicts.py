from __future__ import annotations

from collections import defaultdict
from typing import Any

from .config import DataBundle
from .models import RelationOccurrence, TextRecord
from .util import round_float, stable_id


def _source_details(
    occurrences: list[RelationOccurrence],
    texts_by_id: dict[str, TextRecord],
) -> tuple[list[str], list[str], list[str]]:
    by_content: dict[str, set[str]] = defaultdict(set)
    for occurrence in occurrences:
        by_content[texts_by_id[occurrence.text_id].content_key].add(
            occurrence.text_id
        )
    representative = sorted(min(ids) for ids in by_content.values())
    observed = sorted({occurrence.text_id for occurrence in occurrences})
    duplicates = sorted(set(observed) - set(representative))
    return representative, observed, duplicates


def _value_school(
    occurrences: list[RelationOccurrence],
    texts_by_id: dict[str, TextRecord],
) -> dict[str, Any]:
    first = occurrences[0]
    representative, observed, duplicates = _source_details(
        occurrences, texts_by_id
    )
    return {
        "object_id": first.object.entity_id,
        "value": first.object.canonical_name,
        "source_text_ids": representative,
        "observed_text_ids": observed,
        "duplicate_content_text_ids": duplicates,
        "evidence": [
            {
                "text_id": occurrence.text_id,
                "span": {
                    "start": occurrence.evidence_start,
                    "end": occurrence.evidence_end,
                },
                "text": occurrence.evidence_text,
            }
            for occurrence in sorted(
                occurrences,
                key=lambda item: (
                    item.text_id,
                    item.evidence_start,
                    item.evidence_end,
                ),
            )
        ],
    }


def detect_conflicts(
    occurrences: list[RelationOccurrence],
    texts_by_id: dict[str, TextRecord],
    bundle: DataBundle,
) -> list[dict[str, Any]]:
    threshold = float(
        bundle.config.get("conflicts", {}).get(
            "total_price_relative_difference_threshold", 0.15
        )
    )
    conflicts: list[dict[str, Any]] = []

    school_groups: dict[str, list[RelationOccurrence]] = defaultdict(list)
    for occurrence in occurrences:
        if occurrence.predicate == "学区" and occurrence.subject.type == "小区":
            school_groups[occurrence.subject.entity_id].append(occurrence)

    for community_id, group in school_groups.items():
        by_school: dict[str, list[RelationOccurrence]] = defaultdict(list)
        for occurrence in group:
            by_school[occurrence.object.entity_id].append(occurrence)
        if len(by_school) <= 1:
            continue
        content_keys = {
            texts_by_id[occurrence.text_id].content_key
            for occurrence in group
        }
        if len(content_keys) <= 1:
            continue
        values = [
            _value_school(by_school[school_id], texts_by_id)
            for school_id in sorted(by_school)
        ]
        first = group[0].subject
        conflicts.append(
            {
                "conflict_id": stable_id(
                    "CFL_", f"学区|{community_id}|{','.join(sorted(by_school))}", 12
                ),
                "type": "school_district_conflict",
                "relation": "学区",
                "community_id": community_id,
                "community_name": first.canonical_name,
                "conflicting_values": values,
                "severity": "high",
                "reason": "同一规范小区在不同唯一来源内容中对应不同学校",
                "requires_review": True,
            }
        )

    price_groups: dict[str, list[RelationOccurrence]] = defaultdict(list)
    for occurrence in occurrences:
        if (
            occurrence.predicate == "价格"
            and occurrence.subject.type == "小区"
            and occurrence.metadata.get("price_kind") == "total"
        ):
            price_groups[occurrence.subject.entity_id].append(occurrence)

    for community_id, group in price_groups.items():
        by_value: dict[tuple[float, float, str], list[RelationOccurrence]] = defaultdict(list)
        for occurrence in group:
            low = float(occurrence.metadata.get("amount_min") or 0.0)
            high = float(occurrence.metadata.get("amount_max") or low)
            if low > high:
                low, high = high, low
            by_value[(low, high, occurrence.object.entity_id)].append(occurrence)

        value_items: list[dict[str, Any]] = []
        for (low, high, object_id), value_occurrences in sorted(by_value.items()):
            first = value_occurrences[0]
            representative, observed, duplicates = _source_details(
                value_occurrences, texts_by_id
            )
            content_keys = {
                texts_by_id[occurrence.text_id].content_key
                for occurrence in value_occurrences
            }
            value_items.append(
                {
                    "object_id": object_id,
                    "value": first.object.canonical_name,
                    "amount_min": low,
                    "amount_max": high,
                    "source_text_ids": representative,
                    "observed_text_ids": observed,
                    "duplicate_content_text_ids": duplicates,
                    "content_keys": content_keys,
                    "evidence": [
                        {
                            "text_id": occurrence.text_id,
                            "span": {
                                "start": occurrence.evidence_start,
                                "end": occurrence.evidence_end,
                            },
                            "text": occurrence.evidence_text,
                        }
                        for occurrence in sorted(
                            value_occurrences,
                            key=lambda item: (
                                item.text_id,
                                item.evidence_start,
                                item.evidence_end,
                            ),
                        )
                    ],
                }
            )

        for left_index, left in enumerate(value_items):
            for right in value_items[left_index + 1 :]:
                if left["content_keys"] == right["content_keys"]:
                    continue
                if (
                    left["amount_max"] >= right["amount_min"]
                    and right["amount_max"] >= left["amount_min"]
                ):
                    continue
                if left["amount_max"] < right["amount_min"]:
                    lower, upper = left, right
                    gap = right["amount_min"] - left["amount_max"]
                else:
                    lower, upper = right, left
                    gap = left["amount_min"] - right["amount_max"]
                denominator = min(
                    abs(lower["amount_max"]), abs(upper["amount_min"])
                )
                relative = gap / denominator if denominator else 0.0
                if relative <= threshold:
                    continue
                values = []
                for item in (lower, upper):
                    values.append(
                        {
                            key: value
                            for key, value in item.items()
                            if key != "content_keys"
                        }
                    )
                first = group[0].subject
                conflicts.append(
                    {
                        "conflict_id": stable_id(
                            "CFL_",
                            (
                                f"价格|{community_id}|"
                                f"{lower['object_id']}|{upper['object_id']}"
                            ),
                            12,
                        ),
                        "type": "total_price_conflict",
                        "relation": "价格",
                        "community_id": community_id,
                        "community_name": first.canonical_name,
                        "conflicting_values": values,
                        "relative_difference": round_float(relative, 6),
                        "threshold": threshold,
                        "severity": "high",
                        "reason": "同一规范小区在不同唯一来源内容中的总价相对差超过阈值",
                        "requires_review": True,
                    }
                )

    conflicts.sort(
        key=lambda item: (
            item["community_id"],
            item["relation"],
            item["conflict_id"],
        )
    )
    return conflicts
