"""Appearance/text dual-route recall and de-duplicated merge."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .constants import (
    APPEARANCE_WEIGHTS,
    DEFAULT_APPEARANCE_MIN_SCORE,
    DEFAULT_TEXT_MIN_SCORE,
    TEXT_WEIGHTS,
)
from .errors import QueryError
from .query import QueryConditions, keyword_overlap


def adaptive_recall_limit(accessory_count: int) -> int:
    """Scale route truncation with catalog size and keep it bounded."""

    if accessory_count <= 0:
        return 0
    return max(3, min(20, int(math.ceil(1.5 * math.sqrt(accessory_count)))))


def _normalize_histogram(values: np.ndarray) -> np.ndarray:
    values = np.asarray(values, dtype=np.float64)
    total = float(values.sum())
    if total <= 0:
        return np.zeros_like(values)
    return values / total


def compare_appearance(
    query_appearance: dict[str, Any],
    catalog_appearance: dict[str, Any],
) -> dict[str, Any]:
    query_hist = _normalize_histogram(
        np.asarray(query_appearance["color_histogram"], dtype=np.float64)
    )
    catalog_hist = _normalize_histogram(
        np.asarray(catalog_appearance["color_histogram"], dtype=np.float64)
    )
    query_shape = np.asarray(query_appearance["shape_signature"], dtype=np.float64)
    catalog_shape = np.asarray(catalog_appearance["shape_signature"], dtype=np.float64)
    histogram_intersection = float(np.minimum(query_hist, catalog_hist).sum())
    shape_distance = float(np.linalg.norm(query_shape - catalog_shape))
    shape_similarity = 1.0 / (1.0 + max(0.0, shape_distance))
    score = (
        APPEARANCE_WEIGHTS["histogram"] * histogram_intersection
        + APPEARANCE_WEIGHTS["shape"] * shape_similarity
    )
    return {
        "score": round(min(1.0, max(0.0, score)), 6),
        "histogram_intersection": round(min(1.0, max(0.0, histogram_intersection)), 6),
        "shape_distance": round(shape_distance, 6),
        "shape_similarity": round(min(1.0, max(0.0, shape_similarity)), 6),
    }


def _query_appearance(
    query_appearance: dict[str, Any],
    catalog: dict[str, Any],
) -> dict[str, float]:
    hist_dim = int(catalog["appearance_dimensions"]["color_histogram"])
    shape_dim = int(catalog["appearance_dimensions"]["shape_signature"])
    hist = query_appearance.get("color_histogram")
    shape = query_appearance.get("shape_signature")
    if not isinstance(hist, list) or len(hist) != hist_dim:
        raise QueryError(
            "查询外观签名的颜色直方图维度与图册不一致",
            missing=["query_appearance"],
            details={"expected": hist_dim, "actual": len(hist) if isinstance(hist, list) else None},
        )
    if not isinstance(shape, list) or len(shape) != shape_dim:
        raise QueryError(
            "查询外观签名的形状签名维度与图册不一致",
            missing=["query_appearance"],
            details={"expected": shape_dim, "actual": len(shape) if isinstance(shape, list) else None},
        )
    try:
        hist_values = [float(value) for value in hist]
        shape_values = [float(value) for value in shape]
    except (TypeError, ValueError) as exc:
        raise QueryError(
            "查询外观签名包含非数值项",
            missing=["query_appearance"],
        ) from exc
    if not all(math.isfinite(value) for value in hist_values + shape_values):
        raise QueryError(
            "查询外观签名包含非有限数值",
            missing=["query_appearance"],
        )
    return {
        "color_histogram": hist_values,
        "shape_signature": shape_values,
    }


def appearance_recall(
    query_appearance: dict[str, Any] | None,
    catalog: dict[str, Any],
    *,
    limit: int | None = None,
    min_score: float = DEFAULT_APPEARANCE_MIN_SCORE,
) -> list[dict[str, Any]]:
    """Recall by normalized histogram intersection and shape distance."""

    accessories = catalog["accessories"]
    effective_limit = (
        adaptive_recall_limit(len(accessories)) if limit is None else max(0, int(limit))
    )
    if query_appearance is None:
        return []
    query = _query_appearance(query_appearance, catalog)
    scored: list[dict[str, Any]] = []
    for accessory in accessories:
        comparison = compare_appearance(query, accessory["appearance"])
        if comparison["score"] < min_score:
            continue
        scored.append(
            {
                "accessory_id": accessory["accessory_id"],
                "score": comparison["score"],
                "histogram_intersection": comparison["histogram_intersection"],
                "shape_distance": comparison["shape_distance"],
                "shape_similarity": comparison["shape_similarity"],
            }
        )
    scored.sort(key=lambda item: (-item["score"], item["accessory_id"]))
    recalled = scored[:effective_limit]
    for rank, item in enumerate(recalled, start=1):
        item["rank"] = rank
    return recalled


def _catalog_category_names(accessory: dict[str, Any], catalog: dict[str, Any]) -> set[str]:
    category = catalog["categories"][accessory["category_code"]]
    names = {str(category.get("name", accessory["category_code"]))}
    for alias in category.get("aliases", []):
        names.add(str(alias))
    return names


def text_recall(
    conditions: QueryConditions,
    catalog: dict[str, Any],
    *,
    limit: int | None = None,
    min_score: float = DEFAULT_TEXT_MIN_SCORE,
) -> list[dict[str, Any]]:
    """Recall by weighted model, category and description-keyword affinity."""

    accessories = catalog["accessories"]
    effective_limit = (
        adaptive_recall_limit(len(accessories)) if limit is None else max(0, int(limit))
    )
    scored: list[dict[str, Any]] = []
    for accessory in accessories:
        model_match = 1.0 if conditions.model_code in accessory["model_codes"] else 0.0
        category_match = (
            1.0
            if accessory["category_code"] == conditions.category_code
            else 0.0
        )
        keyword_score, common_keywords = keyword_overlap(
            conditions.keywords,
            conditions.keyword_weights,
            accessory["keywords"],
        )
        score = (
            TEXT_WEIGHTS["model"] * model_match
            + TEXT_WEIGHTS["category"] * category_match
            + TEXT_WEIGHTS["keyword"] * keyword_score
        )
        score = round(min(1.0, max(0.0, score)), 6)
        if score < min_score:
            continue
        scored.append(
            {
                "accessory_id": accessory["accessory_id"],
                "score": score,
                "model_match": model_match,
                "category_match": category_match,
                "keyword_score": round(keyword_score, 6),
                "matched_keywords": common_keywords,
            }
        )
    scored.sort(key=lambda item: (-item["score"], item["accessory_id"]))
    recalled = scored[:effective_limit]
    for rank, item in enumerate(recalled, start=1):
        item["rank"] = rank
    return recalled


def merge_recalls(
    appearance_results: list[dict[str, Any]],
    text_results: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """De-duplicate route results while preserving scores and rank contributions."""

    appearance_limit = max(1, len(appearance_results))
    text_limit = max(1, len(text_results))
    merged: dict[str, dict[str, Any]] = {}
    for item in appearance_results:
        rank = int(item["rank"])
        contribution = (appearance_limit - rank + 1) / appearance_limit
        merged[item["accessory_id"]] = {
            "accessory_id": item["accessory_id"],
            "appearance_score": item["score"],
            "appearance_rank": rank,
            "text_score": None,
            "text_rank": None,
            "dual_route": False,
            "rank_contributions": {
                "appearance": round(contribution, 6),
                "text": 0.0,
            },
            "combined_rank_contribution": round(contribution, 6),
            "appearance_detail": item,
            "text_detail": None,
        }
    for item in text_results:
        rank = int(item["rank"])
        contribution = (text_limit - rank + 1) / text_limit
        current = merged.get(item["accessory_id"])
        if current is None:
            current = {
                "accessory_id": item["accessory_id"],
                "appearance_score": None,
                "appearance_rank": None,
                "text_score": item["score"],
                "text_rank": rank,
                "dual_route": False,
                "rank_contributions": {
                    "appearance": 0.0,
                    "text": round(contribution, 6),
                },
                "combined_rank_contribution": round(contribution, 6),
                "appearance_detail": None,
                "text_detail": None,
            }
            merged[item["accessory_id"]] = current
        else:
            current["text_score"] = item["score"]
            current["text_rank"] = rank
            current["dual_route"] = True
            current["rank_contributions"]["text"] = round(contribution, 6)
            current["combined_rank_contribution"] = round(
                current["rank_contributions"]["appearance"] + contribution, 6
            )
        current["text_detail"] = item

    def merged_key(item: dict[str, Any]) -> tuple[int, float, str]:
        ranks = [
            rank
            for rank in (item["appearance_rank"], item["text_rank"])
            if rank is not None
        ]
        best_rank = min(ranks) if ranks else 10**9
        return (
            best_rank,
            -float(item["combined_rank_contribution"]),
            item["accessory_id"],
        )

    output = list(merged.values())
    output.sort(key=merged_key)
    for index, item in enumerate(output, start=1):
        item["merge_order"] = index
    return output
