"""Recall coverage-gap diagnosis for the technician-facing result."""

from __future__ import annotations

from typing import Any


GAP_LABELS = {
    "appearance_miss": "外观路未命中",
    "text_miss": "文本路未命中",
    "both_miss": "两路召回均未命中",
    "all_chains_broken": "两路召回配件的适配链全部断开",
    "insufficient": "完整链候选不足",
    "covered": "召回覆盖充分",
}

GAP_ACTIONS = {
    "appearance_miss": "重新更换查询图或补充外观签名后重试。",
    "text_miss": "补充工单描述中的机型、端盖类别和故障关键词。",
    "both_miss": "同时更换查询图并补充描述，避免两路都失去可用信号。",
    "all_chains_broken": "核对或更换机型、版本约束，并检查关系表快照。",
    "insufficient": "扩大召回范围或核对关系表是否缺少有效适配记录。",
    "covered": "可按完整链候选的推荐顺序继续复核订购。",
}


def _route_map(
    results: list[dict[str, Any]],
    route_name: str,
) -> dict[str, dict[str, Any]]:
    return {item["accessory_id"]: item for item in results}


def diagnose_coverage(
    appearance_results: list[dict[str, Any]],
    text_results: list[dict[str, Any]],
    candidates: list[dict[str, Any]],
    *,
    min_recommendations: int = 2,
) -> dict[str, Any]:
    appearance_map = _route_map(appearance_results, "appearance")
    text_map = _route_map(text_results, "text")
    candidate_map = {item["accessory_id"]: item for item in candidates}
    all_ids = set(appearance_map) | set(text_map) | set(candidate_map)
    appearance_hit = bool(appearance_map)
    text_hit = bool(text_map)

    accessories: list[dict[str, Any]] = []
    for accessory_id in all_ids:
        appearance = appearance_map.get(accessory_id)
        text = text_map.get(accessory_id)
        candidate = candidate_map.get(accessory_id)
        if appearance and text:
            recalled_by = "both"
        elif appearance:
            recalled_by = "appearance"
        elif text:
            recalled_by = "text"
        else:
            recalled_by = "none"
        validation = candidate.get("validation", {}) if candidate else {}
        best_ranks = [
            item["rank"]
            for item in (appearance, text)
            if item is not None and item.get("rank") is not None
        ]
        accessories.append(
            {
                "accessory_id": accessory_id,
                "appearance_rank": appearance.get("rank") if appearance else None,
                "appearance_score": appearance.get("score") if appearance else None,
                "text_rank": text.get("rank") if text else None,
                "text_score": text.get("score") if text else None,
                "recalled_by": recalled_by,
                "dual_route": bool(appearance and text),
                "best_route_rank": min(best_ranks) if best_ranks else None,
                "chain_status": validation.get("chain_status"),
                "chain_status_label": validation.get("chain_status_label"),
                "is_complete": bool(validation.get("is_complete", False)),
            }
        )
    accessories.sort(
        key=lambda item: (
            item["best_route_rank"] is None,
            item["best_route_rank"] or 10**9,
            item["accessory_id"],
        )
    )
    route_ranks = {
        item["accessory_id"]: {
            "appearance_rank": item["appearance_rank"],
            "text_rank": item["text_rank"],
            "recalled_by": item["recalled_by"],
            "chain_status": item["chain_status"],
            "chain_status_label": item["chain_status_label"],
        }
        for item in accessories
    }

    complete_ids = [
        item["accessory_id"] for item in candidates if item.get("validation", {}).get("is_complete")
    ]
    broken_ids = [
        item["accessory_id"] for item in candidates if not item.get("validation", {}).get("is_complete")
    ]
    gaps: list[str] = []
    if not appearance_hit:
        gaps.append("appearance_miss")
    if not text_hit:
        gaps.append("text_miss")
    if candidates and not complete_ids:
        gaps.append("all_chains_broken")
    if complete_ids and len(complete_ids) < min_recommendations:
        gaps.append("insufficient")
    if not candidates and not appearance_hit and not text_hit:
        primary_gap = "both_miss"
    elif not appearance_hit:
        primary_gap = "appearance_miss"
    elif not text_hit:
        primary_gap = "text_miss"
    elif not complete_ids:
        primary_gap = "all_chains_broken"
    elif len(complete_ids) < min_recommendations:
        primary_gap = "insufficient"
    else:
        primary_gap = "covered"

    if primary_gap == "both_miss":
        pass
    elif not candidates and "appearance_miss" in gaps and "text_miss" in gaps:
        primary_gap = "both_miss"

    if primary_gap == "covered":
        gaps = []
    elif primary_gap == "both_miss":
        gaps = ["both_miss"]
    elif primary_gap not in gaps:
        gaps.insert(0, primary_gap)

    actions = [GAP_ACTIONS[gap] for gap in gaps if gap in GAP_ACTIONS]
    broken_chain_categories = sorted(
        {
            item["chain_status"]
            for item in accessories
            if item["chain_status"] and not item["is_complete"]
        }
    )
    return {
        "status": primary_gap,
        "label": GAP_LABELS[primary_gap],
        "appearance_hit": appearance_hit,
        "text_hit": text_hit,
        "dual_route_hit": appearance_hit and text_hit,
        "final_candidate_count": len(candidates),
        "complete_candidate_count": len(complete_ids),
        "broken_candidate_count": len(broken_ids),
        "complete_candidate_ids": complete_ids,
        "broken_candidate_ids": broken_ids,
        "all_chains_broken": bool(candidates) and not complete_ids,
        "insufficient_candidates": bool(complete_ids) and len(complete_ids) < min_recommendations,
        "min_recommendations": min_recommendations,
        "appearance_recalled_count": len(appearance_map),
        "text_recalled_count": len(text_map),
        "gaps": gaps,
        "recommended_actions": actions,
        "recommendation": " ".join(actions) if actions else GAP_ACTIONS["covered"],
        "route_ranks": route_ranks,
        "broken_chain_categories": broken_chain_categories,
        "accessories": accessories,
    }
