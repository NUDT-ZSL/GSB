"""归因清单构建：每条留出样本一条最小反事实，按预测类别汇总、评分排序与去重。"""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Dict, List, Optional

from .config import class_codes, class_name_map
from .utils import stable_key


def change_set_key(changes: List[Dict[str, Any]]) -> str:
    signature = sorted(
        (str(change["feature"]), round(float(change["new_value"]), 6)) for change in changes
    )
    return stable_key(signature)


def build_attribution_record(cf: Dict[str, Any], model_config: Dict[str, Any]) -> Dict[str, Any]:
    name_map = class_name_map(model_config)
    target = cf["target_class"]
    feasible = bool(cf.get("feasibility") and cf["feasibility"]["feasible"])
    score_block = cf.get("score")
    feasibility = cf.get("feasibility") or {}
    return {
        "sample_id": cf["sample_id"],
        "sample_group": cf.get("sample_group", ""),
        "original_class": cf["predicted_class"],
        "original_class_zh": cf["predicted_class_zh"],
        "true_label": cf.get("true_label", ""),
        "true_label_zh": cf.get("true_label_zh", ""),
        "target_class": target,
        "target_class_zh": name_map.get(target, target),
        "target_matches_true": bool(target and target == cf.get("true_label")),
        "feasible": feasible,
        "changed_feature_count": int(cf["changed_feature_count"]),
        "changes": cf["changes"],
        "change_set_key": change_set_key(cf["changes"]),
        "weighted_distance": cf.get("weighted_distance"),
        "confidence_before": cf.get("target_confidence_before"),
        "confidence_after": cf.get("target_confidence_after"),
        "confidence_gain": cf.get("confidence_gain"),
        "feasibility_score": score_block["feasibility_score"] if score_block else None,
        "score_components": score_block,
        "rejection_reasons": feasibility.get("rejection_reasons", []),
        "feature_checks": feasibility.get("feature_checks", []),
        "physical_checks": feasibility.get("physical_checks", []),
        "violation_count": int(feasibility.get("violation_count", 0)),
        "search_stats": {
            "strategy": cf.get("search_strategy"),
            "layers_tried": cf.get("layers_tried"),
            "candidates_evaluated": cf.get("candidates_evaluated"),
        },
    }


def _representative_rank(record: Dict[str, Any]) -> tuple:
    """去重组内选择代表：可行且评分高者优先，其次置信增量/距离/样本号。"""
    score = record["feasibility_score"]
    return (
        0 if record["feasible"] else 1,
        -(float(score) if score is not None else -1.0),
        -float(record["confidence_gain"] or 0.0),
        float(record["weighted_distance"] or 0.0),
        record["sample_id"],
    )


def aggregate_attributions(
    records: List[Dict[str, Any]], model_config: Dict[str, Any]
) -> Dict[str, Any]:
    codes = class_codes(model_config)
    class_index = {code: i for i, code in enumerate(codes)}

    # 按 (原始预测类别, 目标类别, 相同改动集合) 分组去重。
    groups: Dict[tuple, List[Dict[str, Any]]] = defaultdict(list)
    for record in records:
        group_key = (record["original_class"], record["target_class"], record["change_set_key"])
        groups[group_key].append(record)

    deduped: List[Dict[str, Any]] = []
    duplicate_count = 0
    group_details: List[Dict[str, Any]] = []
    for group_key, members in groups.items():
        representative = sorted(members, key=_representative_rank)[0]
        duplicate_count += len(members) - 1
        representative = dict(representative)
        representative["duplicate_samples"] = [member["sample_id"] for member in members]
        representative["duplicate_count"] = len(members)
        deduped.append(representative)
        group_details.append(
            {
                "original_class": group_key[0],
                "target_class": group_key[1],
                "change_set_key": group_key[2],
                "representative_sample_id": representative["sample_id"],
                "member_count": len(members),
                "kept_score": representative["feasibility_score"],
                "kept_feasible": representative["feasible"],
            }
        )

    # 排序：先按预测类别（配置类别顺序），组内可行按评分降序，
    # 不可行排在该类别末尾并按违规数、样本号确定性排序。
    def sort_key(record: Dict[str, Any]) -> tuple:
        return (
            class_index.get(record["original_class"], 99),
            0 if record["feasible"] else 1,
            -(float(record["feasibility_score"]) if record["feasibility_score"] is not None else -1.0),
            -float(record["confidence_gain"] or 0.0),
            record["sample_id"],
        )

    deduped.sort(key=sort_key)
    for index, record in enumerate(deduped, start=1):
        record["attribution_id"] = f"ATTR-{index:04d}"

    feasible = [record for record in deduped if record["feasible"]]
    infeasible = [record for record in deduped if not record["feasible"]]
    by_class: Dict[str, Dict[str, int]] = {}
    for code in codes:
        class_records = [record for record in deduped if record["original_class"] == code]
        by_class[code] = {
            "total": len(class_records),
            "feasible": sum(1 for record in class_records if record["feasible"]),
            "infeasible": sum(1 for record in class_records if not record["feasible"]),
        }

    return {
        "attributions": deduped,
        "summary": {
            "raw_cf_suggestions": len(records),
            "deduped_attributions": len(deduped),
            "dedup_removed": duplicate_count,
            "feasible": len(feasible),
            "infeasible": len(infeasible),
            "by_original_class": by_class,
        },
        "dedup_groups": sorted(group_details, key=lambda item: (item["original_class"], item["representative_sample_id"])),
    }
