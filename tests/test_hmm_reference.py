from __future__ import annotations

import numpy as np

from irrigation.hmm import HMMParameters, fit_hmm, forward_backward
from irrigation.reference import reference_forward_backward


def _params() -> HMMParameters:
    return HMMParameters(
        initial=np.array([0.25, 0.50, 0.25]),
        transition=np.array(
            [
                [0.88, 0.10, 0.02],
                [0.06, 0.88, 0.06],
                [0.02, 0.10, 0.88],
            ]
        ),
        means=np.array([0.26, 0.55, 0.84]),
        variances=np.array([0.006, 0.004, 0.006]),
    )


def test_forward_backward_matches_independent_reference():
    rng = np.random.default_rng(123)
    observations = np.clip(0.26 + 0.28 * rng.random(80), 0.03, 0.98)
    observations[::17] += 0.25
    variance_scale = np.where(np.arange(80) % 13 == 0, 2.2, 1.0)
    main = forward_backward(observations, _params(), variance_scale)
    reference = reference_forward_backward(
        observations, _params(), variance_scale
    )
    main_posterior = np.asarray(main["posterior"])
    ref_posterior = np.asarray(reference["posterior"])
    assert np.max(np.abs(main_posterior - ref_posterior)) <= 1e-10
    np.testing.assert_allclose(
        main_posterior.sum(axis=1), 1.0, atol=1e-12
    )
    assert abs(main["log_likelihood"] - reference["log_likelihood"]) <= 1e-10


def test_baum_welch_converges_and_improves_log_likelihood():
    rng = np.random.default_rng(456)
    states = np.repeat([0, 1, 2, 1, 0, 2], 20)
    means = np.array([0.25, 0.54, 0.83])
    observations = np.clip(
        means[states] + rng.normal(0, 0.035, size=states.size), 0.02, 0.99
    )
    initial = HMMParameters(
        initial=np.array([0.3, 0.4, 0.3]),
        transition=np.array(
            [
                [0.85, 0.13, 0.02],
                [0.07, 0.86, 0.07],
                [0.02, 0.13, 0.85],
            ]
        ),
        means=np.array([0.30, 0.55, 0.80]),
        variances=np.array([0.007, 0.006, 0.007]),
    )
    result = fit_hmm(
        observations,
        initial,
        initial.transition,
        prior_strength=5.0,
        mean_bounds=[(0.01, 0.40), (0.40, 0.70), (0.70, 0.99)],
        max_iterations=30,
        tolerance=1e-6,
    )
    assert result["n_iterations"] >= 2
    assert result["log_likelihood"] >= result["initial_log_likelihood"] - 1e-9
    assert (
        result["params"].means[0]
        < result["params"].means[1]
        < result["params"].means[2]
    )
    assert np.all(result["params"].variances >= 1e-4)
