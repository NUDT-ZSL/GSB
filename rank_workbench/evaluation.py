"""Position-stratified ranking metrics and causal-style attribution."""

from __future__ import annotations

import math
from typing import Any

from .models import PreparedDataset
from .propensity import PositionBucket


RANKERS = ("raw_click", "unweighted_ablation", "reranked", "oracle")


def _truth_map(dataset: PreparedDataset) -> dict[tuple[str, str], float]:
    truth = {}
    for family_id in dataset.families:
        for row in dataset.exposures:
            if row.family_id != family_id or row.true_relevance is None:
                continue
            truth[(family_id, row.document_id)] = float(row.true_relevance)
    return truth


def _score_maps(
    dataset: PreparedDataset,
    raw_click_rows: list[dict[str, Any]],
    unweighted_rows: list[dict[str, Any]],
    weighted_rows: list[dict[str, Any]],
) -> dict[str, dict[tuple[str, str], float]]:
    maps = {
        "raw_click": {
            (row["family_id"], row["document_id"]): float(row["clicks"])
            for row in raw_click_rows
        },
        "unweighted_ablation": {
            (row["family_id"], row["document_id"]): float(row["score"])
            for row in unweighted_rows
        },
        "reranked": {
            (row["family_id"], row["document_id"]): float(row["score"])
            for row in weighted_rows
        },
    }
    truth = _truth_map(dataset)
    maps["oracle"] = truth
    return maps


def _dcg(relevances: list[float]) -> float:
    return sum(
        (2.0 ** relevance - 1.0) / math.log2(index + 2.0)
        for index, relevance in enumerate(relevances)
    )


def _ndcg_at_k(
    ordered_documents: list[str],
    truth: dict[tuple[str, str], float],
    family_id: str,
    k: int,
) -> float:
    observed = ordered_documents[: min(k, len(ordered_documents))]
    relevances = [truth.get((family_id, document_id), 0.0) for document_id in observed]
    ideal = sorted(
        [
            truth.get((family_id, document_id), 0.0)
            for document_id in ordered_documents
        ],
        reverse=True,
    )[: len(observed)]
    ideal_dcg = _dcg(ideal)
    return _dcg(relevances) / ideal_dcg if ideal_dcg else 0.0


def _mrr(
    ordered_documents: list[str],
    truth: dict[tuple[str, str], float],
    family_id: str,
    threshold: float = 2.0,
) -> float:
    for rank, document_id in enumerate(ordered_documents, start=1):
        if truth.get((family_id, document_id), 0.0) >= threshold:
            return 1.0 / rank
    return 0.0


def _precision_at_k(
    ordered_documents: list[str],
    truth: dict[tuple[str, str], float],
    family_id: str,
    k: int,
    threshold: float = 2.0,
) -> float:
    observed = ordered_documents[: min(k, len(ordered_documents))]
    if not observed:
        return 0.0
    relevant = sum(
        1
        for document_id in observed
        if truth.get((family_id, document_id), 0.0) >= threshold
    )
    return relevant / len(observed)


def _metric_for_ranker(
    ranker: str,
    scores: dict[tuple[str, str], float],
    family_id: str,
    observed_documents: list[str],
) -> tuple[float, float, float]:
    ordered = sorted(
        observed_documents,
        key=lambda document_id: (
            -scores.get((family_id, document_id), 0.0),
            document_id,
        ),
    )
    truth = _truth_map_cache[family_id]
    return (
        _ndcg_at_k(ordered, truth, family_id, 5),
        _mrr(ordered, truth, family_id),
        _precision_at_k(ordered, truth, family_id, 3),
    )


_truth_map_cache: dict[str, dict[tuple[str, str], float]] = {}


def evaluate_strata(
    dataset: PreparedDataset,
    buckets: list[PositionBucket],
    raw_click_rows: list[dict[str, Any]],
    unweighted_rows: list[dict[str, Any]],
    weighted_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    global _truth_map_cache
    truth_all = _truth_map(dataset)
    _truth_map_cache = {
        family_id: {
            key: value
            for key, value in truth_all.items()
            if key[0] == family_id
        }
        for family_id in dataset.families
    }
    score_maps = _score_maps(
        dataset, raw_click_rows, unweighted_rows, weighted_rows
    )

    layers = []
    for bucket in buckets:
        family_observations: dict[str, list[str]] = {}
        random_rows = [
            row
            for row in dataset.random_exposures
            if row.position >= bucket.position_min
            and (
                bucket.position_max is None
                or row.position <= bucket.position_max
            )
        ]
        for row in random_rows:
            docs = family_observations.setdefault(row.family_id, [])
            if row.document_id not in docs:
                docs.append(row.document_id)
        if not family_observations:
            continue

        metrics = {ranker: {"ndcg_at_5": [], "mrr": [], "precision_at_3": []} for ranker in RANKERS}
        for family_id, observed_documents in family_observations.items():
            for ranker in RANKERS:
                ndcg, mrr, precision = _metric_for_ranker(
                    ranker,
                    score_maps[ranker],
                    family_id,
                    observed_documents,
                )
                metrics[ranker]["ndcg_at_5"].append(ndcg)
                metrics[ranker]["mrr"].append(mrr)
                metrics[ranker]["precision_at_3"].append(precision)

        def mean_values(ranker: str) -> dict[str, float]:
            values = metrics[ranker]
            return {
                metric: (sum(items) / len(items) if items else 0.0)
                for metric, items in values.items()
            }

        values = {ranker: mean_values(ranker) for ranker in RANKERS}
        raw = values["raw_click"]["ndcg_at_5"]
        unweighted = values["unweighted_ablation"]["ndcg_at_5"]
        weighted = values["reranked"]["ndcg_at_5"]
        oracle = values["oracle"]["ndcg_at_5"]
        total_gain = weighted - raw
        position_effect = weighted - unweighted
        relevance_signal = unweighted - raw
        gap_to_oracle_before = oracle - raw
        gap_to_oracle_after = oracle - weighted
        closed = total_gain
        if abs(position_effect) >= abs(relevance_signal) and abs(position_effect) > 1e-12:
            dominant = "消除位置偏好"
        elif abs(relevance_signal) > 1e-12:
            dominant = "相关性信号"
        else:
            dominant = "无明显改善"

        layer = {
            "layer_id": bucket.bucket_id,
            "position_min": bucket.position_min,
            "position_max": bucket.position_max,
            "bucket_basis": bucket.basis,
            "random_exposure_rows": len(random_rows),
            "families_evaluated": len(family_observations),
            "comparison": {
                ranker: {
                    "ndcg_at_5": values[ranker]["ndcg_at_5"],
                    "mrr_relevance_ge_2": values[ranker]["mrr"],
                    "precision_at_3_relevance_ge_2": values[ranker]["precision_at_3"],
                }
                for ranker in RANKERS
            },
            "decomposition": {
                "metric": "ndcg_at_5",
                "total_gain_reranked_minus_raw_click": total_gain,
                "relevance_signal_component": relevance_signal,
                "position_bias_removal_component": position_effect,
                "gap_to_oracle_before": gap_to_oracle_before,
                "gap_to_oracle_after": gap_to_oracle_after,
                "gap_closed": closed,
                "gap_closed_ratio": (
                    closed / gap_to_oracle_before
                    if gap_to_oracle_before > 1e-12
                    else 0.0
                ),
                "dominant_source": dominant,
            },
        }
        layers.append(layer)

    overall = _aggregate_layers(layers)
    return {
        "evaluation_source": "random exposure subset, stratified by position bucket",
        "metrics": {
            "ndcg_at_5": "graded NDCG with gains 2^relevance - 1",
            "mrr_relevance_ge_2": "reciprocal rank of first document with relevance >= 2",
            "precision_at_3_relevance_ge_2": "precision among top 3 for relevance >= 2",
        },
        "ranker_descriptions": {
            "raw_click": "ranking by aggregate raw click count from all exposures",
            "unweighted_ablation": "same model trained on raw clicks without inverse-propensity correction",
            "reranked": "IPS-weighted relevance score ranking",
            "oracle": "ranking by ground-truth relevance annotation",
        },
        "layers": layers,
        "overall": overall,
        "readout": _readout(overall),
    }


def _aggregate_layers(layers: list[dict[str, Any]]) -> dict[str, Any]:
    if not layers:
        return {"families_evaluated": 0, "comparison": {}, "decomposition": {}}
    weights = [max(1, layer["families_evaluated"]) for layer in layers]
    comparison = {}
    for ranker in RANKERS:
        comparison[ranker] = {}
        for metric_name in ("ndcg_at_5", "mrr_relevance_ge_2", "precision_at_3_relevance_ge_2"):
            numerator = sum(
                layer["comparison"][ranker][metric_name] * weight
                for layer, weight in zip(layers, weights)
            )
            comparison[ranker][metric_name] = numerator / sum(weights)

    def weighted_component(name: str) -> float:
        numerator = sum(
            layer["decomposition"][name] * weight
            for layer, weight in zip(layers, weights)
        )
        return numerator / sum(weights)

    raw = comparison["raw_click"]["ndcg_at_5"]
    unweighted = comparison["unweighted_ablation"]["ndcg_at_5"]
    weighted = comparison["reranked"]["ndcg_at_5"]
    oracle = comparison["oracle"]["ndcg_at_5"]
    position_effect = weighted_component("position_bias_removal_component")
    relevance_signal = weighted_component("relevance_signal_component")
    if abs(position_effect) >= abs(relevance_signal) and abs(position_effect) > 1e-12:
        dominant = "消除位置偏好"
    elif abs(relevance_signal) > 1e-12:
        dominant = "相关性信号"
    else:
        dominant = "无明显改善"
    return {
        "families_evaluated": sum(layer["families_evaluated"] for layer in layers),
        "comparison": comparison,
        "decomposition": {
            "metric": "ndcg_at_5",
            "total_gain_reranked_minus_raw_click": weighted - raw,
            "relevance_signal_component": relevance_signal,
            "position_bias_removal_component": position_effect,
            "gap_to_oracle_before": oracle - raw,
            "gap_to_oracle_after": oracle - weighted,
            "gap_closed": weighted - raw,
            "gap_closed_ratio": (
                (weighted - raw) / (oracle - raw)
                if oracle - raw > 1e-12
                else 0.0
            ),
            "dominant_source": dominant,
        },
        "aggregation": "family-count weighted mean across all non-empty position layers",
    }


def _readout(overall: dict[str, Any]) -> str:
    decomposition = overall.get("decomposition")
    if not decomposition:
        return "随机曝光子集没有可用于分层评估的位置桶。"
    comparison = overall["comparison"]
    return (
        "NDCG@5: raw_click={:.4f}, unweighted={:.4f}, reranked={:.4f}, "
        "oracle={:.4f}; improvement={:.4f}, of which relevance_signal={:.4f}, "
        "position_bias_removal={:.4f}; dominant={}."
    ).format(
        comparison["raw_click"]["ndcg_at_5"],
        comparison["unweighted_ablation"]["ndcg_at_5"],
        comparison["reranked"]["ndcg_at_5"],
        comparison["oracle"]["ndcg_at_5"],
        decomposition["total_gain_reranked_minus_raw_click"],
        decomposition["relevance_signal_component"],
        decomposition["position_bias_removal_component"],
        decomposition["dominant_source"],
    )
