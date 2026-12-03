from __future__ import annotations

from collections import defaultdict
from statistics import median
from typing import Any

from .config import Config
from .query import AssociationQueryService
from .vectorstore import VectorStore


def _group_metrics(details: list[dict[str, Any]], key: str, hit_k: list[int]) -> dict[str, dict[str, Any]]:
    groups: dict[str, list[dict[str, Any]]] = defaultdict(list)
    for detail in details:
        groups[str(detail[key])].append(detail)

    result: dict[str, dict[str, Any]] = {}
    for group_name, rows in sorted(groups.items()):
        ranks = [int(row["true_record_rank"]) for row in rows]
        metrics: dict[str, Any] = {
            "count": len(rows),
            "category_hit_rate": round(
                sum(bool(row["category_hit"]) for row in rows) / len(rows), 6
            ),
            "mean_association_rank": round(sum(ranks) / len(ranks), 6),
            "median_association_rank": float(median(ranks)),
            "mean_reciprocal_rank": round(sum(1.0 / rank for rank in ranks) / len(ranks), 6),
        }
        for k in hit_k:
            metrics[f"record_hit_at_{k}"] = round(
                sum(int(row["true_record_rank"] <= k) for row in rows) / len(rows), 6
            )
        result[group_name] = metrics
    return result


def evaluate_validation(store: VectorStore, cfg: Config) -> dict[str, Any]:
    """Score held-out anomaly fragments against persisted reference/record index."""
    service = AssociationQueryService(store)
    details: list[dict[str, Any]] = []

    for segment in store.validation_segments:
        if not segment.get("is_anomaly", False):
            continue
        query_result = service.query_segment(segment["segment_id"], top_k=cfg.support_top_k)
        rank_by_record = {
            item["defect_record_id"]: int(item["rank"])
            for item in query_result["ranked_defect_records"]
        }
        true_record_id = segment["defect_record_id"]
        true_rank = int(rank_by_record[true_record_id])

        details.append(
            {
                "segment_id": segment["segment_id"],
                "kiln_id": segment["kiln_id"],
                "window_index": segment["window_index"],
                "start_minute": segment["start_minute"],
                "true_anomaly_type": segment["anomaly_type"],
                "true_anomaly_label": {
                    "temperature_ramp": "升温过快",
                    "surface_texture_fluctuation": "料面波动",
                    "pressure_drop": "窑压骤降",
                }.get(segment["anomaly_type"], segment["anomaly_type"]),
                "true_category_code": segment["category_code"],
                "true_defect_category": segment["defect_category"],
                "true_event_id": segment["event_id"],
                "true_defect_record_id": true_record_id,
                "predicted_category_code": query_result["associated_category_code"],
                "predicted_defect_category": query_result["associated_defect_category"],
                "category_confidence": query_result["category_confidence"],
                "predicted_record_id": query_result["associated_defect_record_id"],
                "record_confidence": query_result["record_association_confidence"],
                "true_record_rank": true_rank,
                "category_hit": bool(
                    query_result["associated_category_code"] == segment["category_code"]
                ),
                "record_hit_at_1": bool(true_rank == 1),
                "record_hit_at_3": bool(true_rank <= 3),
                "record_hit_at_5": bool(true_rank <= 5),
                "support_segment_ids": query_result["support_segment_ids"],
                "top_support_similarities": [
                    {"segment_id": item["segment_id"], "similarity": item["similarity"]}
                    for item in query_result["supports"][:5]
                ],
            }
        )

    n_query = len(details)
    ranks = [item["true_record_rank"] for item in details]
    overall: dict[str, Any] = {
        "validation_anomaly_fragments": n_query,
        "category_hit_rate": round(sum(item["category_hit"] for item in details) / n_query, 6),
        "mean_association_rank": round(sum(ranks) / n_query, 6),
        "median_association_rank": float(median(ranks)),
        "mean_reciprocal_rank": round(sum(1.0 / rank for rank in ranks) / n_query, 6),
    }
    for k in cfg.hit_at_k:
        overall[f"record_hit_at_{k}"] = round(
            sum(item["true_record_rank"] <= k for item in details) / n_query, 6
        )

    by_category = _group_metrics(details, "true_defect_category", cfg.hit_at_k)
    by_anomaly_type = _group_metrics(details, "true_anomaly_label", cfg.hit_at_k)

    weak_categories = [
        name
        for name, metrics in by_category.items()
        if metrics["record_hit_at_1"] < cfg.weak_hit_threshold
        or metrics["category_hit_rate"] < cfg.weak_hit_threshold
    ]
    weak_anomaly_types = [
        name
        for name, metrics in by_anomaly_type.items()
        if metrics["record_hit_at_1"] < cfg.weak_hit_threshold
        or metrics["category_hit_rate"] < cfg.weak_hit_threshold
    ]

    return {
        "overall": overall,
        "by_defect_category": by_category,
        "by_anomaly_type": by_anomaly_type,
        "weak_defect_categories": weak_categories,
        "weak_anomaly_types": weak_anomaly_types,
        "weak_threshold": cfg.weak_hit_threshold,
        "per_segment": details,
        "truth_check": {
            "generator_embedded_truth_used": True,
            "all_validation_segments_have_event_and_record": all(
                item["true_event_id"] and item["true_defect_record_id"] for item in details
            ),
            "ranking_candidate_count": len(store.defect_records),
        },
    }
