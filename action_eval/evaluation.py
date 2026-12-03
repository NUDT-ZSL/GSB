"""End-to-end evaluation orchestration."""

from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

import numpy as np

from .bootstrap import (
    bootstrap_means,
    combine_weighted_layer_means,
    empirical_summary,
    index_fingerprint,
    make_resample_indices,
    paired_bootstrap_test,
)
from .errors import DataError
from .io_utils import load_queries, load_rankings, load_relevance
from .metrics import query_metrics
from .reference import compare_primary_and_reference, reference_query_metrics


def run_evaluation(config: dict[str, Any]) -> dict[str, Any]:
    queries, query_issues = load_queries(config["input"]["queries"])
    relevance, relevance_issues = load_relevance(config["input"]["relevance"])
    rankings, ranking_issues = load_rankings(config["input"]["rankings"])
    strategies = sorted(rankings)
    if not strategies:
        raise DataError("排序结果文件中没有任何策略")

    query_by_id = {query["query_id"]: query for query in queries}
    problem_queries, layer_queries = _stratify_queries(queries, relevance)
    if not layer_queries:
        raise DataError(
            "没有可归层的查询，无法计算分层指标",
            problem_queries,
        )
    _validate_ranking_coverage(strategies, rankings, layer_queries)

    cutoff = int(config["cutoff"])
    threshold = float(config["relevance_threshold"])
    gain_mode = str(config["ndcg_gain"])
    tolerance = float(config["reference_tolerance"])
    metric_names = [f"ndcg@{cutoff}", f"map@{cutoff}"]

    metric_values: dict[tuple[str, str], dict[str, float]] = {
        (metric, strategy): {}
        for metric in ("ndcg", "map")
        for strategy in strategies
    }
    per_query_rows: list[dict[str, Any]] = []
    self_check_rows: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    for layer_id in sorted(layer_queries):
        for query_id in sorted(
            item["query_id"] for item in layer_queries[layer_id]
        ):
            labels = relevance[query_id]
            for strategy in strategies:
                ranked_items = rankings[strategy][query_id]
                primary = query_metrics(
                    ranked_items, labels, cutoff, threshold, gain_mode
                )
                reference = reference_query_metrics(
                    ranked_items, labels, cutoff, threshold, gain_mode
                )
                comparison = compare_primary_and_reference(
                    {"ndcg": primary["ndcg"], "map": primary["map"]},
                    reference,
                    tolerance,
                )
                metric_values[("ndcg", strategy)][query_id] = float(primary["ndcg"])
                metric_values[("map", strategy)][query_id] = float(primary["map"])

                query = query_by_id[query_id]
                per_query_rows.append(
                    {
                        "query_id": query_id,
                        "layer_id": layer_id,
                        "task_type": query["task_type"],
                        "difficulty": query["difficulty"],
                        "strategy": strategy,
                        "cutoff": cutoff,
                        "ndcg": float(primary["ndcg"]),
                        "map": float(primary["map"]),
                        "ranked_length": int(primary["ranked_length"]),
                        "unique_ranked_length": int(primary["unique_ranked_length"]),
                        "effective_length": int(primary["effective_length"]),
                        "duplicate_count": int(primary["duplicate_count"]),
                        "relevant_total": int(primary["relevant_total"]),
                        "missing_relevance_count": int(
                            primary["missing_relevance_count"]
                        ),
                    }
                )
                self_check_rows.append(
                    {
                        "query_id": query_id,
                        "strategy": strategy,
                        "metric": "ndcg",
                        "primary": comparison["primary"]["ndcg"],
                        "reference": comparison["reference"]["ndcg"],
                        "abs_diff": abs(
                            comparison["primary"]["ndcg"]
                            - comparison["reference"]["ndcg"]
                        ),
                        "within_tolerance": abs(
                            comparison["primary"]["ndcg"]
                            - comparison["reference"]["ndcg"]
                        )
                        <= tolerance,
                    }
                )
                self_check_rows.append(
                    {
                        "query_id": query_id,
                        "strategy": strategy,
                        "metric": "map",
                        "primary": comparison["primary"]["map"],
                        "reference": comparison["reference"]["map"],
                        "abs_diff": abs(
                            comparison["primary"]["map"]
                            - comparison["reference"]["map"]
                        ),
                        "within_tolerance": abs(
                            comparison["primary"]["map"]
                            - comparison["reference"]["map"]
                        )
                        <= tolerance,
                    }
                )
                if not comparison["within_tolerance"]:
                    mismatches.append(
                        {
                            "query_id": query_id,
                            "strategy": strategy,
                            "primary": comparison["primary"],
                            "reference": comparison["reference"],
                            "max_abs_diff": comparison["max_abs_diff"],
                        }
                    )

    point_by_layer, point_by_strategy = _point_estimates(
        metric_values, metric_names, strategies, layer_queries
    )
    bootstrap = _run_bootstrap(
        config,
        metric_names,
        metric_values,
        strategies,
        layer_queries,
        point_by_layer,
        point_by_strategy,
    )
    pairwise = _pairwise_comparisons(
        config,
        metric_names,
        strategies,
        layer_queries,
        point_by_layer,
        point_by_strategy,
        bootstrap,
    )
    recommendation = _build_recommendation(
        metric_names, strategies, point_by_strategy, bootstrap["overall_metrics"]
    )

    unknown_annotation_queries = sorted(set(relevance) - set(query_by_id))
    unknown_ranking_queries = sorted(
        {
            query_id
            for strategy_rankings in rankings.values()
            for query_id in strategy_rankings
            if query_id not in query_by_id
        }
    )
    input_hashes = {
        name: _file_sha256(path)
        for name, path in config["input"].items()
        if name != "truth" and Path(path).exists()
    }

    report: dict[str, Any] = {
        "schema_version": "1.0",
        "status": "ok" if not mismatches else "E_METRIC",
        "error_code": None if not mismatches else "E_METRIC",
        "message": None
        if not mismatches
        else "主实现与独立参考实现的指标差异超过容差",
        "config": {
            "seed": config["seed"],
            "bootstrap_samples": config["bootstrap_samples"],
            "confidence_level": config["confidence_level"],
            "cutoff": cutoff,
            "relevance_threshold": threshold,
            "ndcg_gain": gain_mode,
            "reference_tolerance": tolerance,
            "quantile_levels": config["quantile_levels"],
            "input": config["input"],
            "output_dir": config["output_dir"],
        },
        "input_fingerprints": input_hashes,
        "metric_definition": {
            "ndcg": (
                "duplicate IDs are removed at first occurrence, then the effective "
                "list is truncated to k; gains use 2^rel-1; ideal gains use all "
                "annotated grades; missing grades default to 0; zero ideal DCG maps to 0"
            ),
            "map": (
                "duplicate IDs are removed at first occurrence, then truncated to k; "
                f"binary relevance is rel >= {threshold}; AP denominator is "
                "min(k, number of distinct relevant annotated items); missing grades "
                "default to 0"
            ),
            "overall": "query-weighted mean over all assignable stratified queries",
        },
        "summary": {
            "num_queries": len(queries),
            "num_stratified_queries": sum(len(ids) for ids in layer_queries.values()),
            "num_problem_queries": len(problem_queries),
            "num_layers": len(layer_queries),
            "num_strategies": len(strategies),
            "strategies": strategies,
            "metrics": metric_names,
            "bootstrap_samples": config["bootstrap_samples"],
            "confidence_level": config["confidence_level"],
            "seed": config["seed"],
        },
        "stratification": {
            "layers": [
                {
                    "layer_id": layer_id,
                    "task_type": layer_queries[layer_id][0]["task_type"],
                    "difficulty": layer_queries[layer_id][0]["difficulty"],
                    "query_count": len(layer_queries[layer_id]),
                    "query_ids": [item["query_id"] for item in layer_queries[layer_id]],
                    "queries": [
                        {
                            "query_id": item["query_id"],
                            "query_text": item["query_text"],
                        }
                        for item in layer_queries[layer_id]
                    ],
                }
                for layer_id in sorted(layer_queries)
            ],
            "problem_queries": problem_queries,
            "input_issues": {
                "query_loader": query_issues,
                "relevance_loader": relevance_issues,
                "ranking_loader": ranking_issues,
            },
            "unknown_ids": {
                "annotation_queries_not_in_query_set": unknown_annotation_queries,
                "ranking_queries_not_in_query_set": unknown_ranking_queries,
            },
        },
        "point_estimates": {
            "per_query": per_query_rows,
            "by_layer": point_by_layer,
            "overall": point_by_strategy,
        },
        "bootstrap": {
            "method": (
                "stratified percentile bootstrap; query indices are sampled with "
                "replacement independently inside each layer; overall replicates "
                "reuse the layer replicates with original layer-size weights"
            ),
            "index_scheme": (
                "PCG64 seeded by SHA-256(purpose, config seed, layer_id); no global "
                "random state is used"
            ),
            "index_fingerprints": bootstrap["index_fingerprints"],
            "indices_file": "bootstrap_indices.json",
            "layer_metrics": bootstrap["layer_metrics"],
            "overall_metrics": bootstrap["overall_metrics"],
            "sample_size_sensitivity": bootstrap["sample_size_sensitivity"],
        },
        "pairwise": {
            "definition": (
                "A-B bootstrap difference; two-sided p-value comes from the "
                "null-centred paired bootstrap distribution; significance requires "
                "p < alpha and the difference CI to exclude zero"
            ),
            "comparisons": pairwise,
        },
        "recommendation": recommendation,
        "metric_self_check": {
            "implementation": (
                "primary: scalar Python loop path; reference: independent "
                "NumPy-vectorised path"
            ),
            "tolerance": tolerance,
            "comparisons": len(self_check_rows),
            "mismatch_count": len(mismatches),
            "max_abs_diff": max(
                (row["abs_diff"] for row in self_check_rows), default=0.0
            ),
            "within_tolerance": not mismatches,
            "mismatches": mismatches,
            "details_file": "metric_self_check.csv",
        },
    }
    if mismatches:
        report["metric_self_check"]["first_mismatch"] = mismatches[0]

    return {
        "report": report,
        "bootstrap_indices": bootstrap["indices"],
        "self_check_rows": self_check_rows,
    }


def _stratify_queries(
    queries: list[dict[str, Any]], relevance: dict[str, dict[str, float]]
) -> tuple[list[dict[str, Any]], dict[str, list[dict[str, Any]]]]:
    problem_queries: list[dict[str, Any]] = []
    layer_queries: dict[str, list[dict[str, Any]]] = {}
    for query in queries:
        reasons: list[str] = []
        if not query["task_type"]:
            reasons.append("missing_task_type")
        if not query["difficulty"]:
            reasons.append("missing_difficulty")
        if query["query_id"] not in relevance:
            reasons.append("missing_annotations")
        if reasons:
            problem_queries.append(
                {
                    "query_id": query["query_id"],
                    "task_type": query["task_type"],
                    "difficulty": query["difficulty"],
                    "reasons": reasons,
                    "has_annotations": query["query_id"] in relevance,
                }
            )
            continue
        layer_id = _layer_id(query["task_type"], query["difficulty"])
        layer_queries.setdefault(layer_id, []).append(query)

    for layer_id in layer_queries:
        layer_queries[layer_id].sort(key=lambda item: item["query_id"])
    problem_queries.sort(key=lambda item: item["query_id"])
    return problem_queries, layer_queries


def _layer_id(task_type: str, difficulty: str) -> str:
    return f"{task_type}::{difficulty}"


def _validate_ranking_coverage(
    strategies: list[str],
    rankings: dict[str, dict[str, list[str]]],
    layer_queries: dict[str, list[dict[str, Any]]],
) -> None:
    missing: list[dict[str, str]] = []
    valid_query_ids = {
        query["query_id"] for items in layer_queries.values() for query in items
    }
    for strategy in strategies:
        for query_id in sorted(valid_query_ids):
            if query_id not in rankings[strategy]:
                missing.append({"strategy": strategy, "query_id": query_id})
    if missing:
        raise DataError(
            "以下策略/查询组合缺少排序结果，无法在统一查询集上比较",
            missing,
        )


def _point_estimates(
    metric_values: dict[tuple[str, str], dict[str, float]],
    metric_names: list[str],
    strategies: list[str],
    layer_queries: dict[str, list[dict[str, Any]]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    metric_key = {name: name.split("@", 1)[0] for name in metric_names}
    layer_rows: list[dict[str, Any]] = []
    overall_rows: list[dict[str, Any]] = []

    for layer_id in sorted(layer_queries):
        ids = [item["query_id"] for item in layer_queries[layer_id]]
        sample = layer_queries[layer_id][0]
        for strategy in strategies:
            layer_rows.append(
                {
                    "scope": "layer",
                    "layer_id": layer_id,
                    "task_type": sample["task_type"],
                    "difficulty": sample["difficulty"],
                    "query_count": len(ids),
                    "strategy": strategy,
                    "metrics": {
                        name: float(
                            np.mean(
                                [
                                    metric_values[
                                        (metric_key[name], strategy)
                                    ][query_id]
                                    for query_id in ids
                                ]
                            )
                        )
                        for name in metric_names
                    },
                }
            )
    all_ids = sorted(
        query["query_id"]
        for items in layer_queries.values()
        for query in items
    )
    for strategy in strategies:
        overall_rows.append(
            {
                "scope": "overall",
                "layer_id": "overall",
                "query_count": len(all_ids),
                "strategy": strategy,
                "metrics": {
                    name: float(
                        np.mean(
                            [
                                metric_values[(metric_key[name], strategy)][query_id]
                                for query_id in all_ids
                            ]
                        )
                    )
                    for name in metric_names
                },
            }
        )
    return layer_rows, overall_rows


def _run_bootstrap(
    config: dict[str, Any],
    metric_names: list[str],
    metric_values: dict[tuple[str, str], dict[str, float]],
    strategies: list[str],
    layer_queries: dict[str, list[dict[str, Any]]],
    point_by_layer: list[dict[str, Any]],
    point_by_strategy: list[dict[str, Any]],
) -> dict[str, Any]:
    seed = int(config["seed"])
    samples = int(config["bootstrap_samples"])
    confidence = float(config["confidence_level"])
    quantiles = list(config["quantile_levels"])
    metric_key = {name: name.split("@", 1)[0] for name in metric_names}
    point_layer_map = {
        (row["layer_id"], row["strategy"], name): row["metrics"][name]
        for row in point_by_layer
        for name in metric_names
    }
    point_overall_map = {
        (row["strategy"], name): row["metrics"][name]
        for row in point_by_strategy
        for name in metric_names
    }

    indices: dict[str, np.ndarray] = {}
    fingerprints: dict[str, str] = {}
    layer_boot: dict[tuple[str, str, str], np.ndarray] = {}
    layer_metric_rows: list[dict[str, Any]] = []
    sensitivity_layers: list[dict[str, Any]] = []

    for layer_id in sorted(layer_queries):
        ids = [item["query_id"] for item in layer_queries[layer_id]]
        layer_indices = make_resample_indices(seed, layer_id, len(ids), samples)
        indices[layer_id] = layer_indices
        fingerprints[layer_id] = index_fingerprint(layer_indices)
        sensitivity_metrics: list[dict[str, Any]] = []
        for strategy in strategies:
            for metric in metric_names:
                values = np.asarray(
                    [
                        metric_values[(metric_key[metric], strategy)][query_id]
                        for query_id in ids
                    ],
                    dtype=float,
                )
                boot = bootstrap_means(values, layer_indices)
                layer_boot[(layer_id, strategy, metric)] = boot
                point = point_layer_map[(layer_id, strategy, metric)]
                summary = empirical_summary(boot, point, confidence, quantiles)
                alpha = (1.0 - confidence) / 2.0
                row = {
                    "scope": "layer",
                    "layer_id": layer_id,
                    "task_type": layer_queries[layer_id][0]["task_type"],
                    "difficulty": layer_queries[layer_id][0]["difficulty"],
                    "query_count": len(ids),
                    "strategy": strategy,
                    "metric": metric,
                    "confidence_level": confidence,
                    **summary,
                    "ci": {
                        "level": confidence,
                        "lower": summary["ci_lower"],
                        "upper": summary["ci_upper"],
                    },
                    "quantile_levels_used": [alpha, 1.0 - alpha],
                }
                layer_metric_rows.append(row)
                sensitivity_metrics.append(
                    {
                        "strategy": strategy,
                        "metric": metric,
                        "standard_error": summary["standard_error"],
                        "ci_width": summary["ci_width"],
                    }
                )
        sensitivity_layers.append(
            {
                "layer_id": layer_id,
                "query_count": len(ids),
                "stability": _stability_label(len(ids)),
                "note": _sensitivity_note(len(ids)),
                "metrics": sensitivity_metrics,
            }
        )

    layer_sizes = [
        len(layer_queries[layer_id]) for layer_id in sorted(layer_queries)
    ]
    overall_boot: dict[tuple[str, str], np.ndarray] = {}
    overall_metric_rows: list[dict[str, Any]] = []
    overall_sensitivity_metrics: list[dict[str, Any]] = []
    for strategy in strategies:
        for metric in metric_names:
            boot = combine_weighted_layer_means(
                [
                    layer_boot[(layer_id, strategy, metric)]
                    for layer_id in sorted(layer_queries)
                ],
                layer_sizes,
            )
            overall_boot[(strategy, metric)] = boot
            point = point_overall_map[(strategy, metric)]
            summary = empirical_summary(boot, point, confidence, quantiles)
            alpha = (1.0 - confidence) / 2.0
            overall_metric_rows.append(
                {
                    "scope": "overall",
                    "layer_id": "overall",
                    "query_count": sum(layer_sizes),
                    "strategy": strategy,
                    "metric": metric,
                    "confidence_level": confidence,
                    **summary,
                    "ci": {
                        "level": confidence,
                        "lower": summary["ci_lower"],
                        "upper": summary["ci_upper"],
                    },
                    "quantile_levels_used": [alpha, 1.0 - alpha],
                }
            )
            overall_sensitivity_metrics.append(
                {
                    "strategy": strategy,
                    "metric": metric,
                    "standard_error": summary["standard_error"],
                    "ci_width": summary["ci_width"],
                }
            )

    sensitivity = {
        "interpretation": (
            "Bootstrap intervals resample only the observed queries. Small layers "
            "can produce wide intervals even when the overall query count is large; "
            "narrower intervals require adding independent queries, not merely "
            "increasing bootstrap_samples."
        ),
        "thresholds": {
            "insufficient_below": 10,
            "limited_below": 30,
        },
        "layers": sensitivity_layers,
        "overall": {
            "query_count": sum(layer_sizes),
            "stability": _stability_label(sum(layer_sizes)),
            "note": _sensitivity_note(sum(layer_sizes)),
            "metrics": overall_sensitivity_metrics,
        },
    }
    return {
        "indices": indices,
        "index_fingerprints": fingerprints,
        "layer_metrics": layer_metric_rows,
        "overall_metrics": overall_metric_rows,
        "overall_boot": overall_boot,
        "layer_boot": layer_boot,
        "sample_size_sensitivity": sensitivity,
    }


def _stability_label(count: int) -> str:
    if count < 10:
        return "insufficient"
    if count < 30:
        return "limited"
    return "stable"


def _sensitivity_note(count: int) -> str:
    if count < 10:
        return (
            "有效查询数少于 10，区间和 p 值仅作探索性参考；应补充查询后复验。"
        )
    if count < 30:
        return (
            "有效查询数少于 30，重采样区间可能偏宽；建议结合新增查询做稳定性复验。"
        )
    return "该层查询数不少于 30，但仍应关注区间宽度和业务最小可感知差异。"


def _pairwise_comparisons(
    config: dict[str, Any],
    metric_names: list[str],
    strategies: list[str],
    layer_queries: dict[str, list[dict[str, Any]]],
    point_by_layer: list[dict[str, Any]],
    point_by_strategy: list[dict[str, Any]],
    bootstrap: dict[str, Any],
) -> list[dict[str, Any]]:
    confidence = float(config["confidence_level"])
    alpha = 1.0 - confidence
    quantiles = list(config["quantile_levels"])
    layer_point = {
        (row["layer_id"], row["strategy"], name): row["metrics"][name]
        for row in point_by_layer
        for name in metric_names
    }
    overall_point = {
        (row["strategy"], name): row["metrics"][name]
        for row in point_by_strategy
        for name in metric_names
    }
    pairs = [
        (strategies[first], strategies[second])
        for first in range(len(strategies))
        for second in range(first + 1, len(strategies))
    ]
    rows: list[dict[str, Any]] = []

    for layer_id in sorted(layer_queries):
        for metric in metric_names:
            for strategy_a, strategy_b in pairs:
                observed = (
                    layer_point[(layer_id, strategy_a, metric)]
                    - layer_point[(layer_id, strategy_b, metric)]
                )
                differences = (
                    bootstrap["layer_boot"][(layer_id, strategy_a, metric)]
                    - bootstrap["layer_boot"][(layer_id, strategy_b, metric)]
                )
                result = paired_bootstrap_test(
                    differences, observed, confidence, quantiles, alpha
                )
                rows.append(
                    {
                        "scope": "layer",
                        "layer_id": layer_id,
                        "task_type": layer_queries[layer_id][0]["task_type"],
                        "difficulty": layer_queries[layer_id][0]["difficulty"],
                        "query_count": len(layer_queries[layer_id]),
                        "metric": metric,
                        "strategy_a": strategy_a,
                        "strategy_b": strategy_b,
                        **result,
                    }
                )

    for metric in metric_names:
        for strategy_a, strategy_b in pairs:
            observed = (
                overall_point[(strategy_a, metric)]
                - overall_point[(strategy_b, metric)]
            )
            differences = (
                bootstrap["overall_boot"][(strategy_a, metric)]
                - bootstrap["overall_boot"][(strategy_b, metric)]
            )
            result = paired_bootstrap_test(
                differences, observed, confidence, quantiles, alpha
            )
            rows.append(
                {
                    "scope": "overall",
                    "layer_id": "overall",
                    "query_count": sum(
                        len(items) for items in layer_queries.values()
                    ),
                    "metric": metric,
                    "strategy_a": strategy_a,
                    "strategy_b": strategy_b,
                    **result,
                }
            )
    return rows


def _build_recommendation(
    metric_names: list[str],
    strategies: list[str],
    point_by_strategy: list[dict[str, Any]],
    bootstrap_overall_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    point = {
        (row["strategy"], metric): row["metrics"][metric]
        for row in point_by_strategy
        for metric in metric_names
    }
    intervals = {
        (row["strategy"], row["metric"]): {
            "lower": row["ci_lower"],
            "upper": row["ci_upper"],
        }
        for row in bootstrap_overall_rows
    }

    by_metric: dict[str, list[dict[str, Any]]] = {}
    for metric in metric_names:
        candidates = []
        for strategy in strategies:
            lower = intervals[(strategy, metric)]["lower"]
            value = point[(strategy, metric)]
            score = 0.5 * value + 0.5 * lower
            candidates.append(
                {
                    "strategy": strategy,
                    "point_estimate": value,
                    "ci_lower": lower,
                    "ci_upper": intervals[(strategy, metric)]["upper"],
                    "conservative_score": score,
                }
            )
        candidates.sort(
            key=lambda item: (
                -item["conservative_score"],
                -item["point_estimate"],
                -item["ci_lower"],
                item["strategy"],
            )
        )
        for rank, item in enumerate(candidates, start=1):
            item["rank"] = rank
        by_metric[metric] = candidates

    composite = []
    for strategy in strategies:
        metric_points = [point[(strategy, metric)] for metric in metric_names]
        metric_lowers = [intervals[(strategy, metric)]["lower"] for metric in metric_names]
        metric_uppers = [intervals[(strategy, metric)]["upper"] for metric in metric_names]
        avg_point = float(np.mean(metric_points))
        avg_lower = float(np.mean(metric_lowers))
        avg_upper = float(np.mean(metric_uppers))
        composite.append(
            {
                "strategy": strategy,
                "mean_point_estimate": avg_point,
                "mean_ci_lower": avg_lower,
                "mean_ci_upper": avg_upper,
                "conservative_score": 0.5 * avg_point + 0.5 * avg_lower,
            }
        )
    composite.sort(
        key=lambda item: (
            -item["conservative_score"],
            -item["mean_point_estimate"],
            -item["mean_ci_lower"],
            item["strategy"],
        )
    )
    for rank, item in enumerate(composite, start=1):
        item["rank"] = rank

    indistinguishable = []
    for metric in metric_names:
        for first in range(len(strategies)):
            for second in range(first + 1, len(strategies)):
                left = intervals[(strategies[first], metric)]
                right = intervals[(strategies[second], metric)]
                if max(left["lower"], right["lower"]) <= min(
                    left["upper"], right["upper"]
                ):
                    indistinguishable.append(
                        {
                            "scope": "overall",
                            "metric": metric,
                            "strategy_a": strategies[first],
                            "strategy_b": strategies[second],
                            "ci_a": left,
                            "ci_b": right,
                        }
                    )
    return {
        "policy": (
            "conservative_score = 0.5 * overall point estimate + 0.5 * "
            "overall CI lower bound; composite score is the mean of the metric "
            "scores. The lower bound protects against selecting a strategy whose "
            "point estimate is high only because of sampling noise."
        ),
        "by_metric": by_metric,
        "composite": composite,
        "recommended_strategy": composite[0]["strategy"] if composite else None,
        "indistinguishable_ci_pairs": indistinguishable,
    }


def _file_sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()
