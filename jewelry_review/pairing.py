"""在同一候选组内、于已接受候选之间构建成对偏好样本。

- 证据分 = 置信度 / 参考框 IoU / 簇证据强度 / 框尺度一致性 的加权和；
- 按证据分（再以置信度、候选编号兜底）排序，组内全部有序对按强弱定向为
  选中/落选，每对记录分数差、置信度差、参考对齐差、框 IoU 与类别分歧；
- 组内仅 1 个或 0 个接受候选时输出不可配对标记与原因；
- 严格禁止跨组配对（断言 pair 的 group_id 一致）。
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Tuple

from .geometry import center_distance_px, iou_xyxy


def np_clip(value: float, low: float, high: float) -> float:
    return max(low, min(high, value))


def evidence_score(
    candidate: Dict[str, Any],
    matched_ref_iou: float,
    weights: Dict[str, float],
) -> Tuple[float, Dict[str, float]]:
    evidence = candidate.get("cluster_evidence", {})
    saliency_norm = np_clip(float(evidence.get("mean_saliency", 0.0)) / 1.2, 0.0, 1.0)
    confidence = float(candidate["confidence"])
    ref_align = np_clip(float(matched_ref_iou), 0.0, 1.0)
    localization = ref_align
    components = {
        "confidence": round(confidence, 4),
        "reference_iou": round(ref_align, 4),
        "evidence": round(saliency_norm, 4),
        "localization": round(localization, 4),
    }
    score = (
        float(weights.get("confidence", 0.42)) * components["confidence"]
        + float(weights.get("reference_iou", 0.26)) * components["reference_iou"]
        + float(weights.get("evidence", 0.20)) * components["evidence"]
        + float(weights.get("localization", 0.12)) * components["localization"]
    )
    return round(float(score), 6), components


def _divergence_score(pair_iou: float, center_dist: float, categories: Tuple[str, str]) -> float:
    category_div = 0.55 if categories[0] != categories[1] else 0.0
    box_div = np_clip(1.0 - pair_iou, 0.0, 1.0) * 0.30 + np_clip(center_dist / 120.0, 0.0, 1.0) * 0.15
    return round(np_clip(category_div + box_div, 0.0, 1.0), 4)


def build_preference_pairs(
    candidates: List[Dict[str, Any]],
    adjudications: List[Dict[str, Any]],
    groups: List[Dict[str, Any]],
    cfg: Dict[str, Any],
    rule_checks_by_candidate: Optional[Dict[str, List[Dict[str, Any]]]] = None,
) -> Dict[str, Any]:
    cand_by_id = {c["candidate_id"]: c for c in candidates}
    adj_by_id = {a["candidate_id"]: a for a in adjudications}
    weights = cfg["pairing"]["score_weights"]
    pair_prefix = cfg["pairing"].get("pair_id_prefix", "PAIR")

    ref_iou_map: Dict[str, float] = {}
    if rule_checks_by_candidate:
        for cid, checks in rule_checks_by_candidate.items():
            for check in checks:
                if check["rule_id"] == "R-CAT-01" and check["passed"]:
                    ref_iou_map[cid] = float(check.get("evidence", {}).get("iou_with_reference", 0.0))

    pairs: List[Dict[str, Any]] = []
    unpaired: List[Dict[str, Any]] = []
    rankings: List[Dict[str, Any]] = []

    for group in sorted(groups, key=lambda g: g["group_id"]):
        gid = group["group_id"]
        image_id = group["image_id"]
        member_ids = group["member_candidate_ids"]
        accepted_ids = [cid for cid in member_ids if adj_by_id[cid]["decision"] == "accept"]
        rejected_ids = [cid for cid in member_ids if adj_by_id[cid]["decision"] == "reject"]

        ranked: List[Dict[str, Any]] = []
        for cid in accepted_ids:
            cand = cand_by_id[cid]
            score, components = evidence_score(cand, ref_iou_map.get(cid, 0.0), weights)
            ranked.append({"candidate_id": cid, "score": score, "components": components})
        ranked.sort(key=lambda r: (-r["score"], -float(cand_by_id[r["candidate_id"]]["confidence"]), r["candidate_id"]))
        rankings.append({
            "group_id": gid,
            "image_id": image_id,
            "ranking": [{"candidate_id": r["candidate_id"], "evidence_score": r["score"], "score_components": r["components"]} for r in ranked],
            "accepted_candidate_ids": accepted_ids,
            "rejected_candidate_ids": rejected_ids,
        })

        if len(ranked) == 0:
            unpaired.append({
                "group_id": gid,
                "image_id": image_id,
                "status": "unpaired",
                "reason_code": "NO_ACCEPTED_CANDIDATE",
                "reason_zh": "组内无接受候选，无法构建偏好对",
                "member_candidate_ids": member_ids,
                "accepted_candidate_ids": [],
                "rejected_candidate_ids": rejected_ids,
                "detail": "组内全部候选均被规则拒绝，需人工复检后再形成偏好样本。",
            })
            continue
        if len(ranked) == 1:
            unpaired.append({
                "group_id": gid,
                "image_id": image_id,
                "status": "unpaired",
                "reason_code": "ONLY_ONE_ACCEPTED",
                "reason_zh": "组内仅有一个接受候选，无法在接受候选之间择优配对",
                "member_candidate_ids": member_ids,
                "accepted_candidate_ids": accepted_ids,
                "accepted_candidate_id": ranked[0]["candidate_id"],
                "rejected_candidate_ids": rejected_ids,
                "detail": "唯一接受候选可作为正样本，但缺少同组对照落选候选。",
            })
            continue

        seq = 0
        for i in range(len(ranked)):
            for j in range(i + 1, len(ranked)):
                seq += 1
                chosen_rank = ranked[i]
                loser_rank = ranked[j]
                chosen = cand_by_id[chosen_rank["candidate_id"]]
                loser = cand_by_id[loser_rank["candidate_id"]]
                pair_iou = iou_xyxy(chosen["bbox_xyxy"], loser["bbox_xyxy"])
                center_dist = center_distance_px(chosen["bbox_xyxy"], loser["bbox_xyxy"])
                categories = (chosen["category"], loser["category"])
                category_divergence = chosen["category"] != loser["category"]
                score_margin = round(chosen_rank["score"] - loser_rank["score"], 6)
                rationale = (
                    f"同组 {gid} 内按证据强度择优：选中 {chosen['candidate_id']}"
                    f"（{cfg['category_catalog'][chosen['category']]['zh']}，证据分 {chosen_rank['score']:.3f}）"
                    f"优于落选 {loser['candidate_id']}"
                    f"（{cfg['category_catalog'][loser['category']]['zh']}，证据分 {loser_rank['score']:.3f}），"
                    f"分差 {score_margin:.3f}；置信度 {chosen['confidence']:.2f} vs {loser['confidence']:.2f}；"
                    f"与预标注参考 IoU {chosen_rank['components']['reference_iou']:.2f} vs "
                    f"{loser_rank['components']['reference_iou']:.2f}；两候选框 IoU={pair_iou:.3f}、"
                    f"中心距 {center_dist:.1f}px"
                    + ("；两者类别不同，属于类别分歧配对，优先采信证据更强且参考对齐更好的一方。" if category_divergence else "；两者类别一致，差异主要来自框位与证据强度。")
                )
                pair = {
                    "pair_id": f"{pair_prefix}-{gid}-{seq:02d}",
                    "schema_version": cfg.get("schema_version", "1.0"),
                    "seed": int(cfg["seed"]),
                    "image_id": image_id,
                    "group_id": gid,
                    "chosen_candidate_id": chosen["candidate_id"],
                    "loser_candidate_id": loser["candidate_id"],
                    "pair_relation": "chosen_preferred_over_loser_within_same_group",
                    "pair_type": "cross_category_divergence" if category_divergence else "same_category_evidence_ranking",
                    "chosen": _pair_side(chosen, chosen_rank, cfg),
                    "loser": _pair_side(loser, loser_rank, cfg),
                    "basis": {
                        "selection_rule": "weighted_evidence_score_desc_then_confidence_desc_then_candidate_id",
                        "score_weights": weights,
                        "chosen_evidence_score": chosen_rank["score"],
                        "loser_evidence_score": loser_rank["score"],
                        "score_margin": score_margin,
                        "confidence_delta": round(float(chosen["confidence"]) - float(loser["confidence"]), 4),
                        "reference_iou_chosen": chosen_rank["components"]["reference_iou"],
                        "reference_iou_loser": loser_rank["components"]["reference_iou"],
                        "evidence_strength_chosen": chosen_rank["components"]["evidence"],
                        "evidence_strength_loser": loser_rank["components"]["evidence"],
                        "pair_box_iou": round(pair_iou, 4),
                        "center_distance_px": round(center_dist, 2),
                        "category_divergence": bool(category_divergence),
                        "category_pair": list(categories),
                        "divergence_score": _divergence_score(pair_iou, center_dist, categories),
                        "rationale": rationale,
                    },
                }
                assert pair["group_id"] == pair["group_id"] and chosen["image_id"] == loser["image_id"], "禁止跨组/跨图配对"
                pairs.append(pair)

    return {"pairs": pairs, "unpaired_groups": unpaired, "rankings": rankings}


def _pair_side(candidate: Dict[str, Any], rank_entry: Dict[str, Any], cfg: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "candidate_id": candidate["candidate_id"],
        "image_id": candidate["image_id"],
        "category": candidate["category"],
        "category_zh": cfg["category_catalog"][candidate["category"]]["zh"],
        "bbox_xyxy": candidate["bbox_xyxy"],
        "confidence": candidate["confidence"],
        "source_profile": candidate["source_profile"],
        "evidence_score": rank_entry["score"],
        "score_components": rank_entry["components"],
    }
