from __future__ import annotations

import numpy as np

from alias_kernel.comparison import compare_strategies
from alias_kernel.executor import execute_plan, execute_strategy
from alias_kernel.generator import generate_dataset
from alias_kernel.models import ScheduleConfig
from alias_kernel.planner import (
    ALL_STRATEGIES,
    INTER_GROUP_MERGE,
    INTRA_GROUP_BLOCK,
    WHOLE_GROUP_PAD,
    plan_groups,
)
from alias_kernel.validation import validate_dataset
from alias_kernel.verification import dense_reference, verify_against_dense


def test_adaptive_plan_hits_all_three_branches_and_boundaries():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    schedule = ScheduleConfig(benchmark_warmups=0, benchmark_repeats=1)
    plans = plan_groups(dataset, validation.valid_groups, schedule)
    by_id = {plan.group_id: plan for plan in plans}
    assert by_id["g00_medium_dense"].strategy == WHOLE_GROUP_PAD
    assert by_id["g01_sparse_block"].strategy == INTRA_GROUP_BLOCK
    assert by_id["g02_tiny_merge_a"].strategy == INTER_GROUP_MERGE
    assert by_id["g03_tiny_merge_b"].strategy == INTER_GROUP_MERGE
    assert by_id["g04_empty_boundary"].strategy == WHOLE_GROUP_PAD
    assert by_id["g05_extreme_sparse"].strategy == INTRA_GROUP_BLOCK
    assert by_id["g06_wide_sparse"].strategy == INTRA_GROUP_BLOCK
    assert by_id["g07_large_dense"].strategy == WHOLE_GROUP_PAD
    assert by_id["g02_tiny_merge_a"].merge_group_ids == (
        "g02_tiny_merge_a",
        "g03_tiny_merge_b",
    )
    assert by_id["g05_extreme_sparse"].actual_block_shape == (32, 64)
    assert by_id["g04_empty_boundary"].allocated_elements == 0


def test_all_strategies_match_dense_reference():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    schedule = ScheduleConfig(benchmark_warmups=0, benchmark_repeats=1)
    for strategy in ALL_STRATEGIES:
        result = execute_strategy(
            dataset, validation.valid_groups, schedule, strategy
        )
        verification = verify_against_dense(dataset, result.groups, schedule)
        assert verification.consistent, (strategy, verification.to_dict())
        for group_id, observed in result.groups.items():
            expected = dense_reference(
                dataset.features[group_id], dataset.weights[group_id]
            )
            np.testing.assert_allclose(
                observed,
                expected,
                rtol=schedule.rtol,
                atol=schedule.atol,
                equal_nan=False,
            )


def test_stable_alias_ties_use_alias_index_ascending():
    dataset = generate_dataset()
    group_id = "g03_tiny_merge_b"
    weights = dataset.weights[group_id]
    assert weights is not None
    weights[:, :] = 1.0
    validation = validate_dataset(dataset)
    schedule = ScheduleConfig(benchmark_warmups=0, benchmark_repeats=1)
    plans = plan_groups(dataset, validation.valid_groups, schedule)
    result = execute_plan(dataset, plans)
    first_ranking = result.rankings[group_id][0]["items"]
    assert [item["alias_index"] for item in first_ranking] == list(
        range(len(first_ranking))
    )


def test_strategy_comparison_reports_consistency_and_recommendation():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    schedule = ScheduleConfig(benchmark_warmups=0, benchmark_repeats=1)
    plans = plan_groups(dataset, validation.valid_groups, schedule)
    from alias_kernel.executor import benchmark_plan

    adaptive = benchmark_plan(dataset, plans, warmups=0, repeats=1)
    comparison = compare_strategies(
        dataset,
        validation.valid_groups,
        schedule,
        adaptive_plans=plans,
        adaptive_result=adaptive,
    )
    assert comparison["all_fixed_strategies_consistent"] is True
    assert len(comparison["fixed_strategy_rows"]) == 3
    assert comparison["recommended_strategy"] in {
        *ALL_STRATEGIES,
        "adaptive",
    }
    for row in comparison["fixed_strategy_rows"]:
        assert all(
            group["score_consistent"] for group in row["per_group"]
        )
