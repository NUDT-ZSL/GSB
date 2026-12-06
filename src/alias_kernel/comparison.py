from __future__ import annotations

from typing import Any, Iterable, Mapping

import numpy as np

from .executor import benchmark_plan, benchmark_strategy
from .models import Dataset, ExecutionResult, ScheduleConfig
from .planner import (
    ALL_STRATEGIES,
    INTER_GROUP_MERGE,
    INTRA_GROUP_BLOCK,
    STRATEGY_LABELS,
    WHOLE_GROUP_PAD,
    plan_groups,
)
from .verification import VerificationResult, verify_against_dense


ADAPTIVE = "adaptive"


def _rank_order(scores: np.ndarray) -> list[list[int]]:
    alias_indices = np.arange(scores.shape[1], dtype=np.int64)
    return [
        [int(value) for value in np.lexsort((alias_indices, -scores[row]))]
        for row in range(scores.shape[0])
    ]


def _strategy_row(
    *,
    strategy: str,
    result: ExecutionResult,
    verification: VerificationResult,
    adaptive_rank_orders: Mapping[str, list[list[int]]],
) -> dict[str, Any]:
    allocated = sum(plan.allocated_elements for plan in result.plans)
    padding = sum(plan.padding_elements for plan in result.plans)
    useful_ops = sum(plan.useful_ops for plan in result.plans)
    padded_ops = sum(plan.padded_ops for plan in result.plans)
    estimated_bytes = sum(plan.estimated_bytes for plan in result.plans)
    verification_by_group = {
        item["group_id"]: item for item in verification.per_group
    }
    per_group: list[dict[str, Any]] = []
    for plan in result.plans:
        group_id = plan.group_id
        group_verification = verification_by_group.get(group_id, {})
        rank_order = _rank_order(result.groups[group_id])
        ranking_matches_adaptive = rank_order == adaptive_rank_orders.get(group_id)
        per_group.append(
            {
                "group_id": group_id,
                "strategy": strategy,
                "within_tolerance": bool(
                    group_verification.get("within_tolerance", False)
                ),
                "max_abs_error": group_verification.get("max_abs_error"),
                "max_relative_error": group_verification.get(
                    "max_relative_error"
                ),
                "ranking_matches_adaptive": ranking_matches_adaptive,
                "score_consistent": bool(
                    group_verification.get("within_tolerance", False)
                    and ranking_matches_adaptive
                ),
            }
        )
    all_groups_consistent = all(
        item["score_consistent"] for item in per_group
    )
    return {
        "strategy": strategy,
        "label": (
            "自适应"
            if strategy == ADAPTIVE
            else STRATEGY_LABELS.get(strategy, strategy)
        ),
        "total_seconds": float(result.elapsed_seconds),
        "allocated_elements": int(allocated),
        "padding_elements": int(padding),
        "aggregate_padding_rate": (
            float(padding / allocated) if allocated else 0.0
        ),
        "useful_ops": int(useful_ops),
        "padded_ops": int(padded_ops),
        "compute_fill_rate": (
            float(1.0 - useful_ops / padded_ops) if padded_ops else 0.0
        ),
        "estimated_memory_bytes": int(estimated_bytes),
        "groups_out_of_tolerance": verification.groups_out_of_tolerance,
        "max_relative_error": verification.max_relative_error,
        "all_groups_consistent": all_groups_consistent,
        "per_group": per_group,
    }


def compare_strategies(
    dataset: Dataset,
    valid_group_ids: Iterable[str],
    schedule: ScheduleConfig,
    *,
    adaptive_plans=None,
    adaptive_result: ExecutionResult | None = None,
) -> dict[str, Any]:
    """Benchmark fixed strategies and the adaptive schedule on the same inputs."""
    valid_ids = list(valid_group_ids)
    if adaptive_plans is None:
        adaptive_plans = plan_groups(dataset, valid_ids, schedule)
    if adaptive_result is None:
        adaptive_result = benchmark_plan(
            dataset,
            adaptive_plans,
            warmups=schedule.benchmark_warmups,
            repeats=schedule.benchmark_repeats,
        )

    adaptive_verification = verify_against_dense(
        dataset, adaptive_result.groups, schedule
    )
    adaptive_ranks = {
        group_id: _rank_order(scores)
        for group_id, scores in adaptive_result.groups.items()
    }
    rows: list[dict[str, Any]] = []
    fixed_results: dict[str, ExecutionResult] = {}
    for strategy in ALL_STRATEGIES:
        result = benchmark_strategy(
            dataset,
            valid_ids,
            schedule,
            strategy,
            warmups=schedule.benchmark_warmups,
            repeats=schedule.benchmark_repeats,
        )
        fixed_results[strategy] = result
        verification = verify_against_dense(dataset, result.groups, schedule)
        rows.append(
            _strategy_row(
                strategy=strategy,
                result=result,
                verification=verification,
                adaptive_rank_orders=adaptive_ranks,
            )
        )
    rows.append(
        _strategy_row(
            strategy=ADAPTIVE,
            result=adaptive_result,
            verification=adaptive_verification,
            adaptive_rank_orders=adaptive_ranks,
        )
    )

    consistent_rows = [row for row in rows if row["all_groups_consistent"]]
    if not consistent_rows:
        raise RuntimeError("no strategy produced results within tolerance")
    min_time = max(min(row["total_seconds"] for row in consistent_rows), 1e-12)
    padding_values = [row["aggregate_padding_rate"] for row in consistent_rows]
    nonempty_padding = [value for value in padding_values if value > 0]
    min_padding = min(nonempty_padding) if nonempty_padding else 1.0
    for row in rows:
        time_norm = row["total_seconds"] / min_time
        padding_norm = (
            row["aggregate_padding_rate"] / min_padding
            if row["aggregate_padding_rate"] > 0
            else 1.0
        )
        row["weighted_objective"] = 0.65 * time_norm + 0.35 * padding_norm
    recommendation_pool = (
        [row for row in rows if row["strategy"] in ALL_STRATEGIES]
        if any(row["strategy"] == ADAPTIVE for row in rows)
        else rows
    )
    best = min(
        recommendation_pool,
        key=lambda row: (
            not row["all_groups_consistent"],
            row["weighted_objective"],
            row["total_seconds"],
        ),
    )
    fastest = min(consistent_rows, key=lambda row: row["total_seconds"])
    lowest_padding = min(
        consistent_rows, key=lambda row: row["aggregate_padding_rate"]
    )
    if best["strategy"] == ADAPTIVE:
        strategy_sentence = (
            "自适应调度按组混合三种策略，在耗时与填充之间取得更低加权目标"
        )
    else:
        strategy_sentence = (
            f"固定{STRATEGY_LABELS[best['strategy']]}策略的加权目标最低"
        )
    rationale = (
        f"{strategy_sentence}：总耗时 {best['total_seconds']:.6f}s，"
        f"聚合填充率 {best['aggregate_padding_rate']:.4f}。"
        f"最快策略为 {fastest['strategy']} ({fastest['total_seconds']:.6f}s)，"
        f"最低填充策略为 {lowest_padding['strategy']} "
        f"({lowest_padding['aggregate_padding_rate']:.4f})；"
        "推荐采用 65% 耗时、35% 填充率的归一化目标，避免只追逐局部最快。"
    )
    recommended_config = {
        "strategy": best["strategy"],
        "scheme_version": schedule.scheme_version,
        "block_rows": schedule.block_rows,
        "block_cols": schedule.block_cols,
        "block_padding_threshold": schedule.block_padding_threshold,
        "merge_size_ratio_threshold": schedule.merge_size_ratio_threshold,
        "merge_max_rows": schedule.merge_max_rows,
        "merge_max_groups": schedule.merge_max_groups,
        "rationale": rationale,
    }

    return {
        "comparison_rows": rows,
        "fixed_strategy_rows": [
            row for row in rows if row["strategy"] in ALL_STRATEGIES
        ],
        "adaptive_row": next(
            (row for row in rows if row["strategy"] == ADAPTIVE), None
        ),
        "recommended_strategy": best["strategy"],
        "best_fixed_strategy": min(
            (
                row
                for row in rows
                if row["strategy"] in ALL_STRATEGIES
            ),
            key=lambda row: row["weighted_objective"],
        )["strategy"],
        "recommended_config": recommended_config,
        "all_fixed_strategies_consistent": all(
            row["all_groups_consistent"]
            for row in rows
            if row["strategy"] in ALL_STRATEGIES
        ),
        "reference": "逐组独立稠密矩阵乘",
        "timing_scope": "kernel plan execution and stable ranking; excludes input generation and SQLite I/O",
    }


def recommend_strategy(strategy_comparison: Mapping[str, Any]) -> dict[str, Any]:
    return dict(strategy_comparison["recommended_config"])
