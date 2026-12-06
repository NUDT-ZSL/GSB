from __future__ import annotations

import time
from typing import Any, Iterable

import numpy as np

from .models import (
    Dataset,
    ExecutionResult,
    GroupPlan,
    ScheduleConfig,
    SparseCSR,
)
from .planner import (
    INTER_GROUP_MERGE,
    INTRA_GROUP_BLOCK,
    WHOLE_GROUP_PAD,
    plan_groups,
)


def _stable_rankings(
    scores: np.ndarray, alias_names: tuple[str, ...]
) -> list[dict[str, Any]]:
    rankings: list[dict[str, Any]] = []
    alias_indices = np.arange(len(alias_names), dtype=np.int64)
    for sample_index in range(scores.shape[0]):
        # Primary key: descending score. Secondary key: ascending alias index.
        order = np.lexsort((alias_indices, -scores[sample_index]))
        items = [
            {
                "rank": rank + 1,
                "alias_index": int(alias_index),
                "alias": alias_names[int(alias_index)],
                "score": float(scores[sample_index, alias_index]),
            }
            for rank, alias_index in enumerate(order)
        ]
        rankings.append({"sample_index": sample_index, "items": items})
    return rankings


def _execute_intra_group(
    features: SparseCSR,
    weights: np.ndarray,
    plan: GroupPlan,
) -> np.ndarray:
    rows, aliases = features.rows, weights.shape[1]
    scores = np.zeros((rows, aliases), dtype=np.float64)
    if rows == 0 or aliases == 0:
        return scores
    row_blocks, active = features.nonempty_block_counts(
        plan.block_rows, plan.block_cols
    )
    for row_block, feature_block, _count in active:
        r0 = row_block * plan.block_rows
        r1 = min(r0 + plan.block_rows, rows)
        c0 = feature_block * plan.block_cols
        c1 = min(c0 + plan.block_cols, features.cols)
        x_block = features.block_dense(r0, r1, c0, c1)
        w_block = weights[c0:c1, :]
        scores[r0:r1, :] += x_block @ w_block
    # A sparse matrix with all-zero row blocks has no active blocks; that row
    # legitimately scores zero against every alias.
    return scores


def _execute_whole_group(
    features: SparseCSR,
    weights: np.ndarray,
    plan: GroupPlan,
) -> np.ndarray:
    rows, aliases = features.rows, weights.shape[1]
    if rows == 0 or aliases == 0:
        return np.zeros((rows, aliases), dtype=np.float64)
    capacity_rows = plan.capacity_rows
    capacity_features = plan.capacity_features
    padded_features = np.zeros(
        (capacity_rows, capacity_features), dtype=np.float64
    )
    padded_features[
        : rows, : features.cols
    ] = features.to_dense()
    padded_weights = np.zeros(
        (capacity_features, aliases), dtype=np.float64
    )
    padded_weights[: weights.shape[0], :] = weights
    scores = padded_features @ padded_weights
    return scores[:rows, :]


def _execute_merge_chunk(
    chunk_plans: list[GroupPlan],
    features: dict[str, SparseCSR],
    weights: dict[str, np.ndarray],
) -> dict[str, np.ndarray]:
    if not chunk_plans:
        return {}
    row_capacity = chunk_plans[0].capacity_rows
    feature_capacity = chunk_plans[0].capacity_features
    alias_capacity = chunk_plans[0].alias_capacity
    if any(
        plan.capacity_rows != row_capacity
        or plan.capacity_features != feature_capacity
        or plan.alias_capacity != alias_capacity
        for plan in chunk_plans
    ):
        raise ValueError("merge chunk plans disagree on common capacity")
    group_count = len(chunk_plans)
    if row_capacity == 0 or feature_capacity == 0 or alias_capacity == 0:
        return {
            plan.group_id: np.zeros(
                (features[plan.group_id].rows, weights[plan.group_id].shape[1]),
                dtype=np.float64,
            )
            for plan in chunk_plans
        }

    batch_features = np.zeros(
        (group_count * row_capacity, feature_capacity), dtype=np.float64
    )
    block_diagonal_weights = np.zeros(
        (feature_capacity, group_count * alias_capacity), dtype=np.float64
    )
    for group_index, plan in enumerate(chunk_plans):
        group_id = plan.group_id
        x = features[group_id]
        w = weights[group_id]
        row_offset = group_index * row_capacity
        alias_offset = group_index * alias_capacity
        batch_features[
            row_offset : row_offset + x.rows, : x.cols
        ] = x.to_dense()
        block_diagonal_weights[
            : w.shape[0], alias_offset : alias_offset + w.shape[1]
        ] = w

    batch_scores = batch_features @ block_diagonal_weights
    results: dict[str, np.ndarray] = {}
    for group_index, plan in enumerate(chunk_plans):
        group_id = plan.group_id
        rows = features[group_id].rows
        aliases = weights[group_id].shape[1]
        row_offset = group_index * row_capacity
        alias_offset = group_index * alias_capacity
        results[group_id] = batch_scores[
            row_offset : row_offset + rows,
            alias_offset : alias_offset + aliases,
        ].copy()
    return results


def execute_plan(
    dataset: Dataset,
    plans: Iterable[GroupPlan],
) -> ExecutionResult:
    """Execute a plan without mutating inputs or changing plan order."""
    started = time.perf_counter()
    plan_list = list(plans)
    if not plan_list:
        return ExecutionResult(groups={}, rankings={}, elapsed_seconds=0.0, plans=[])
    plan_ids = [plan.group_id for plan in plan_list]
    if len(set(plan_ids)) != len(plan_ids):
        raise ValueError("plans must contain exactly one entry per group")

    scores: dict[str, np.ndarray] = {}
    merge_chunks: dict[str, list[GroupPlan]] = {}
    for plan in plan_list:
        features = dataset.features.get(plan.group_id)
        weights = dataset.weights.get(plan.group_id)
        if features is None or weights is None:
            raise ValueError(f"plan references unavailable group {plan.group_id!r}")
        if plan.strategy == INTRA_GROUP_BLOCK:
            scores[plan.group_id] = _execute_intra_group(features, weights, plan)
        elif plan.strategy == WHOLE_GROUP_PAD:
            scores[plan.group_id] = _execute_whole_group(features, weights, plan)
        elif plan.strategy == INTER_GROUP_MERGE:
            chunk_id = plan.merge_chunk_id
            if not chunk_id:
                raise ValueError(
                    f"merge plan for {plan.group_id!r} has no merge_chunk_id"
                )
            merge_chunks.setdefault(chunk_id, []).append(plan)
        else:
            raise ValueError(
                f"unknown strategy {plan.strategy!r} for group {plan.group_id!r}"
            )

    for chunk_plans in merge_chunks.values():
        ordered = sorted(
            chunk_plans,
            key=lambda plan: (
                plan.merge_group_ids.index(plan.group_id)
                if plan.group_id in plan.merge_group_ids
                else len(plan.merge_group_ids)
            ),
        )
        chunk_scores = _execute_merge_chunk(
            ordered,
            features={
                plan.group_id: dataset.features[plan.group_id]
                for plan in ordered
                if dataset.features[plan.group_id] is not None
            },
            weights={
                plan.group_id: dataset.weights[plan.group_id]
                for plan in ordered
                if dataset.weights[plan.group_id] is not None
            },
        )
        scores.update(chunk_scores)

    rankings: dict[str, list[dict[str, Any]]] = {}
    spec_map = dataset.spec_map()
    for plan in plan_list:
        scores_for_group = scores[plan.group_id]
        alias_names = spec_map[plan.group_id].alias_names
        if scores_for_group.shape != (
            spec_map[plan.group_id].samples,
            len(alias_names),
        ):
            raise ValueError(
                f"{plan.group_id}: score shape {scores_for_group.shape} does not "
                "match declared samples/aliases"
            )
        rankings[plan.group_id] = _stable_rankings(scores_for_group, alias_names)

    elapsed = time.perf_counter() - started
    return ExecutionResult(
        groups=scores,
        rankings=rankings,
        elapsed_seconds=elapsed,
        plans=plan_list,
    )


def execute_strategy(
    dataset: Dataset,
    valid_group_ids: Iterable[str],
    schedule: ScheduleConfig,
    strategy: str,
) -> ExecutionResult:
    """Plan and execute one forced strategy, useful for comparison runs."""
    plans = plan_groups(
        dataset,
        valid_group_ids,
        schedule,
        forced_strategy=strategy,
    )
    return execute_plan(dataset, plans)


def benchmark_strategy(
    dataset: Dataset,
    valid_group_ids: Iterable[str],
    schedule: ScheduleConfig,
    strategy: str,
    *,
    warmups: int | None = None,
    repeats: int | None = None,
) -> ExecutionResult:
    """Median wall time over forced executions; rankings come from the last run."""
    warmup_count = schedule.benchmark_warmups if warmups is None else warmups
    repeat_count = schedule.benchmark_repeats if repeats is None else repeats
    if repeat_count <= 0:
        raise ValueError("repeats must be positive")
    plans = plan_groups(
        dataset, valid_group_ids, schedule, forced_strategy=strategy
    )
    return benchmark_plan(
        dataset,
        plans,
        warmups=warmup_count,
        repeats=repeat_count,
    )


def benchmark_plan(
    dataset: Dataset,
    plans: Iterable[GroupPlan],
    *,
    warmups: int | None = None,
    repeats: int | None = None,
) -> ExecutionResult:
    """Median wall time over a fixed plan; rankings come from the last run."""
    warmup_count = 1 if warmups is None else warmups
    repeat_count = 3 if repeats is None else repeats
    if repeat_count <= 0:
        raise ValueError("repeats must be positive")
    plan_list = list(plans)
    for _ in range(warmup_count):
        execute_plan(dataset, plan_list)
    timings: list[float] = []
    last_result: ExecutionResult | None = None
    for _ in range(repeat_count):
        result = execute_plan(dataset, plan_list)
        timings.append(result.elapsed_seconds)
        last_result = result
    if last_result is None:
        raise AssertionError("benchmark did not execute")
    last_result.elapsed_seconds = float(np.median(timings))
    last_result.plans = plan_list
    return last_result
