"""Label-based ranking evaluation using only the standard library."""

from __future__ import annotations

import math
from typing import Dict, List, Optional, Sequence

from .text_utils import round_score


def evaluate_results(
    results: Sequence[dict],
    labels: Dict[str, Dict[str, int]],
    *,
    relevant_grade: int = 2,
    top_k: int = 5,
) -> dict:
    per_request: List[dict] = []
    metrics: Dict[str, List[float]] = {
        "precision_at_k": [],
        "recall_at_k": [],
        "ndcg_at_k": [],
        "mrr": [],
    }
    for result in results:
        request_id = result["request_id"]
        grades = labels.get(request_id, {})
        relevant = sorted(
            cid for cid, grade in grades.items() if grade >= relevant_grade
        )
        ranked_ids = [candidate["course_id"] for candidate in result.get("candidates", [])]
        top_ids = ranked_ids[:top_k]
        hits = [cid for cid in top_ids if cid in set(relevant)]
        precision = len(hits) / top_k if top_k else 0.0
        recall = len(hits) / len(relevant) if relevant else 0.0
        ndcg = ndcg_at_k(ranked_ids, grades, top_k)
        mrr = reciprocal_rank(ranked_ids, set(relevant))
        metrics["precision_at_k"].append(precision)
        metrics["recall_at_k"].append(recall)
        metrics["ndcg_at_k"].append(ndcg)
        metrics["mrr"].append(mrr)
        per_request.append(
            {
                "request_id": request_id,
                "status": result.get("status"),
                "labeled_relevant_courses": relevant,
                "top_k_courses": top_ids,
                "top_k_hits": sorted(hits, key=lambda cid: top_ids.index(cid)),
                "hit_count": len(hits),
                "precision_at_k": round_score(precision),
                "recall_at_k": round_score(recall),
                "ndcg_at_k": round_score(ndcg),
                "mrr": round_score(mrr),
                "first_relevant_rank": _first_relevant_rank(ranked_ids, set(relevant)),
                "unlabeled": not bool(grades),
                "all_ranked_candidates": ranked_ids,
                "grade_gold": {cid: grades[cid] for cid in sorted(grades)},
            }
        )

    evaluated = [item for item in per_request if not item["unlabeled"]]
    aggregate = {}
    for metric_name, values in metrics.items():
        usable = [
            value for item, value in zip(per_request, values)
            if not item["unlabeled"]
        ]
        aggregate[f"mean_{metric_name}"] = round_score(
            sum(usable) / len(usable) if usable else 0.0
        )
    hit_rate = [
        item["hit_count"] > 0 for item in evaluated
    ]
    aggregate["top_k_hit_rate"] = round_score(
        sum(1 for hit in hit_rate if hit) / len(hit_rate) if hit_rate else 0.0
    )
    aggregate["requests_evaluated"] = len(evaluated)
    aggregate["requests_without_labels"] = len(per_request) - len(evaluated)

    return {
        "schema_version": "1.0",
        "top_k": top_k,
        "relevant_grade_threshold": relevant_grade,
        "metric_definitions": {
            "precision_at_k": "前 k 个候选中标注相关课程的比例",
            "recall_at_k": "前 k 个候选覆盖全部标注相关课程的比例",
            "ndcg_at_k": "使用标注等级计算的前 k 折损累计增益",
            "mrr": "第一个标注相关课程排名的倒数",
        },
        "aggregate": aggregate,
        "requests": per_request,
    }


def ndcg_at_k(ranked_ids: Sequence[str], grades: Dict[str, int], k: int) -> float:
    actual = 0.0
    for index, course_id in enumerate(ranked_ids[:k], start=1):
        grade = max(0, int(grades.get(course_id, 0)))
        gain = (2 ** grade) - 1
        actual += gain / math.log2(index + 1)
    ideal_grades = sorted((max(0, int(value)) for value in grades.values()), reverse=True)[:k]
    ideal = 0.0
    for index, grade in enumerate(ideal_grades, start=1):
        ideal += ((2 ** grade) - 1) / math.log2(index + 1)
    if ideal == 0:
        return 0.0
    return actual / ideal


def reciprocal_rank(ranked_ids: Sequence[str], relevant: set) -> float:
    if not relevant:
        return 0.0
    for index, course_id in enumerate(ranked_ids, start=1):
        if course_id in relevant:
            return 1.0 / index
    return 0.0


def _first_relevant_rank(ranked_ids: Sequence[str], relevant: set) -> Optional[int]:
    for index, course_id in enumerate(ranked_ids, start=1):
        if course_id in relevant:
            return index
    return None

