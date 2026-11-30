from statistics import NormalDist

import pytest

from app.statistics import (
    cumulative_alpha_spent,
    effect_and_interval,
    normalize_metric_name,
)


def test_obrien_fleming_boundary_matches_independent_formula() -> None:
    normal = NormalDist()
    alpha = 0.05
    max_looks = 10
    for look in (1, 4, 7, 10):
        fraction = look / max_looks
        expected = 2.0 * (
            1.0
            - normal.cdf(normal.inv_cdf(1.0 - alpha / 2.0) / (fraction**0.5))
        )
        observed, _ = cumulative_alpha_spent(
            look, alpha, "obrien_fleming", max_looks
        )
        assert observed == pytest.approx(expected, abs=1e-15)


def test_explicit_alpha_schedule_is_cumulative() -> None:
    spent, incremental = cumulative_alpha_spent(
        2, 0.05, "linear", 10, [0.01, 0.02, 0.05]
    )
    assert spent == 0.02
    assert incremental == 0.01


def test_proportion_effect_is_undetermined_for_tiny_samples() -> None:
    spec = normalize_metric_name("出水达标")
    assert spec is not None
    result = effect_and_interval([1.0], [0.0], spec, 5, 0.95)
    assert result["eligible"] is False
    assert result["effect"] is None
    assert result["confidence_interval"] is None
    assert result["undetermined_reason"] == "insufficient_samples_per_group"


def test_normal_approximation_interval_and_direction() -> None:
    spec = normalize_metric_name("吨水药耗")
    assert spec is not None
    result = effect_and_interval(
        [10.0, 11.0, 10.0, 11.0, 10.0],
        [6.0, 7.0, 6.0, 7.0, 6.0],
        spec,
        3,
        0.95,
    )
    assert result["eligible"] is True
    assert result["effect"] == -4.0
    assert result["direction"] == "treatment_better"
    assert result["confidence_interval"]["lower"] < result["effect"]
    assert result["confidence_interval"]["upper"] > result["effect"]
    assert result["p_value"] < 0.001
