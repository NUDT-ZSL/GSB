"""Independent, deliberately scalar forward-backward reference path."""

from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np


def _logsumexp_scalar(values: Sequence[float]) -> float:
    maximum = max(values)
    if not math.isfinite(maximum):
        return maximum
    return maximum + math.log(sum(math.exp(value - maximum) for value in values))


def reference_forward_backward(
    observations: np.ndarray,
    params: Any,
    variance_scale: np.ndarray | None = None,
) -> dict[str, Any]:
    """Scalar log-space reference implementation.

    This path intentionally uses loops and Python's math module rather than
    NumPy matrix operations, and shares no computation code with
    ``irrigation.hmm.forward_backward``.
    """

    observations = [float(value) for value in np.asarray(observations)]
    days = len(observations)
    states = len(params.means)
    if days == 0:
        raise ValueError("observations must not be empty")
    if variance_scale is None:
        scales = [1.0] * days
    else:
        scales = [float(value) for value in np.asarray(variance_scale)]
        if len(scales) != days:
            raise ValueError("variance_scale length mismatch")

    means = [float(value) for value in params.means]
    variances = [float(value) for value in params.variances]
    transition = [
        [float(value) for value in row] for row in params.transition
    ]
    initial = [float(value) for value in params.initial]

    log_b: list[list[float]] = []
    for t in range(days):
        row: list[float] = []
        for state in range(states):
            variance = max(
                1e-300,
                variances[state] * scales[t],
            )
            residual = observations[t] - means[state]
            row.append(
                -0.5
                * (
                    math.log(2.0 * math.pi * variance)
                    + residual * residual / variance
                )
            )
        log_b.append(row)

    log_a: list[list[float]] = [[0.0] * states for _ in range(days)]
    for state in range(states):
        log_a[0][state] = (
            math.log(max(1e-300, initial[state]) + 0.0) + log_b[0][state]
        )
    for t in range(1, days):
        for state in range(states):
            incoming = [
                log_a[t - 1][previous]
                + math.log(max(1e-300, transition[previous][state]))
                for previous in range(states)
            ]
            log_a[t][state] = _logsumexp_scalar(incoming) + log_b[t][state]

    log_bb: list[list[float]] = [[0.0] * states for _ in range(days)]
    for t in range(days - 2, -1, -1):
        for state in range(states):
            outgoing = [
                math.log(max(1e-300, transition[state][next_state]))
                + log_b[t + 1][next_state]
                + log_bb[t + 1][next_state]
                for next_state in range(states)
            ]
            log_bb[t][state] = _logsumexp_scalar(outgoing)

    log_likelihood = _logsumexp_scalar(log_a[-1])
    posterior: list[list[float]] = []
    for t in range(days):
        row = [
            math.exp(log_a[t][state] + log_bb[t][state] - log_likelihood)
            for state in range(states)
        ]
        total = sum(row)
        posterior.append([value / total for value in row])

    return {
        "posterior": posterior,
        "log_likelihood": float(log_likelihood),
        "log_alpha": log_a,
        "log_beta": log_bb,
    }
