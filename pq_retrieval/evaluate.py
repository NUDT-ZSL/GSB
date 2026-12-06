"""Recall, distance-error, embedded-truth and threshold evaluation."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import Config
from .generator import SampleData
from .quantization import QuantizationResult, QueryQuantization, asymmetric_distance_sq

EPSILON = 1e-12


def _relative_l2_error(approx_l2: float, exact_l2: float) -> float:
    return float(abs(float(approx_l2) - float(exact_l2)) / max(float(exact_l2), EPSILON))


def evaluate_pipeline(
    sample: SampleData,
    quantization: QuantizationResult,
    query_quantization: QueryQuantization,
    approx_results: list[dict[str, Any]],
    exact_neighbors: list[list[dict[str, Any]]],
    config: Config,
) -> dict[str, Any]:
    queries: list[dict[str, Any]] = []
    all_recalls: list[float] = []
    all_distance_errors: list[float] = []
    all_returned_pq_errors: list[float] = []
    all_rank_gaps: list[float] = []
    truth_primary_hits = 0
    truth_overlap_total = 0

    for query_index, approx in enumerate(approx_results):
        query_id = sample.query_ids[query_index]
        exact_top = exact_neighbors[query_index]
        approx_top = approx["neighbors"]
        k = config.top_k
        exact_ids = [neighbor["item_id"] for neighbor in exact_top]
        approx_ids = [neighbor["item_id"] for neighbor in approx_top]
        exact_id_set = set(exact_ids)
        approx_id_set = set(approx_ids)
        matched_ids = [item_id for item_id in exact_ids if item_id in approx_id_set]
        matched_count = len(matched_ids)
        recall = matched_count / k if k else 0.0
        hit = matched_count > 0
        top1_exact_match = bool(approx_top and approx_top[0]["item_id"] == exact_top[0]["item_id"])

        q_table = query_quantization.distance_tables_sq[query_index]
        exact_top_pq: list[dict[str, Any]] = []
        pq_errors: list[float] = []
        for exact_neighbor in exact_top:
            item_index = int(exact_neighbor["item_index"])
            target_codes = quantization.codes[item_index]
            pq_distance_sq = asymmetric_distance_sq(q_table, target_codes)
            pq_distance_l2 = float(np.sqrt(max(pq_distance_sq, 0.0)))
            error = _relative_l2_error(pq_distance_l2, exact_neighbor["distance_l2"])
            pq_errors.append(error)
            exact_top_pq.append(
                {
                    "item_id": exact_neighbor["item_id"],
                    "item_index": item_index,
                    "exact_rank": exact_neighbor["rank"],
                    "exact_distance_squared": exact_neighbor["distance_squared"],
                    "exact_distance_l2": exact_neighbor["distance_l2"],
                    "pq_approx_distance_squared": pq_distance_sq,
                    "pq_approx_distance_l2": pq_distance_l2,
                    "relative_distance_error_l2": error,
                    "codes": [int(code) for code in target_codes],
                    "is_in_approx_candidate_pool": any(
                        candidate["item_id"] == exact_neighbor["item_id"]
                        for candidate in approx["all_reranked_candidates"]
                    ),
                    "is_in_approx_topk": exact_neighbor["item_id"] in approx_id_set,
                }
            )

        returned_pq_errors: list[float] = []
        for neighbor in approx_top:
            returned_pq_errors.append(
                _relative_l2_error(neighbor["approx_distance_l2"], neighbor["distance_l2"])
            )

        rank_gaps: list[float] = []
        for rank_index in range(min(k, len(approx_top), len(exact_top))):
            rank_gaps.append(
                _relative_l2_error(
                    approx_top[rank_index]["distance_l2"],
                    exact_top[rank_index]["distance_l2"],
                )
            )

        truth_indices = set(sample.truth_neighbor_indices[query_index])
        truth_ids = {sample.library_ids[index] for index in truth_indices}
        primary_index = int(sample.truth_primary_indices[query_index])
        primary_id = sample.library_ids[primary_index]
        truth_overlap = len(approx_id_set & truth_ids)
        truth_overlap_total += truth_overlap
        primary_in_topk = primary_id in approx_id_set
        truth_primary_hits += int(primary_in_topk)

        distance_relative_error = float(np.mean(pq_errors)) if pq_errors else 1.0
        max_distance_relative_error = float(np.max(pq_errors)) if pq_errors else 1.0
        returned_pq_error = float(np.mean(returned_pq_errors)) if returned_pq_errors else 1.0
        rank_aligned_gap = float(np.mean(rank_gaps)) if rank_gaps else 1.0

        query_metric = {
            "query_index": query_index,
            "query_id": query_id,
            "requested_top_k": k,
            "approx_returned_count": len(approx_top),
            "candidate_pool_size": approx["candidate_count"],
            "matched_exact_topk_count": matched_count,
            "matched_exact_topk_ids": matched_ids,
            "missing_exact_topk_ids": [
                neighbor["item_id"] for neighbor in exact_top if neighbor["item_id"] not in approx_id_set
            ],
            "recall_at_k": recall,
            "hit": hit,
            "top1_exact_match": top1_exact_match,
            "distance_relative_error": distance_relative_error,
            "max_distance_relative_error": max_distance_relative_error,
            "returned_pq_distance_relative_error": returned_pq_error,
            "rank_aligned_exact_distance_gap": rank_aligned_gap,
            "exact_topk_pq_estimates": exact_top_pq,
            "embedded_truth": {
                "primary_item_id": primary_id,
                "truth_neighbor_count": len(truth_ids),
                "primary_in_approx_topk": primary_in_topk,
                "approx_topk_truth_overlap": truth_overlap,
                "approx_topk_truth_precision": truth_overlap / k if k else 0.0,
                "exact_topk_truth_overlap": len(exact_id_set & truth_ids),
                "truth_neighbor_ids": sorted(truth_ids),
            },
            "thresholds": {
                "recall_threshold": config.recall_threshold,
                "relative_error_threshold": config.relative_error_threshold,
            },
        }
        queries.append(query_metric)
        all_recalls.append(recall)
        all_distance_errors.append(distance_relative_error)
        all_returned_pq_errors.append(returned_pq_error)
        all_rank_gaps.append(rank_aligned_gap)

    evaluation = {
        "schema_version": 1,
        "metric_definition": {
            "recall_at_k": "|A_k ∩ E_k| / k，A_k 为精确重排后的近似 Top-k，E_k 为全量精确 Top-k",
            "hit_rate": "至少命中一个精确 Top-k 的查询占比",
            "distance_relative_error": "对每个精确 Top-k 向量，比较其 PQ 非对称 L2 距离与原始特征精确 L2 距离，再按查询取均值",
            "distance_scale": "L2 = sqrt(squared_l2)；所有平方距离字段同时保留",
            "embedded_truth": "生成器本地锚点同源集合与主源藏品",
        },
        "thresholds": {
            "recall_threshold": config.recall_threshold,
            "relative_error_threshold": config.relative_error_threshold,
        },
        "queries": queries,
    }
    evaluation = apply_thresholds(
        evaluation,
        recall_threshold=config.recall_threshold,
        relative_error_threshold=config.relative_error_threshold,
    )

    q_count = len(queries)
    k = config.top_k
    summary = {
        "query_count": q_count,
        "top_k": k,
        "total_exact_topk_slots": q_count * k,
        "total_matched_topk_pairs": sum(q["matched_exact_topk_count"] for q in queries),
        "micro_recall_at_k": sum(q["matched_exact_topk_count"] for q in queries) / (q_count * k) if q_count and k else 0.0,
        "mean_recall_at_k": float(np.mean(all_recalls)) if all_recalls else 0.0,
        "query_hit_rate": float(np.mean([q["hit"] for q in queries])) if queries else 0.0,
        "top1_exact_match_rate": float(np.mean([q["top1_exact_match"] for q in queries])) if queries else 0.0,
        "mean_distance_relative_error": float(np.mean(all_distance_errors)) if all_distance_errors else 0.0,
        "median_distance_relative_error": float(np.median(all_distance_errors)) if all_distance_errors else 0.0,
        "max_distance_relative_error": float(np.max(all_distance_errors)) if all_distance_errors else 0.0,
        "mean_returned_pq_distance_error": float(np.mean(all_returned_pq_errors)) if all_returned_pq_errors else 0.0,
        "mean_rank_aligned_exact_distance_gap": float(np.mean(all_rank_gaps)) if all_rank_gaps else 0.0,
        "embedded_primary_truth_hit_rate": truth_primary_hits / q_count if q_count else 0.0,
        "embedded_truth_topk_precision_mean": float(
            np.mean([q["embedded_truth"]["approx_topk_truth_precision"] for q in queries])
        )
        if queries
        else 0.0,
        "over_tolerance_query_count": evaluation["summary"]["over_tolerance_query_count"],
        "over_tolerance_query_ids": evaluation["summary"]["over_tolerance_query_ids"],
        "recall_failure_query_count": evaluation["summary"]["recall_failure_query_count"],
        "distance_error_failure_query_count": evaluation["summary"]["distance_error_failure_query_count"],
        "both_failure_query_count": evaluation["summary"]["both_failure_query_count"],
        "batch_usable_for_review": evaluation["summary"]["over_tolerance_query_count"] == 0,
    }
    evaluation["summary"] = summary
    return evaluation


def apply_thresholds(
    evaluation: dict[str, Any],
    *,
    recall_threshold: float,
    relative_error_threshold: float,
) -> dict[str, Any]:
    """Recompute only pass/fail verdicts from persisted per-query metrics."""
    recall_threshold = float(recall_threshold)
    relative_error_threshold = float(relative_error_threshold)
    over_ids: list[str] = []
    recall_fail_ids: list[str] = []
    distance_fail_ids: list[str] = []
    both_ids: list[str] = []

    for query in evaluation.get("queries", []):
        recall_pass = float(query["recall_at_k"]) >= recall_threshold
        distance_pass = float(query["distance_relative_error"]) <= relative_error_threshold
        query["thresholds"] = {
            "recall_threshold": recall_threshold,
            "relative_error_threshold": relative_error_threshold,
        }
        query["recall_pass"] = recall_pass
        query["distance_error_pass"] = distance_pass
        query["over_tolerance"] = not (recall_pass and distance_pass)
        reasons: list[str] = []
        if not recall_pass:
            reasons.append("recall_below_threshold")
            recall_fail_ids.append(query["query_id"])
        if not distance_pass:
            reasons.append("distance_relative_error_above_threshold")
            distance_fail_ids.append(query["query_id"])
        query["failure_reasons"] = reasons
        if query["over_tolerance"]:
            over_ids.append(query["query_id"])
            if not recall_pass and not distance_pass:
                both_ids.append(query["query_id"])

    evaluation["thresholds"] = {
        "recall_threshold": recall_threshold,
        "relative_error_threshold": relative_error_threshold,
    }
    evaluation["over_tolerance_queries"] = [
        query for query in evaluation.get("queries", []) if query.get("over_tolerance")
    ]
    evaluation["summary"] = {
        **evaluation.get("summary", {}),
        "over_tolerance_query_count": len(over_ids),
        "over_tolerance_query_ids": over_ids,
        "recall_failure_query_count": len(recall_fail_ids),
        "recall_failure_query_ids": recall_fail_ids,
        "distance_error_failure_query_count": len(distance_fail_ids),
        "distance_error_failure_query_ids": distance_fail_ids,
        "both_failure_query_count": len(both_ids),
        "both_failure_query_ids": both_ids,
        "batch_usable_for_review": len(over_ids) == 0,
    }
    return evaluation
