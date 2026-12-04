"""用图像内嵌缺陷真值（GT）核对候选接受率与拒绝理由是否匹配。

这是任务验收口径的独立核对层：裁决仍只依据配置规则与预标注参考，
本模块只读内嵌真值，量化“接受的候选是否对应真实缺陷”以及
“每条拒绝理由是否与真值/规则事实一致”。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .geometry import center_in_box, iou_xyxy


def _match_gt(candidate: Dict[str, Any], truth: Dict[str, Any], iou_min: float, center_fallback: bool) -> Optional[Dict[str, Any]]:
    best = None
    best_iou = -1.0
    for defect in truth["defects"]:
        iou = iou_xyxy(candidate["bbox_xyxy"], defect["bbox_xyxy"])
        if iou > best_iou:
            best_iou = iou
            best = defect
    if best is None:
        return None
    same_category = best["category"] == candidate["category"]
    matched = same_category and best_iou >= iou_min
    kind = "iou"
    if not matched and same_category and center_fallback:
        cx = (candidate["bbox_xyxy"][0] + candidate["bbox_xyxy"][2]) / 2
        cy = (candidate["bbox_xyxy"][1] + candidate["bbox_xyxy"][3]) / 2
        if center_in_box((cx, cy), best["bbox_xyxy"]):
            matched = True
            kind = "center_fallback"
    if not matched:
        return None
    return {"defect": best, "iou": round(float(best_iou), 4), "match_kind": kind}


def _nearest_gt_any_category(candidate: Dict[str, Any], truth: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    best = None
    best_iou = -1.0
    for defect in truth["defects"]:
        iou = iou_xyxy(candidate["bbox_xyxy"], defect["bbox_xyxy"])
        if iou > best_iou:
            best_iou = iou
            best = defect
    if best is None or best_iou <= 0.0:
        return None
    return {"defect": best, "iou": round(float(best_iou), 4)}


def evaluate_against_gt(
    cfg: Dict[str, Any],
    inputs: List[Dict[str, Any]],
    candidates: List[Dict[str, Any]],
    adjudications: List[Dict[str, Any]],
) -> Dict[str, Any]:
    eval_cfg = cfg["evaluation"]
    iou_min = float(eval_cfg["gt_iou_match"])
    center_fallback = bool(eval_cfg.get("gt_center_fallback", True))
    truth_by_image = {item["image_id"]: item["truth"] for item in inputs}
    adj_by_id = {a["candidate_id"]: a for a in adjudications}

    rows: List[Dict[str, Any]] = []
    accepted_valid = 0
    accepted_total = 0
    reason_consistent = 0
    rejected_total = 0
    gt_coverage: Dict[str, Dict[str, Any]] = {}
    for category, zh in cfg["category_catalog"].items():
        gt_coverage[category] = {"category_zh": zh["zh"], "gt_defects": 0, "covered_defects": 0, "uncovered_defect_ids": []}
    for item in inputs:
        for defect in item["truth"]["defects"]:
            gt_coverage[defect["category"]]["gt_defects"] += 1

    covered_defect_ids = set()
    for candidate in candidates:
        cid = candidate["candidate_id"]
        truth = truth_by_image[candidate["image_id"]]
        adj = adj_by_id[cid]
        gt_match = _match_gt(candidate, truth, iou_min, center_fallback)
        nearest = _nearest_gt_any_category(candidate, truth)
        row = {
            "candidate_id": cid,
            "image_id": candidate["image_id"],
            "candidate_category": candidate["category"],
            "decision": adj["decision"],
            "primary_reason_code": adj["primary_reason_code"],
            "gt_match": None,
            "gt_nearest": None,
            "reason_consistent": None,
            "consistency_note": "",
        }
        if gt_match:
            d = gt_match["defect"]
            row["gt_match"] = {
                "defect_id": d["defect_id"],
                "category": d["category"],
                "severity": d["severity"],
                "iou": gt_match["iou"],
                "match_kind": gt_match["match_kind"],
                "degenerate_tags": d.get("degenerate_tags", []),
            }
            if adj["decision"] == "accept":
                covered_defect_ids.add(d["defect_id"])
        if nearest:
            row["gt_nearest"] = {"defect_id": nearest["defect"]["defect_id"], "category": nearest["defect"]["category"], "iou": nearest["iou"]}

        if adj["decision"] == "accept":
            accepted_total += 1
            if gt_match is not None:
                accepted_valid += 1
        else:
            rejected_total += 1
            code = adj["primary_reason_code"]
            consistent, note = _check_rejection_consistency(code, adj, candidate, gt_match, nearest, cfg)
            row["reason_consistent"] = bool(consistent)
            row["consistency_note"] = note
            if consistent:
                reason_consistent += 1
        rows.append(row)

    for item in inputs:
        for defect in item["truth"]["defects"]:
            bucket = gt_coverage[defect["category"]]
            if defect["defect_id"] in covered_defect_ids:
                bucket["covered_defects"] += 1
            else:
                bucket["uncovered_defect_ids"].append(defect["defect_id"])
    for bucket in gt_coverage.values():
        total = bucket["gt_defects"]
        bucket["coverage_rate"] = round(bucket["covered_defects"] / total, 4) if total else None

    precision = round(accepted_valid / accepted_total, 4) if accepted_total else None
    reason_rate = round(reason_consistent / rejected_total, 4) if rejected_total else None
    embedded_ok = all(item.get("embedded_truth_ok", False) for item in inputs)
    checks = {
        "embedded_truth_in_png_ok": embedded_ok,
        "accepted_precision_ge_min": (precision is not None and precision >= float(eval_cfg["accept_precision_min"])),
        "rejection_reason_consistency_ge_min": (reason_rate is not None and reason_rate >= float(eval_cfg["reason_consistency_min"])),
    }
    checks["overall_pass"] = all(checks.values())
    return {
        "evaluation_name": "ground_truth_cross_check",
        "seed": int(cfg["seed"]),
        "match_config": {"gt_iou_match": iou_min, "gt_center_fallback": center_fallback},
        "totals": {
            "images": len(inputs),
            "gt_defects": sum(b["gt_defects"] for b in gt_coverage.values()),
            "candidates": len(candidates),
            "accepted": accepted_total,
            "accepted_matching_gt": accepted_valid,
            "rejected": rejected_total,
            "rejection_reason_consistent": reason_consistent,
        },
        "accepted_precision_against_gt": precision,
        "rejection_reason_consistency_rate": reason_rate,
        "gt_coverage_by_true_category": gt_coverage,
        "per_candidate_checks": rows,
        "thresholds": {
            "accept_precision_min": float(eval_cfg["accept_precision_min"]),
            "reason_consistency_min": float(eval_cfg["reason_consistency_min"]),
        },
        "checks": checks,
    }


def _check_rejection_consistency(
    code: Optional[str],
    adj: Dict[str, Any],
    candidate: Dict[str, Any],
    gt_match: Optional[Dict[str, Any]],
    nearest: Optional[Dict[str, Any]],
    cfg: Dict[str, Any],
) -> tuple[bool, str]:
    evidence = adj["rejection_reasons"][0]["evidence"] if adj["rejection_reasons"] else {}
    if code == "REJ_LOW_CONFIDENCE":
        floor = float(evidence.get("required_min_confidence", 0.0))
        actual = float(evidence.get("confidence_value", candidate["confidence"]))
        fact_ok = actual < floor
        if gt_match is not None:
            tags = gt_match["defect"].get("degenerate_tags", [])
            note = f"置信度 {actual:.3f} 低于下限 {floor:.2f}；对应真值 {gt_match['defect']['defect_id']}（退化标记 {tags}）"
        else:
            note = f"置信度 {actual:.3f} 低于下限 {floor:.2f}，且无同类真值匹配（弱簇/噪声）"
        return fact_ok, note
    if code == "REJ_CATEGORY_MISMATCH":
        ref_cat = evidence.get("reference_category")
        cand_cat = evidence.get("candidate_category", candidate["category"])
        fact_ok = ref_cat is not None and ref_cat != cand_cat
        gt_note = ""
        if nearest is not None and nearest["defect"]["category"] != cand_cat:
            gt_note = (f"；真值最近邻 {nearest['defect']['defect_id']} 类别为 "
                       f"{nearest['defect']['category']}（IoU={nearest['iou']}）佐证类别冲突")
        return fact_ok, f"候选类别 {cand_cat} 与参考框 {evidence.get('matched_ref_box_id')} 类别 {ref_cat} 不符{gt_note}"
    if code == "REJ_NO_REFERENCE":
        unsupported = gt_match is None
        return unsupported, "候选未匹配参考框且无同类别真值匹配，属于无真值支撑的候选簇"
    if code == "REJ_BOX_OVERLAP_EXCEEDED":
        actual_iou = float(evidence.get("actual_max_iou", 0.0))
        limit = float(evidence.get("allowed_max_iou", 1.0))
        fact_ok = actual_iou > limit
        return fact_ok, f"与对等候选 {evidence.get('peer_candidate_id')} IoU={actual_iou:.3f} 超过上限 {limit:.2f}"
    return False, f"未知拒绝理由编号 {code}"
