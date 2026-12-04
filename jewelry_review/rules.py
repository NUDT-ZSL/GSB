"""复检规则引擎：解析配置中的规则，对每个候选逐条判定通过/违反。

三条内置规则类型：
- ``confidence_floor``：候选置信度不得低于全局/类别下限；
- ``reference_category_match``：候选必须空间匹配到预标注参考框，且类别一致；
- ``overlap_upper_limit_group_peers``：同组候选两两 IoU 不得超过按候选类别
  设定的重叠上限（用于识别过度重叠/重复框与冲突框）。

每条判定都携带可回溯证据：实际数值、阈值、对照参考框标识或对等候选标识。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .geometry import center_in_box, iou_xyxy


def match_reference_box(
    candidate_box: List[int],
    reference_boxes: List[Dict[str, Any]],
    match_iou_min: float,
    center_fallback: bool = True,
    center_fallback_max_side_px: float = 90.0,
) -> Optional[Dict[str, Any]]:
    """返回与候选框最匹配的参考框（含 IoU 与匹配方式）；无匹配返回 None。"""
    best: Optional[Dict[str, Any]] = None
    best_iou = -1.0
    for ref in reference_boxes:
        ref_box = ref["bbox_xyxy"]
        iou = iou_xyxy(candidate_box, ref_box)
        if iou > best_iou:
            best_iou = iou
            best = ref
    if best is None:
        return None
    matched = best_iou >= float(match_iou_min)
    match_kind = "iou"
    if not matched and center_fallback:
        long_side = max(candidate_box[2] - candidate_box[0], candidate_box[3] - candidate_box[1])
        if long_side > float(center_fallback_max_side_px):
            return None
        cx = (candidate_box[0] + candidate_box[2]) / 2.0
        cy = (candidate_box[1] + candidate_box[3]) / 2.0
        rcx = (best["bbox_xyxy"][0] + best["bbox_xyxy"][2]) / 2.0
        rcy = (best["bbox_xyxy"][1] + best["bbox_xyxy"][3]) / 2.0
        if center_in_box((cx, cy), best["bbox_xyxy"]) or (
            center_in_box((rcx, rcy), candidate_box) and long_side <= float(center_fallback_max_side_px)
        ):
            matched = True
            match_kind = "center_fallback"
    if not matched:
        return None
    return {"ref": best, "iou": round(float(best_iou), 4), "match_kind": match_kind}


def _rule_by_id(cfg: Dict[str, Any], rule_id: str) -> Dict[str, Any]:
    for rule in cfg["rules"]:
        if rule["rule_id"] == rule_id:
            return rule
    raise KeyError(rule_id)


def evaluate_rules(
    candidates: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    references_by_image: Dict[str, Dict[str, Any]],
    cfg: Dict[str, Any],
) -> Dict[str, Any]:
    cand_by_id: Dict[str, Dict[str, Any]] = {c["candidate_id"]: c for c in candidates}
    group_by_id = {g["group_id"]: g for g in groups}
    group_members: Dict[str, List[str]] = {g["group_id"]: list(g["member_candidate_ids"]) for g in groups}

    checks_by_candidate: Dict[str, List[Dict[str, Any]]] = {c["candidate_id"]: [] for c in candidates}
    matrix: Dict[str, Dict[str, str]] = {}

    for candidate in candidates:
        cid = candidate["candidate_id"]
        matrix[cid] = {}
        image_refs = references_by_image.get(candidate["image_id"], {"boxes": []})["boxes"]

        for rule in cfg["rules"]:
            if not rule.get("enabled", True):
                matrix[cid][rule["rule_id"]] = "disabled"
                continue
            rtype = rule["rule_type"]
            check = {"rule_id": rule["rule_id"], "rule_type": rtype, "title": rule["title"], "passed": True}

            if rtype == "confidence_floor":
                params = rule["params"]
                floors = params.get("by_category", {})
                threshold = float(floors.get(candidate["category"], params["default_min_confidence"]))
                actual = float(candidate["confidence"])
                check["passed"] = actual >= threshold - 1e-9
                check["reason_code"] = rule["reason_code"] if not check["passed"] else None
                check["evidence"] = {
                    "confidence_value": actual,
                    "required_min_confidence": threshold,
                    "candidate_category": candidate["category"],
                    "shortfall": round(max(0.0, threshold - actual), 4),
                }
                check["message"] = (
                    f"置信度 {actual:.3f} {'≥' if check['passed'] else '<'} 类别下限 {threshold:.2f}"
                )

            elif rtype == "reference_category_match":
                params = rule["params"]
                match = match_reference_box(
                    candidate["bbox_xyxy"],
                    image_refs,
                    float(params["match_iou_min"]),
                    bool(params.get("center_fallback", True)),
                    float(params.get("center_fallback_max_side_px", 90)),
                )
                if match is None:
                    check["passed"] = False
                    check["reason_code"] = rule.get("no_reference_reason_code", "REJ_NO_REFERENCE")
                    check["evidence"] = {
                        "candidate_category": candidate["category"],
                        "candidate_bbox_xyxy": candidate["bbox_xyxy"],
                        "match_iou_min": float(params["match_iou_min"]),
                        "available_reference_boxes": [r["ref_box_id"] for r in image_refs],
                    }
                    check["message"] = "候选框位未匹配到任何预标注参考框"
                else:
                    ref = match["ref"]
                    iou = match["iou"]
                    if ref["category"] == candidate["category"]:
                        check["passed"] = True
                        check["evidence"] = {
                            "matched_ref_box_id": ref["ref_box_id"],
                            "reference_category": ref["category"],
                            "candidate_category": candidate["category"],
                            "iou_with_reference": iou,
                            "match_kind": match["match_kind"],
                        }
                        check["message"] = f"类别一致，匹配参考框 {ref['ref_box_id']}（IoU={iou:.3f}）"
                    else:
                        check["passed"] = False
                        check["reason_code"] = rule["reason_code"]
                        check["evidence"] = {
                            "matched_ref_box_id": ref["ref_box_id"],
                            "reference_category": ref["category"],
                            "reference_category_zh": ref.get("category_zh", ""),
                            "candidate_category": candidate["category"],
                            "candidate_category_zh": cfg["category_catalog"][candidate["category"]]["zh"],
                            "iou_with_reference": iou,
                            "match_kind": match["match_kind"],
                        }
                        check["message"] = (
                            f"类别不符：候选 {candidate['category']} vs 参考框 "
                            f"{ref['ref_box_id']} 的 {ref['category']}（IoU={iou:.3f}）"
                        )

            elif rtype == "overlap_upper_limit_group_peers":
                params = rule["params"]
                limits = params.get("max_iou_by_category", {})
                limit = float(limits.get(candidate["category"], params["default_max_iou"]))
                group_id = candidate.get("group_id")
                peers = [member_id for member_id in group_members.get(group_id, []) if member_id != cid]
                worst = None
                worst_iou = -1.0
                for peer_id in peers:
                    peer = cand_by_id[peer_id]
                    iou = iou_xyxy(candidate["bbox_xyxy"], peer["bbox_xyxy"])
                    if iou > worst_iou:
                        worst_iou = iou
                        worst = peer
                if worst is None or worst_iou <= limit + 1e-9:
                    check["passed"] = True
                    check["evidence"] = {
                        "category": candidate["category"],
                        "max_peer_iou": round(float(worst_iou if worst is not None else 0.0), 4),
                        "allowed_max_iou": limit,
                        "peer_candidate_id": worst["candidate_id"] if worst else None,
                        "peer_category": worst["category"] if worst else None,
                    }
                    check["message"] = (
                        f"组内最大框位 IoU={worst_iou:.3f} ≤ {candidate['category']} 上限 {limit:.2f}"
                        if worst is not None else "组内无其他候选，无重叠"
                    )
                else:
                    check["passed"] = False
                    check["reason_code"] = rule["reason_code"]
                    check["evidence"] = {
                        "category": candidate["category"],
                        "actual_max_iou": round(float(worst_iou), 4),
                        "allowed_max_iou": limit,
                        "excess_iou": round(float(worst_iou - limit), 4),
                        "peer_candidate_id": worst["candidate_id"],
                        "peer_category": worst["category"],
                        "peer_bbox_xyxy": worst["bbox_xyxy"],
                        "group_id": group_id,
                    }
                    check["message"] = (
                        f"框位重叠超限：与 {worst['candidate_id']} IoU={worst_iou:.3f} "
                        f"> {candidate['category']} 上限 {limit:.2f}"
                    )
            else:
                check["passed"] = False
                check["message"] = f"未知规则类型: {rtype}"
                check["reason_code"] = "REJ_UNKNOWN_RULE"

            checks_by_candidate[cid].append(check)
            matrix[cid][rule["rule_id"]] = "pass" if check["passed"] else "violate"

    rule_summary = []
    for rule in cfg["rules"]:
        rid = rule["rule_id"]
        passed = sum(1 for cid in matrix if matrix[cid].get(rid) == "pass")
        violated = sum(1 for cid in matrix if matrix[cid].get(rid) == "violate")
        disabled = sum(1 for cid in matrix if matrix[cid].get(rid) == "disabled")
        rule_summary.append({
            "rule_id": rid,
            "rule_type": rule["rule_type"],
            "title": rule["title"],
            "enabled": rule.get("enabled", True),
            "candidates_passed": passed,
            "candidates_violated": violated,
            "candidates_disabled": disabled,
        })

    return {
        "checks_by_candidate": checks_by_candidate,
        "matrix": matrix,
        "rule_summary": rule_summary,
    }
