"""融合评分、Top-k 裁剪与等权基线位置变动归因。"""
from __future__ import annotations
from typing import Any, Optional

from . import DEFAULT_TOP_K, FIELD_ORDER


def resolve_top_k(requested: Any, candidate_count: int) -> dict[str, Any]:
    """声明的裁剪规则：

    - 非整数 / None 之外的非法值 / k<1：回退默认 Top-5，并记录 invalid_k；
    - k > 候选数：裁剪到候选数，并记录 k_exceeds_candidate_count。
    """
    reasons: list[str] = []
    raw_requested = requested
    if requested is None:
        requested = DEFAULT_TOP_K
    if isinstance(requested, bool) or not isinstance(requested, int):
        reasons.append("invalid_k_non_integer")
        requested = DEFAULT_TOP_K
    if requested < 1:
        reasons.append("invalid_k_below_1")
        requested = DEFAULT_TOP_K
    effective = max(0, min(int(requested), candidate_count))
    clipped = int(requested) > candidate_count
    if clipped:
        reasons.append("k_exceeds_candidate_count")
    return {
        "requested": raw_requested,
        "resolved_requested": int(requested),
        "candidate_count": candidate_count,
        "effective": effective,
        "clipped": bool(clipped),
        "clipped_fact_recorded": bool(reasons),
        "reasons": reasons,
        "declared_rule": ("非法 k（非整数或 <1）回退默认 k=5；k 超过候选数时裁剪为候选数；"
                          "所有裁剪/回退事实写入 top_k_policy"),
    }


def _order_by_score(ids: list[str], score_fn) -> list[str]:
    indexed = list(range(len(ids)))
    indexed.sort(key=lambda index: (-float(score_fn(ids[index])), ids[index]))
    return [ids[index] for index in indexed]


def equal_weight_order(bundle: dict[str, Any]) -> list[str]:
    """固定四字段等权（各 0.25）基线排序；未激活字段分量为中性 0.5（常数）。"""
    matrix = bundle["scores_matrix"]
    ids = bundle["clip_ids"]

    def eq_score(clip_id: str) -> float:
        index = ids.index(clip_id)
        return sum(matrix[field][index] for field in FIELD_ORDER) / len(FIELD_ORDER)

    return _order_by_score(ids, eq_score)


def fused_order(bundle: dict[str, Any], weight_map: dict[str, float]) -> list[dict[str, Any]]:
    matrix = bundle["scores_matrix"]
    ids = bundle["clip_ids"]
    entries = []
    for index, clip_id in enumerate(ids):
        components = {field: float(matrix[field][index]) for field in FIELD_ORDER}
        total = sum(weight_map[field] * components[field] for field in FIELD_ORDER)
        entries.append({"clip_id": clip_id, "total_score": round(total, 8),
                        "components": components})
    entries.sort(key=lambda entry: (-entry["total_score"], entry["clip_id"]))
    for rank, entry in enumerate(entries, start=1):
        entry["rank"] = rank
    return entries


def attribute_shifts(
    fused_entries: list[dict[str, Any]],
    equal_order: list[str],
    weight_map: dict[str, float],
    active_fields: Optional[list[str]] = None,
) -> list[dict[str, Any]]:
    """对相对等权基线位置变动的片段标注驱动字段与该字段分量差值。"""
    equal_rank = {clip_id: rank for rank, clip_id in enumerate(equal_order, start=1)}
    driver_fields = active_fields or list(FIELD_ORDER)
    shifts: list[dict[str, Any]] = []
    for entry in fused_entries:
        clip_id = entry["clip_id"]
        fused_rank = entry["rank"]
        eq_rank = equal_rank[clip_id]
        if fused_rank == eq_rank:
            continue
        contributions = {}
        deltas = {}
        for field in FIELD_ORDER:
            component = entry["components"][field]
            fused_contrib = weight_map[field] * component
            equal_contrib = 0.25 * component
            contributions[field] = {
                "component": round(component, 6),
                "fused_weight": round(weight_map[field], 10),
                "equal_weight": 0.25,
                "fused_contribution": round(fused_contrib, 8),
                "equal_contribution": round(equal_contrib, 8),
                "weighted_delta": round(fused_contrib - equal_contrib, 8),
            }
            deltas[field] = abs(fused_contrib - equal_contrib)
        driver = max(driver_fields, key=lambda field: deltas[field])
        shifts.append({
            "clip_id": clip_id,
            "fused_rank": fused_rank,
            "equal_rank": eq_rank,
            "rank_delta": eq_rank - fused_rank,
            "moved_up": fused_rank < eq_rank,
            "driver_field": driver,
            "driver_eligible_fields": driver_fields,
            "driver_field_zh": {"stroke": "泳姿标签", "cycle": "动作周期编号",
                                 "split": "分段计时", "cadence_turn": "划频与转身标记"}[driver],
            "driver_component": entry["components"][driver],
            "driver_weight_fused": round(weight_map[driver], 10),
            "driver_weight_equal": 0.25,
            "driver_component_delta_vs_equal_weighting": contributions[driver]["weighted_delta"],
            "contribution_account": contributions,
            "total_score": entry["total_score"],
        })
    shifts.sort(key=lambda item: (item["fused_rank"], item["clip_id"]))
    return shifts


def build_ranking_account(
    parsed: dict[str, Any],
    bundle: dict[str, Any],
    weight_account: dict[str, Any],
    top_k_requested: Any = DEFAULT_TOP_K,
) -> dict[str, Any]:
    policy = resolve_top_k(top_k_requested, len(bundle["clip_ids"]))
    weight_map = weight_account["weight_map"]
    equal_order = equal_weight_order(bundle)
    fused_entries = fused_order(bundle, weight_map)
    active_fields = [field for field in FIELD_ORDER
                     if bundle["provenance"].get(field, {}).get("active")]
    shifts = attribute_shifts(fused_entries, equal_order, weight_map, active_fields)
    k = policy["effective"]
    top_k = [
        {"rank": entry["rank"], "clip_id": entry["clip_id"],
         "total_score": entry["total_score"], "components": entry["components"]}
        for entry in fused_entries[:k]
    ]
    return {
        "query_id": parsed.get("query_id"),
        "raw_text": parsed.get("raw_text", ""),
        "status": "ok",
        "top_k_policy": policy,
        "top_k": top_k,
        "ranking": fused_entries,
        "equal_weight_ranking": equal_order,
        "shift_count": len(shifts),
        "shifts": shifts,
        "weight_map": weight_map,
    }
