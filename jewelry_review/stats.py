"""汇总类别接受率、拒绝理由分布、组内一致性，并构建人工复检清单。"""

from __future__ import annotations

from collections import Counter, defaultdict
from typing import Any, Dict, List


def compute_quality_stats(
    cfg: Dict[str, Any],
    candidates: List[Dict[str, Any]],
    adjudications: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    pairing_result: Dict[str, Any],
    rule_result: Dict[str, Any],
    evaluation: Dict[str, Any],
    inputs: List[Dict[str, Any]],
) -> Dict[str, Any]:
    adj_by_id = {a["candidate_id"]: a for a in adjudications}
    image_index = {item["image_id"]: item for item in inputs}
    categories = list(cfg["category_catalog"].keys())

    accept_by_cat: Dict[str, Dict[str, int]] = {
        cat: {"candidates": 0, "accepted": 0, "rejected": 0} for cat in categories
    }
    reason_occurrence = Counter()
    reason_primary = Counter()
    reason_by_category: Dict[str, Counter] = {cat: Counter() for cat in categories}

    for adj in adjudications:
        cat = adj["category"]
        accept_by_cat[cat]["candidates"] += 1
        if adj["decision"] == "accept":
            accept_by_cat[cat]["accepted"] += 1
        else:
            accept_by_cat[cat]["rejected"] += 1
            if adj["primary_reason_code"]:
                reason_primary[adj["primary_reason_code"]] += 1
                reason_by_category[cat][adj["primary_reason_code"]] += 1
        for reason in adj["rejection_reasons"]:
            reason_occurrence[reason["reason_code"]] += 1

    acceptance_rate_by_category = {}
    for cat, counts in accept_by_cat.items():
        total = counts["candidates"]
        acceptance_rate_by_category[cat] = {
            "category_zh": cfg["category_catalog"][cat]["zh"],
            **counts,
            "acceptance_rate": round(counts["accepted"] / total, 4) if total else None,
        }

    reason_distribution = {}
    for code, catalog in cfg["reason_catalog"].items():
        reason_distribution[code] = {
            "reason_zh": catalog["zh"],
            "rule_id": catalog["rule_id"],
            "occurrence_count": reason_occurrence.get(code, 0),
            "primary_count": reason_primary.get(code, 0),
            "by_candidate_category": {
                cat: reason_by_category[cat].get(code, 0) for cat in categories
            },
        }
    # 兜底：配置目录之外的理由码
    for code, count in reason_primary.items():
        if code not in reason_distribution:
            reason_distribution[code] = {
                "reason_zh": code, "rule_id": "", "occurrence_count": reason_occurrence.get(code, count),
                "primary_count": count, "by_candidate_category": {},
            }

    accepted_count_per_group = Counter()
    overlap_rule_groups = set()
    for group in groups:
        accepted_n = sum(1 for cid in group["member_candidate_ids"] if adj_by_id[cid]["decision"] == "accept")
        accepted_count_per_group[str(accepted_n if accepted_n <= 1 else 2)] += 1
        for cid in group["member_candidate_ids"]:
            codes = {r["reason_code"] for r in adj_by_id[cid]["rejection_reasons"]}
            if "REJ_BOX_OVERLAP_EXCEEDED" in codes:
                overlap_rule_groups.add(group["group_id"])

    pair_type_counts = Counter(p["pair_type"] for p in pairing_result["pairs"])
    unpaired_reason_counts = Counter(u["reason_code"] for u in pairing_result["unpaired_groups"])

    rule_summary = []
    for item in rule_result["rule_summary"]:
        total = item["candidates_passed"] + item["candidates_violated"] + item["candidates_disabled"]
        rule_summary.append({
            **item,
            "pass_rate": round(item["candidates_passed"] / total, 4) if total else None,
            "violation_rate": round(item["candidates_violated"] / total, 4) if total else None,
        })

    review_checklist = build_review_checklist(cfg, groups, adjudications, inputs)

    return {
        "report_name": "quality_adjudication_stats",
        "schema_version": cfg.get("schema_version", "1.0"),
        "seed": int(cfg["seed"]),
        "totals": {
            "images": len(inputs),
            "ground_truth_defects": evaluation["totals"]["gt_defects"],
            "candidates": len(candidates),
            "candidate_groups": len(groups),
            "accepted_candidates": sum(1 for a in adjudications if a["decision"] == "accept"),
            "rejected_candidates": sum(1 for a in adjudications if a["decision"] == "reject"),
            "preference_pairs": len(pairing_result["pairs"]),
            "unpaired_groups": len(pairing_result["unpaired_groups"]),
            "manual_review_groups": len(review_checklist),
        },
        "acceptance_rate_by_candidate_category": acceptance_rate_by_category,
        "rejection_reason_distribution": reason_distribution,
        "rule_pass_summary": rule_summary,
        "group_consistency": {
            "total_groups": len(groups),
            "single_member_groups": sum(1 for g in groups if g["member_count"] == 1),
            "multi_member_groups": sum(1 for g in groups if g["member_count"] > 1),
            "category_contradiction_groups": sum(1 for g in groups if g["has_category_contradiction"]),
            "category_consistent_groups": sum(1 for g in groups if not g["has_category_contradiction"]),
            "overlap_limit_violation_groups": len(overlap_rule_groups),
            "high_overlap_watch_groups": sum(1 for g in groups if g["has_overlap_flag"]),
            "accepted_count_distribution": {
                "0_accepted": accepted_count_per_group.get("0", 0),
                "1_accepted": accepted_count_per_group.get("1", 0),
                "2_or_more_accepted": accepted_count_per_group.get("2", 0),
            },
            "pair_type_counts": dict(pair_type_counts),
            "unpaired_reason_counts": dict(unpaired_reason_counts),
        },
        "ground_truth_evaluation": {
            "accepted_precision_against_gt": evaluation["accepted_precision_against_gt"],
            "rejection_reason_consistency_rate": evaluation["rejection_reason_consistency_rate"],
            "gt_coverage_by_true_category": evaluation["gt_coverage_by_true_category"],
            "checks": evaluation["checks"],
        },
        "review_checklist_count": len(review_checklist),
    }


def build_review_checklist(
    cfg: Dict[str, Any],
    groups: List[Dict[str, Any]],
    adjudications: List[Dict[str, Any]],
    inputs: List[Dict[str, Any]],
    include_watch: bool = False,
) -> List[Dict[str, Any]]:
    """构建人工复检清单。

    强制纳入条件（对应任务要求）：组内存在类别矛盾，或组内有候选触发
    ``REJ_BOX_OVERLAP_EXCEEDED``（框位重叠超过按类别设定的规则上限）。
    ``include_watch=True`` 时额外纳入仅达到 ``review_pair_iou`` 高重叠观察阈值的组。
    """
    adj_by_id = {a["candidate_id"]: a for a in adjudications}
    input_by_image = {item["image_id"]: item for item in inputs}
    checklist: List[Dict[str, Any]] = []
    for group in sorted(groups, key=lambda g: g["group_id"]):
        triggers: List[str] = []
        if group["has_category_contradiction"]:
            triggers.append("category_contradiction")
        overlap_violation = any(
            "REJ_BOX_OVERLAP_EXCEEDED" in {r["reason_code"] for r in adj_by_id[cid]["rejection_reasons"]}
            for cid in group["member_candidate_ids"]
        )
        if overlap_violation:
            triggers.append("overlap_limit_violation")
        if include_watch and group["has_overlap_flag"] and "overlap_limit_violation" not in triggers:
            triggers.append("high_overlap_watch")
        if not triggers:
            continue
        item = input_by_image.get(group["image_id"], {})
        reference = item.get("reference", {"boxes": []})
        members = []
        for cid in group["member_candidate_ids"]:
            adj = adj_by_id[cid]
            members.append({
                "candidate_id": cid,
                "category": adj["category"],
                "category_zh": adj["category_zh"],
                "bbox_xyxy": adj["bbox_xyxy"],
                "confidence": adj["confidence"],
                "source_profile": adj["source_profile"],
                "decision": adj["decision"],
                "primary_reason_code": adj["primary_reason_code"],
                "violated_rule_ids": adj["violated_rule_ids"],
            })
        if "category_contradiction" in triggers:
            action = "人工核对该位置真实缺陷类别，以内嵌真值/实物复检为准，剔除错误类别候选后再训练。"
        elif "overlap_limit_violation" in triggers:
            action = "人工合并过度重叠的重复框，确认唯一框位与来源。"
        else:
            action = "人工确认大面积重叠候选是否对应同一缺陷或相邻缺陷。"
        checklist.append({
            "checklist_id": f"REVIEW-{group['group_id']}",
            "group_id": group["group_id"],
            "image_id": group["image_id"],
            "scenario": item.get("scenario", ""),
            "review_triggers": triggers,
            "group_category_set": group["category_set"],
            "group_max_pair_iou": group["max_pair_iou"],
            "member_count": group["member_count"],
            "members": members,
            "reference_boxes": [
                {"ref_box_id": b["ref_box_id"], "category": b["category"], "bbox_xyxy": b["bbox_xyxy"]}
                for b in reference.get("boxes", [])
            ],
            "traceability": {
                "image_file": f"data/images/{group['image_id']}.png",
                "ground_truth_file": f"data/ground_truth/{group['image_id']}.json",
                "reference_file": f"data/reference/{group['image_id']}.json",
                "group_record": f"outputs/groups/candidate_groups.json#{group['group_id']}",
                "adjudication_record": f"outputs/adjudication/adjudications.json#{group['group_id']}",
            },
            "suggested_action": action,
        })
    return checklist


def build_overlap_watch_list(
    cfg: Dict[str, Any],
    groups: List[Dict[str, Any]],
    adjudications: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """高重叠观察名单：成对 IoU 达到 ``review_pair_iou`` 但未触发硬上限违规、
    也无类别矛盾的组，供质检员优先抽查大面积重叠的候选。"""
    adj_by_id = {a["candidate_id"]: a for a in adjudications}
    watch: List[Dict[str, Any]] = []
    for group in sorted(groups, key=lambda g: (-g["max_pair_iou"], g["group_id"])):
        if not group["has_overlap_flag"] or group["has_category_contradiction"]:
            continue
        has_violation = any(
            "REJ_BOX_OVERLAP_EXCEEDED" in {r["reason_code"] for r in adj_by_id[cid]["rejection_reasons"]}
            for cid in group["member_candidate_ids"]
        )
        if has_violation:
            continue
        watch.append({
            "group_id": group["group_id"],
            "image_id": group["image_id"],
            "member_count": group["member_count"],
            "category_set": group["category_set"],
            "max_pair_iou": group["max_pair_iou"],
            "review_pair_iou_threshold": group["review_pair_iou_threshold"],
            "member_candidate_ids": group["member_candidate_ids"],
        })
    return watch
