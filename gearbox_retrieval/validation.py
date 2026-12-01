"""Candidate-by-candidate adaptation chain verification and evidence."""

from __future__ import annotations

from typing import Any

from .constants import CHAIN_LINK_SCORES, CHAIN_STATUS_LABELS
from .data import snapshot_fingerprint
from .query import QueryConditions


def _round(value: float) -> float:
    return round(float(value), 6)


def _interval_contains(
    outer_min: float,
    outer_max: float,
    inner_min: float,
    inner_max: float,
) -> bool:
    return outer_min <= inner_min and inner_max <= outer_max


def _coverage_margin(
    relation_min: float,
    relation_max: float,
    query_min: float,
    query_max: float,
) -> float:
    if not _interval_contains(relation_min, relation_max, query_min, query_max):
        return 0.0
    reference_span = relation_max - relation_min
    if reference_span <= 1e-12:
        return 1.0
    left = query_min - relation_min
    right = relation_max - query_max
    return min(1.0, max(0.0, min(left, right) / (reference_span / 2.0)))


def _interval_gap(
    relation_min: float,
    relation_max: float,
    query_min: float,
    query_max: float,
) -> float:
    if query_max < relation_min:
        return relation_min - query_max
    if relation_max < query_min:
        return query_min - relation_max
    return max(0.0, relation_min - query_min) + max(0.0, query_max - relation_max)


def _evidence(
    relation: dict[str, Any],
    conditions: QueryConditions,
    *,
    failed_jump: str,
    snapshot_version: str,
) -> dict[str, Any]:
    return {
        "relation_id": relation["relation_id"],
        "snapshot_version": snapshot_version,
        "accessory_id": relation["accessory_id"],
        "model_code": relation["model_code"],
        "category_code": relation["category_code"],
        "version_min": _round(float(relation["version_min"])),
        "version_max": _round(float(relation["version_max"])),
        "query_model_code": conditions.model_code,
        "query_category_code": conditions.category_code,
        "query_version_min": _round(conditions.version_min),
        "query_version_max": _round(conditions.version_max),
        "failed_jump": failed_jump,
    }


def _reason_for(
    status: str,
    conditions: QueryConditions,
    evidence: list[dict[str, Any]],
) -> str | None:
    if status == "complete":
        return None
    if status == "model_mismatch":
        if not evidence:
            return (
                f"断链[机型]：查询机型 {conditions.model_code}，"
                "该配件在关系表中没有任何适配记录。"
            )
        refs = "；".join(
            f"{item['relation_id']} 指向 {item['model_code']}"
            f"（版本 {item['version_min']}-{item['version_max']}）"
            for item in evidence
        )
        return f"断链[机型]：查询机型 {conditions.model_code}，{refs}。"
    if status == "category_mismatch":
        refs = "；".join(
            f"{item['relation_id']} 指向 {item['category_code']}"
            f"（版本 {item['version_min']}-{item['version_max']}）"
            for item in evidence
        )
        return (
            f"断链[类别]：查询类别 {conditions.category_code}，{refs}。"
        )
    if status == "version_not_covered":
        refs = "；".join(
            f"{item['relation_id']} 覆盖 [{item['version_min']}, {item['version_max']}]"
            for item in evidence
        )
        return (
            f"断链[版本区间]：查询区间 "
            f"[{_round(conditions.version_min)}, {_round(conditions.version_max)}]，"
            f"{refs}，均未完整覆盖查询区间。"
        )
    if status == "reference_conflict":
        refs = "；".join(
            f"{item['relation_id']} 覆盖 [{item['version_min']}, {item['version_max']}]"
            for item in evidence
        )
        return (
            f"断链[版本区间冲突]：查询区间 "
            f"[{_round(conditions.version_min)}, {_round(conditions.version_max)}]，"
            f"互相矛盾的适配记录为 {refs}。"
        )
    return "断链原因未知。"


def validate_candidate(
    conditions: QueryConditions,
    accessory: dict[str, Any],
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Walk model -> category -> version records for one recalled accessory."""

    accessory_id = accessory["accessory_id"]
    snapshot_version = str(snapshot["snapshot_version"])
    all_refs = [
        relation
        for relation in snapshot["relations"]
        if relation["accessory_id"] == accessory_id
    ]
    model_refs = [
        relation for relation in all_refs if relation["model_code"] == conditions.model_code
    ]
    category_refs = [
        relation
        for relation in model_refs
        if relation["category_code"] == conditions.category_code
    ]
    covering_refs = [
        relation
        for relation in category_refs
        if not conditions.version_specified
        or _interval_contains(
            float(relation["version_min"]),
            float(relation["version_max"]),
            conditions.version_min,
            conditions.version_max,
        )
    ]

    if not model_refs:
        status = "model_mismatch"
        selected = all_refs
        failed_jump = "model"
    elif not category_refs:
        status = "category_mismatch"
        selected = model_refs
        failed_jump = "category"
    elif not covering_refs:
        status = "version_not_covered"
        selected = category_refs
        failed_jump = "version"
    else:
        interval_keys = {
            (round(float(item["version_min"]), 6), round(float(item["version_max"]), 6))
            for item in covering_refs
        }
        if len(covering_refs) > 1 and len(interval_keys) > 1:
            status = "reference_conflict"
            selected = covering_refs
            failed_jump = "version_conflict"
        else:
            status = "complete"
            selected = covering_refs
            failed_jump = "none"

    evidence = [
        _evidence(
            relation,
            conditions,
            failed_jump=failed_jump,
            snapshot_version=snapshot_version,
        )
        for relation in selected
    ]
    margins = [
        _coverage_margin(
            float(relation["version_min"]),
            float(relation["version_max"]),
            conditions.version_min,
            conditions.version_max,
        )
        for relation in covering_refs
    ]
    if not conditions.version_specified and covering_refs and status != "reference_conflict":
        coverage_margin = 0.5
    else:
        coverage_margin = max(margins) if margins else 0.0
    gap = min(
        (
            _interval_gap(
                float(relation["version_min"]),
                float(relation["version_max"]),
                conditions.version_min,
                conditions.version_max,
            )
            for relation in category_refs
        ),
        default=0.0,
    )
    link_score = CHAIN_LINK_SCORES[status]
    adaptation_confidence = 0.80 * link_score + 0.20 * coverage_margin

    return {
        "accessory_id": accessory_id,
        "chain_status": status,
        "chain_status_label": CHAIN_STATUS_LABELS[status],
        "is_complete": status == "complete",
        "snapshot_version": snapshot_version,
        "snapshot_fingerprint": snapshot_fingerprint(snapshot),
        "model_matched": bool(model_refs),
        "category_matched": bool(category_refs),
        "version_covered": bool(covering_refs),
        "version_restricted": conditions.version_specified,
        "coverage_margin": _round(coverage_margin),
        "version_gap": _round(gap),
        "reference_count": len(all_refs),
        "matching_reference_ids": [
            item["relation_id"] for item in covering_refs
        ],
        "evidence": evidence,
        "reason": _reason_for(status, conditions, evidence),
        "adaptation_confidence": _round(adaptation_confidence),
        "confidence_parts": {
            "link_score": _round(link_score),
            "coverage_margin": _round(coverage_margin),
            "formula": "0.80 * link_score + 0.20 * coverage_margin",
        },
    }
