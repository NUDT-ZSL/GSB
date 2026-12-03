"""Primary per-query metric implementation.

The primary path deliberately uses scalar loops over the effective ranked list.
The reference module uses a separate NumPy-vectorised path.
"""

from __future__ import annotations

import math
from typing import Iterable


def effective_ranking(ranked_items: Iterable[str], cutoff: int) -> tuple[list[str], int]:
    seen: set[str] = set()
    effective: list[str] = []
    duplicate_count = 0
    for item in ranked_items:
        if item in seen:
            duplicate_count += 1
            continue
        seen.add(item)
        if len(effective) < cutoff:
            effective.append(item)
    return effective, duplicate_count


def gain(relevance: float, mode: str) -> float:
    if mode == "exponential":
        return math.pow(2.0, relevance) - 1.0
    return relevance


def query_metrics(
    ranked_items: Iterable[str],
    relevance_by_item: dict[str, float],
    cutoff: int,
    relevance_threshold: float,
    gain_mode: str,
) -> dict[str, float | int]:
    ranked = [str(item) for item in ranked_items]
    effective, duplicate_count = effective_ranking(ranked, cutoff)
    effective_rels = [float(relevance_by_item.get(item, 0.0)) for item in effective]

    dcg = 0.0
    for zero_based_position, rel in enumerate(effective_rels):
        dcg += gain(rel, gain_mode) / math.log2(zero_based_position + 2.0)

    ideal_rels = sorted(
        (float(value) for value in relevance_by_item.values()), reverse=True
    )[:cutoff]
    idcg = 0.0
    for zero_based_position, rel in enumerate(ideal_rels):
        if rel <= 0.0:
            break
        idcg += gain(rel, gain_mode) / math.log2(zero_based_position + 2.0)
    ndcg = dcg / idcg if idcg > 0.0 else 0.0

    relevant_total = sum(
        1 for value in relevance_by_item.values() if float(value) >= relevance_threshold
    )
    denominator = min(cutoff, relevant_total)
    hit_count = 0
    precision_sum = 0.0
    for zero_based_position, item in enumerate(effective):
        if float(relevance_by_item.get(item, 0.0)) >= relevance_threshold:
            hit_count += 1
            precision_sum += hit_count / (zero_based_position + 1.0)
    average_precision = precision_sum / denominator if denominator > 0 else 0.0

    annotated_items = set(relevance_by_item)
    missing_relevance_count = sum(1 for item in effective if item not in annotated_items)
    return {
        "ndcg": float(ndcg),
        "map": float(average_precision),
        "ranked_length": len(ranked),
        "unique_ranked_length": len(set(ranked)),
        "effective_length": len(effective),
        "duplicate_count": duplicate_count,
        "relevant_total": relevant_total,
        "missing_relevance_count": missing_relevance_count,
    }
