"""逐查询排序指标与低置信查询清单。

指标（人工等级 0..3，相关阈值 grade>=1）：
Precision@k / Recall@k / Hit@k / MRR / NDCG@k / AP@k。
低置信规则（可被独立脚本按同样常量复算）：
若融合排序第 1 名片段的人工等级比全候选最佳等级低至少
``LOW_CONFIDENCE_GRADE_GAP`` 级，或 Top-k 内没有任何 grade>=1 命中，
则该查询进入低置信清单，条目带查询主导字段及其头名分量。
"""
from __future__ import annotations
import math
from typing import Any, Optional

from . import FIELD_ORDER, FIELD_ZH, LOW_CONFIDENCE_GRADE_GAP


def _dcg(grades: list[int], k: int) -> float:
    total = 0.0
    for rank, grade in enumerate(grades[:k], start=1):
        gain = (2 ** int(grade)) - 1
        total += gain / math.log2(rank + 1)
    return total


def compute_query_metrics(
    labels: dict[str, int],
    order: list[str],
    k: int,
    relevance_threshold: int = 1,
) -> dict[str, float]:
    """labels: clip_id -> 人工等级；order: 融合全量排序 clip_id。"""
    k = max(1, min(int(k), len(order)))
    ranked_grades = [int(labels.get(clip_id, 0)) for clip_id in order]
    topk_grades = ranked_grades[:k]
    relevant_total = sum(1 for grade in labels.values() if int(grade) >= relevance_threshold)
    topk_relevant = sum(1 for grade in topk_grades if grade >= relevance_threshold)

    precision_at_k = topk_relevant / k if k else 0.0
    recall_at_k = topk_relevant / relevant_total if relevant_total else 0.0
    hit_at_k = 1.0 if topk_relevant > 0 else 0.0

    first_rel_rank: Optional[int] = None
    for rank, grade in enumerate(ranked_grades, start=1):
        if grade >= relevance_threshold:
            first_rel_rank = rank
            break
    mrr = 1.0 / first_rel_rank if first_rel_rank else 0.0

    dcg = _dcg(ranked_grades, k)
    ideal_grades = sorted((int(g) for g in labels.values()), reverse=True)
    idcg = _dcg(ideal_grades, k)
    ndcg_at_k = dcg / idcg if idcg > 0 else 0.0

    # AP@k：在 Top-k 截断内按相关位置累计精度
    ap_sum = 0.0
    hits = 0
    for rank, grade in enumerate(topk_grades, start=1):
        if grade >= relevance_threshold:
            hits += 1
            ap_sum += hits / rank
    ap_at_k = ap_sum / relevant_total if relevant_total else 0.0

    return {
        "k": k,
        "precision_at_k": round(precision_at_k, 6),
        "recall_at_k": round(recall_at_k, 6),
        "hit_at_k": round(hit_at_k, 6),
        "mrr": round(mrr, 6),
        "ndcg_at_k": round(ndcg_at_k, 6),
        "ap_at_k": round(ap_at_k, 6),
        "relevant_total": relevant_total,
        "topk_relevant": topk_relevant,
        "first_relevant_rank": first_rel_rank or 0,
    }


def build_low_confidence_entry(
    query_id: str,
    raw_text: str,
    labels: dict[str, int],
    order: list[str],
    clip_components_by_id: dict[str, dict[str, Any]],
    weight_rows: list[dict[str, Any]],
    k: int,
    gap_threshold: int = LOW_CONFIDENCE_GRADE_GAP,
) -> Optional[dict[str, Any]]:
    if not labels or not order:
        return None
    top1_id = order[0]
    top1_grade = int(labels.get(top1_id, 0))
    grade_map = {clip_id: int(grade) for clip_id, grade in labels.items()}
    best_grade = max(grade_map.values())
    best_ids = sorted(clip_id for clip_id, grade in grade_map.items() if grade == best_grade)
    best_rank = next((rank for rank, clip_id in enumerate(order, start=1)
                      if grade_map.get(clip_id) == best_grade), None)
    first_rel_rank = next((rank for rank, clip_id in enumerate(order, start=1)
                           if grade_map.get(clip_id, 0) >= 1), None)
    grade_gap = best_grade - top1_grade

    reasons: list[str] = []
    if grade_gap >= gap_threshold:
        reasons.append(f"top1_grade_{top1_grade}_is_{grade_gap}_levels_below_best_{best_grade}")
    if first_rel_rank is None or first_rel_rank > k:
        reasons.append("no_relevant_grade_ge1_in_topk")
    if not reasons:
        return None

    weight_map = {row["field"]: float(row["weight"]) for row in weight_rows}
    dominant_field = max(FIELD_ORDER, key=lambda field: weight_map.get(field, 0.0))
    top1_components = clip_components_by_id.get(top1_id, {}).get("scores", {})
    top1_subscores = clip_components_by_id.get(top1_id, {}).get("subscores")
    return {
        "query_id": query_id,
        "raw_text": raw_text,
        "rule": ("low_confidence_if_top1_human_grade_gap>=2_vs_best_candidate_grade "
                 "or_no_relevant_hit_in_topk"),
        "gap_threshold": gap_threshold,
        "k": k,
        "reasons": reasons,
        "top1_clip_id": top1_id,
        "top1_grade": top1_grade,
        "best_grade": best_grade,
        "best_grade_clip_ids": best_ids,
        "best_grade_rank_in_fused_order": best_rank,
        "first_relevant_rank": first_rel_rank or 0,
        "grade_gap": grade_gap,
        "dominant_field": dominant_field,
        "dominant_field_zh": FIELD_ZH[dominant_field],
        "dominant_weight": round(weight_map.get(dominant_field, 0.0), 6),
        "dominant_component_top1": top1_components.get(dominant_field),
        "top1_components": top1_components,
        "top1_subscores": top1_subscores,
    }


def summarize_metrics(per_query: list[dict[str, Any]]) -> dict[str, Any]:
    evaluated = [row for row in per_query if row.get("evaluated")]
    metric_keys = ["precision_at_k", "recall_at_k", "hit_at_k", "mrr", "ndcg_at_k", "ap_at_k"]
    summary: dict[str, Any] = {
        "labeled_query_count": len(evaluated),
        "total_query_account_count": len(per_query),
    }
    for key in metric_keys:
        values = [float(row["metrics"][key]) for row in evaluated if key in row.get("metrics", {})]
        summary[f"macro_{key}"] = round(sum(values) / len(values), 6) if values else 0.0
    low_conf = [row for row in evaluated if row.get("low_confidence")]
    summary["low_confidence_query_count"] = len(low_conf)
    summary["low_confidence_query_ids"] = [row["query_id"] for row in low_conf]
    return summary
