"""Independent NumPy-vectorised metric implementation used for cross-checking."""

from __future__ import annotations

import numpy as np


def reference_query_metrics(
    ranked_items,
    relevance_by_item: dict[str, float],
    cutoff: int,
    relevance_threshold: float,
    gain_mode: str,
) -> dict[str, float]:
    ranked = np.asarray([str(item) for item in ranked_items], dtype=object)
    if ranked.size == 0:
        unique_ranked = ranked
    else:
        _, first_positions = np.unique(ranked, return_index=True)
        unique_ranked = ranked[np.sort(first_positions)][:cutoff]

    if unique_ranked.size:
        item_ids = [str(item) for item in unique_ranked]
        rels = np.asarray(
            [float(relevance_by_item.get(item, 0.0)) for item in item_ids], dtype=float
        )
        positions = np.arange(1, rels.size + 1, dtype=float)
        discounts = np.log2(positions + 1.0)
        gains = np.expm1(rels * np.log(2.0)) if gain_mode == "exponential" else rels.copy()
        dcg = float(np.sum(gains / discounts))
    else:
        rels = np.asarray([], dtype=float)
        dcg = 0.0

    all_rels = np.asarray(
        sorted((float(value) for value in relevance_by_item.values()), reverse=True)[:cutoff],
        dtype=float,
    )
    positive_rels = all_rels[all_rels > 0.0] if all_rels.size else all_rels
    if positive_rels.size:
        positions = np.arange(1, positive_rels.size + 1, dtype=float)
        ideal_gains = (
            np.expm1(positive_rels * np.log(2.0))
            if gain_mode == "exponential"
            else positive_rels
        )
        idcg = float(np.sum(ideal_gains / np.log2(positions + 1.0)))
    else:
        idcg = 0.0
    ndcg = dcg / idcg if idcg > 0.0 else 0.0

    all_grades = np.asarray(
        [float(value) for value in relevance_by_item.values()], dtype=float
    )
    relevant_total = int(np.count_nonzero(all_grades >= relevance_threshold))
    denominator = min(int(cutoff), relevant_total)
    if denominator > 0 and rels.size:
        binary_hits = rels >= relevance_threshold
        hit_positions = np.arange(1, rels.size + 1, dtype=float)
        cumulative_hits = np.cumsum(binary_hits.astype(float))
        precisions = cumulative_hits / hit_positions
        average_precision = float(np.sum(precisions[binary_hits]) / denominator)
    else:
        average_precision = 0.0

    return {"ndcg": float(ndcg), "map": float(average_precision)}


def compare_primary_and_reference(
    primary: dict[str, float],
    reference: dict[str, float],
    tolerance: float,
) -> dict[str, float]:
    max_abs_diff = max(
        abs(float(primary[name]) - float(reference[name])) for name in ("ndcg", "map")
    )
    return {
        "primary": {name: float(primary[name]) for name in ("ndcg", "map")},
        "reference": {name: float(reference[name]) for name in ("ndcg", "map")},
        "max_abs_diff": float(max_abs_diff),
        "within_tolerance": bool(max_abs_diff <= tolerance),
    }
