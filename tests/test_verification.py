from __future__ import annotations

import numpy as np

from alias_kernel.executor import execute_plan
from alias_kernel.generator import generate_dataset
from alias_kernel.models import ScheduleConfig
from alias_kernel.planner import plan_groups
from alias_kernel.validation import validate_dataset
from alias_kernel.verification import dense_reference, verify_against_dense


def test_verification_identifies_group_and_first_mismatch():
    dataset = generate_dataset()
    validation = validate_dataset(dataset)
    schedule = ScheduleConfig(
        benchmark_warmups=0,
        benchmark_repeats=1,
        rtol=1e-9,
        atol=1e-10,
    )
    plans = plan_groups(dataset, validation.valid_groups, schedule)
    result = execute_plan(dataset, plans)
    corrupted = {
        group_id: scores.copy() for group_id, scores in result.groups.items()
    }
    corrupted["g00_medium_dense"][0, 0] += 1e-4
    verification = verify_against_dense(dataset, corrupted, schedule)
    assert not verification.consistent
    assert verification.groups_out_of_tolerance == ["g00_medium_dense"]
    assert verification.first_mismatch["group_id"] == "g00_medium_dense"
    assert verification.first_mismatch["row"] == 0
    assert verification.first_mismatch["col"] == 0
    assert verification.max_relative_error > 0


def test_dense_reference_is_independent_matrix_product():
    dataset = generate_dataset()
    group_id = "g06_wide_sparse"
    dense_x = dataset.features[group_id].to_dense()
    expected = dense_x @ dataset.weights[group_id]
    actual = dense_reference(dataset.features[group_id], dataset.weights[group_id])
    np.testing.assert_array_equal(actual, expected)
