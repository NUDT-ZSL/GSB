from __future__ import annotations

import hashlib
import json
import re
from typing import Any

from .models import Clause, Document, RelationCandidate, TopicResolution
from .resolution import is_active


_CONFLICT_TYPES = {
    "rent": ("rent_adjustment_conflict", "租金调整条款互斥"),
    "termination": ("termination_condition_conflict", "终止条件条款互斥"),
}


def _conflict_id(left: str, right: str, conflict_type: str) -> str:
    first, second = sorted([left, right])
    raw = f"{conflict_type}|{first}|{second}".encode("utf-8")
    return "cf-" + hashlib.sha256(raw).hexdigest()[:16]


def _dated_overlap(left: Clause, right: Clause) -> bool:
    if left.effective_start is None or right.effective_start is None:
        return False
    left_end = left.effective_end or "9999-12-31"
    right_end = right.effective_end or "9999-12-31"
    return left.effective_start < right_end and right.effective_start < left_end


def _value(elements: dict[str, Any], key: str, subkey: str = "value") -> Any:
    item = elements.get(key)
    if not isinstance(item, dict):
        return None
    return item.get(subkey)


def _rent_differences(left: Clause, right: Clause) -> list[str]:
    differences: list[str] = []
    left_method = _value(left.elements, "adjustment_method")
    right_method = _value(right.elements, "adjustment_method")
    if left_method is not None and right_method is not None and left_method != right_method:
        differences.append(f"调整方式不同: {left_method} != {right_method}")
    left_rate = _value(left.elements, "adjustment_rate")
    right_rate = _value(right.elements, "adjustment_rate")
    if left_rate is not None and right_rate is not None and left_rate != right_rate:
        differences.append(f"调整比例不同: {left_rate}% != {right_rate}%")
    left_amount = _value(left.elements, "rent_amount")
    right_amount = _value(right.elements, "rent_amount")
    if left_amount is not None and right_amount is not None and left_amount != right_amount:
        differences.append(f"租金金额不同: {left_amount} != {right_amount}")
    left_start = _value(left.elements, "adjustment_start")
    right_start = _value(right.elements, "adjustment_start")
    if left_start is not None and right_start is not None and left_start != right_start:
        differences.append(f"调整起始年度不同: {left_start} != {right_start}")
    return differences


def _trigger_signature(clause: Clause) -> tuple[str, ...]:
    triggers = _value(clause.elements, "termination_trigger")
    if not isinstance(triggers, list):
        return ()
    normalized = []
    for item in triggers:
        value = re.sub(r"[\s，,。；;：:、“”\"'（）()]", "", str(item))
        if value:
            normalized.append(value)
    return tuple(sorted(normalized))


def _termination_differences(left: Clause, right: Clause) -> list[str]:
    differences: list[str] = []
    left_days = _value(left.elements, "threshold", "normalized_days")
    right_days = _value(right.elements, "threshold", "normalized_days")
    if left_days is not None and right_days is not None and left_days != right_days:
        differences.append(f"违约触发期限不同: {left_days}天 != {right_days}天")
    elif (left_days is None) != (right_days is None):
        differences.append("一方终止条件含可比较期限，另一方缺少该期限要素")
    left_holder = _value(left.elements, "right_holder")
    right_holder = _value(right.elements, "right_holder")
    if (
        isinstance(left_holder, list)
        and isinstance(right_holder, list)
        and left_holder
        and right_holder
        and left_holder != right_holder
    ):
        differences.append(
            f"解除权主体不同: {'、'.join(left_holder)} != {'、'.join(right_holder)}"
        )
    left_trigger = _trigger_signature(left)
    right_trigger = _trigger_signature(right)
    if (
        left_days is None
        and right_days is None
        and left_trigger
        and right_trigger
        and left_trigger != right_trigger
    ):
        differences.append("终止触发情形不同，且双方均未给出可比较的期限")
    return differences


def _conflict_differences(topic: str, left: Clause, right: Clause) -> list[str]:
    if topic == "rent":
        return _rent_differences(left, right)
    if topic == "termination":
        return _termination_differences(left, right)
    return []


def _version_conclusion(clause: Clause, resolution: TopicResolution | None) -> str:
    if clause.version_status == "current":
        return f"现行有效版本：{clause.clause_id}"
    if clause.version_status == "ambiguous_candidate":
        return f"候选现行版本之一（区间重叠无法唯一判定）：{clause.clause_id}"
    if clause.version_status == "shadowed_by_version":
        current = "、".join(resolution.current_clause_ids) if resolution else "其他条款"
        return f"非现行版本：区间虽重叠，但版本序落后于 {current}"
    if clause.version_status == "superseded":
        replacement = "、".join(clause.superseded_by) if clause.superseded_by else "后续条款"
        return f"非现行有效版本：已由 {replacement} 替代"
    if clause.version_status == "multiple_current_additive":
        return f"现行有效（补充并存）：{clause.clause_id}"
    if clause.version_status == "not_yet_effective":
        return f"尚未生效：{clause.clause_id}"
    if clause.version_status == "undetermined":
        return f"无法判定：{clause.clause_id} 缺少生效起点"
    return f"{clause.version_status}：{clause.clause_id}"


def _side_dict(clause: Clause, resolution: TopicResolution | None) -> dict[str, Any]:
    return {
        "clause_id": clause.clause_id,
        "document_id": clause.doc_id,
        "clause_no": clause.clause_no,
        "title": clause.title,
        "effective_interval": {
            "start": clause.effective_start,
            "end": clause.effective_end,
            "end_inclusive": False,
        },
        "current_status": clause.version_status,
        "current_effective_version_conclusion": _version_conclusion(clause, resolution),
        "quote": clause.quote,
        "quote_location": {
            "document_id": clause.doc_id,
            "clause_no": clause.clause_no,
            "line_start": clause.line_start,
            "line_end": clause.line_end,
        },
    }


def detect_conflicts(
    documents: list[Document],
    clauses: list[Clause],
    relations: list[RelationCandidate],
    resolutions: dict[str, TopicResolution],
    as_of: str,
) -> list[dict[str, Any]]:
    document_by_id = {document.doc_id: document for document in documents}
    relation_pairs: dict[tuple[str, str], list[RelationCandidate]] = {}
    for relation in relations:
        if (
            relation.status != "confirmed"
            or relation.relation_type not in {"modify", "replace", "supplement"}
            or not relation.source_clause_id
            or not relation.target_clause_id
        ):
            continue
        pair = tuple(sorted([relation.source_clause_id, relation.target_clause_id]))
        relation_pairs.setdefault(pair, []).append(relation)

    by_topic: dict[str, list[Clause]] = {}
    for clause in clauses:
        if clause.topic in _CONFLICT_TYPES:
            by_topic.setdefault(clause.topic, []).append(clause)

    conflicts: list[dict[str, Any]] = []
    seen_pairs: set[tuple[str, str]] = set()
    for topic in sorted(by_topic):
        topic_clauses = sorted(by_topic[topic], key=lambda item: item.clause_id)
        for index, left in enumerate(topic_clauses):
            for right in topic_clauses[index + 1 :]:
                pair = tuple(sorted([left.clause_id, right.clause_id]))
                if pair in seen_pairs:
                    continue
                linked = relation_pairs.get(pair, [])
                left_active = is_active(left, as_of)
                right_active = is_active(right, as_of)
                resolution = resolutions.get(topic)
                resolution_conflict = bool(
                    resolution
                    and resolution.ambiguous
                    and left.clause_id in resolution.current_clause_ids
                    and right.clause_id in resolution.current_clause_ids
                )
                if not linked and not (left_active and right_active) and not resolution_conflict:
                    continue
                if linked and not left_active and not right_active and not resolution_conflict:
                    continue
                differences = _conflict_differences(topic, left, right)
                conflict_type, label = _CONFLICT_TYPES[topic]
                if not differences and not resolution_conflict:
                    continue
                if not differences and resolution_conflict:
                    conflict_type = "version_overlap_ambiguity"
                    label = "生效区间重叠且版本无法区分"
                    differences = ["生效区间重叠，无法唯一确定现行有效版本"]

                seen_pairs.add(pair)
                active_pair_ids = {
                    clause_id
                    for clause_id, active in (
                        (left.clause_id, left_active),
                        (right.clause_id, right_active),
                    )
                    if active
                }
                source_current = sorted(
                    {
                        relation.source_clause_id
                        for relation in linked
                        if relation.relation_type in {"modify", "replace"}
                        and relation.source_clause_id in active_pair_ids
                    }
                )
                current_ids = resolution.current_clause_ids if resolution else []
                if resolution_conflict:
                    resolution_status = "unresolved_overlap"
                    resolution_reason = "双方均为候选现行版本，区间重叠且版本序相同"
                elif source_current:
                    resolution_status = "resolved_by_explicit_relation"
                    resolution_reason = (
                        "修改/替代关系已确认，按关系来源条款的生效日截断旧条款"
                    )
                elif resolution and resolution.status == "multiple_current_additive":
                    resolution_status = "unresolved_concurrent_additive"
                    resolution_reason = "补充关系允许并存，但关键要素不一致，需补充协议澄清"
                elif len(current_ids) == 1 and (
                    current_ids[0] == left.clause_id or current_ids[0] == right.clause_id
                ):
                    resolution_status = "resolved_by_version_rank"
                    resolution_reason = "重叠区间按生效日和版本序选定最新版本"
                elif not left_active or not right_active:
                    resolution_status = "resolved_by_explicit_relation"
                    resolution_reason = "一方已因修改/替代关系退出有效期"
                else:
                    resolution_status = "unresolved_overlap"
                    resolution_reason = "无法唯一确定现行有效版本"

                current_side_ids = [clause_id for clause_id in current_ids if clause_id in pair]
                if resolution_status.startswith("resolved") and len(current_side_ids) == 1:
                    conclusion = f"现行有效版本为 {current_side_ids[0]}，另一方不是现行版本"
                elif current_side_ids:
                    conclusion = (
                        "无法唯一判定，候选现行版本为 " + "、".join(current_side_ids)
                    )
                else:
                    conclusion = "双方均非现行版本或生效状态无法判定"

                left_doc = document_by_id[left.doc_id]
                right_doc = document_by_id[right.doc_id]
                severity = "high" if left_active and right_active else "medium"
                conflict = {
                    "conflict_id": _conflict_id(left.clause_id, right.clause_id, conflict_type),
                    "topic": topic,
                    "conflict_type": conflict_type,
                    "label": label,
                    "severity": severity,
                    "temporal_overlap": _dated_overlap(left, right),
                    "conflict_basis": differences,
                    "relationship_edges": [
                        {
                            "relation_id": relation.relation_id,
                            "relation_type": relation.relation_type,
                            "source_clause_id": relation.source_clause_id,
                            "target_clause_id": relation.target_clause_id,
                        }
                        for relation in linked
                    ],
                    "side_a": _side_dict(left, resolution),
                    "side_b": _side_dict(right, resolution),
                    "current_version_conclusion": {
                        "side_a": _version_conclusion(left, resolution),
                        "side_b": _version_conclusion(right, resolution),
                        "resolution_status": resolution_status,
                        "reason": resolution_reason,
                        "current_clause_ids": current_ids,
                        "conclusion": conclusion,
                    },
                }
                conflict["_sort"] = (
                    topic,
                    left.clause_id,
                    right.clause_id,
                    conflict_type,
                    document_by_id[left.doc_id].relative_path,
                    document_by_id[right.doc_id].relative_path,
                )
                conflicts.append(conflict)

    conflicts.sort(key=lambda item: item["_sort"])
    for conflict in conflicts:
        conflict.pop("_sort", None)
    return conflicts
