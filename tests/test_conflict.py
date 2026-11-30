from __future__ import annotations

import torch

from sft_conflict.conflict import analyze_conflicts, recompute_conflict, task_conflict_scores
from sft_conflict.errors import NonFiniteGradientError


def test_conflict_matrix_normalized_and_symmetric():
    grads = {
        "a": torch.tensor([1.0, 0.0, 0.0]),
        "b": torch.tensor([0.0, 1.0, 0.0]),
        "c": torch.tensor([-1.0, 0.0, 0.0]),
    }
    result = analyze_conflicts(grads, round_index=0)
    matrix = result.conflict_matrix
    for row in matrix:
        for value in row:
            assert 0.0 <= value <= 1.0
    # a 与 c 方向完全相反，冲突强度应为 1.0。
    assert matrix[0][2] == 1.0
    # 对角线无冲突。
    assert all(matrix[i][i] == 0.0 for i in range(3))
    scores = task_conflict_scores(result)
    # a、c 与第三个正交任务的冲突为 0.5，二者之间为 1.0，均值 0.75。
    assert scores["a"] == scores["c"] == 0.75


def test_signed_projection_sign_marks_opposition():
    grads = {"a": torch.tensor([1.0, 1.0]), "b": torch.tensor([-1.0, -1.0])}
    result = analyze_conflicts(grads, round_index=1)
    assert result.projection_matrix[0][1] < 0
    assert result.projection_matrix[1][0] < 0


def test_non_finite_gradient_is_blocked():
    grads = {"a": torch.tensor([1.0, float("nan")]), "b": torch.tensor([0.0, 1.0])}
    try:
        analyze_conflicts(grads, round_index=2)
    except NonFiniteGradientError as exc:
        assert exc.error_code == "E_NON_FINITE_GRADIENT"
    else:
        raise AssertionError("非有限梯度必须被拦截")


def test_recompute_matches_original():
    grads = {"a": torch.randn(8), "b": torch.randn(8), "c": torch.randn(8)}
    original = analyze_conflicts(grads, round_index=3)
    again = recompute_conflict(
        original.gradient_vectors, original.task_names, round_index=3
    )
    assert again.conflict_matrix == original.conflict_matrix
    assert again.cosine_matrix == original.cosine_matrix
