"""Three-state Gaussian HMM with constrained Baum-Welch estimation."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .config import CROP_PROFILES, IRRIGATION_PROFILES
from .constants import STATE_LABELS
from .preprocessing import (
    FILL_FALLBACK,
    FILL_RANGE_LINEAR,
    FILL_RANGE_NEIGHBOR,
)
from .priors import initial_state_prior, transition_prior_matrix


@dataclass
class HMMParameters:
    initial: np.ndarray
    transition: np.ndarray
    means: np.ndarray
    variances: np.ndarray

    def copy(self) -> "HMMParameters":
        return HMMParameters(
            self.initial.copy(),
            self.transition.copy(),
            self.means.copy(),
            self.variances.copy(),
        )

    def as_dict(self, *, saturation: float | None = None) -> dict[str, Any]:
        result = {
            "initial_probabilities": [float(v) for v in self.initial],
            "transition_matrix": [
                [float(v) for v in row] for row in self.transition
            ],
            "emission_means_normalized": [float(v) for v in self.means],
            "emission_variances_normalized": [
                float(v) for v in self.variances
            ],
            "states": list(STATE_LABELS),
        }
        if saturation is not None:
            result["emission_means_physical"] = [
                float(v * saturation) for v in self.means
            ]
            result["emission_variances_physical"] = [
                float(v * saturation * saturation) for v in self.variances
            ]
            result["saturation"] = float(saturation)
        return result

    @classmethod
    def from_dict(cls, payload: dict[str, Any]) -> "HMMParameters":
        return cls(
            initial=np.asarray(payload["initial_probabilities"], dtype=float),
            transition=np.asarray(payload["transition_matrix"], dtype=float),
            means=np.asarray(payload["emission_means_normalized"], dtype=float),
            variances=np.asarray(
                payload["emission_variances_normalized"], dtype=float
            ),
        )


def _logsumexp(values: np.ndarray, axis: int) -> np.ndarray:
    maximum = np.max(values, axis=axis, keepdims=True)
    maximum = np.where(np.isfinite(maximum), maximum, 0.0)
    return (
        np.squeeze(maximum, axis=axis)
        + np.log(
            np.sum(
                np.exp(values - maximum),
                axis=axis,
            )
        )
    )


def emission_log_probabilities(
    observations: np.ndarray,
    params: HMMParameters,
    variance_scale: np.ndarray | None = None,
) -> np.ndarray:
    observations = np.asarray(observations, dtype=float)
    variance = params.variances[None, :]
    if variance_scale is not None:
        variance = variance * np.asarray(variance_scale, dtype=float)[:, None]
    variance = np.maximum(variance, 1e-12)
    residual = observations[:, None] - params.means[None, :]
    return -0.5 * (
        np.log(2.0 * np.pi * variance) + residual * residual / variance
    )


def forward_backward(
    observations: np.ndarray,
    params: HMMParameters,
    variance_scale: np.ndarray | None = None,
) -> dict[str, Any]:
    """Forward-backward posterior inference in log space.

    Returns the smoothed state posterior, transition responsibility counts and
    the total data log-likelihood.
    """

    observations = np.asarray(observations, dtype=float)
    days = observations.shape[0]
    states = params.means.shape[0]
    if days == 0:
        raise ValueError("observations must not be empty")

    log_emission = emission_log_probabilities(
        observations, params, variance_scale
    )
    log_transition = np.log(np.maximum(params.transition, 1e-300))
    log_initial = np.log(np.maximum(params.initial, 1e-300))

    log_alpha = np.empty((days, states), dtype=float)
    log_alpha[0] = log_initial + log_emission[0]
    for t in range(1, days):
        log_alpha[t] = log_emission[t] + _logsumexp(
            log_alpha[t - 1][:, None] + log_transition,
            axis=0,
        )

    log_beta = np.zeros((days, states), dtype=float)
    for t in range(days - 2, -1, -1):
        log_beta[t] = _logsumexp(
            log_transition
            + (log_emission[t + 1] + log_beta[t + 1])[None, :],
            axis=1,
        )

    log_likelihood = float(_logsumexp(log_alpha[-1], axis=0))
    posterior = np.exp(log_alpha + log_beta - log_likelihood)
    posterior /= np.maximum(
        posterior.sum(axis=1, keepdims=True), 1e-300
    )

    transition_counts = np.zeros((states, states), dtype=float)
    for t in range(days - 1):
        log_xi = (
            log_alpha[t][:, None]
            + log_transition
            + (log_emission[t + 1] + log_beta[t + 1])[None, :]
            - log_likelihood
        )
        transition_counts += np.exp(log_xi)

    return {
        "posterior": posterior,
        "log_likelihood": log_likelihood,
        "transition_counts": transition_counts,
        "log_alpha": log_alpha,
        "log_beta": log_beta,
    }


def observation_weights_and_variance_scale(
    fill_sources: list[str], config: dict[str, Any]
) -> tuple[np.ndarray, np.ndarray]:
    """Down-weight and inflate uncertainty for imputed sensor days."""

    hmm_config = config.get("hmm", {})
    interpolated_weight = float(
        hmm_config.get("interpolated_emission_weight", 0.55)
    )
    variance_inflation = float(
        hmm_config.get("missing_variance_inflation", 1.8)
    )
    weights = np.ones(len(fill_sources), dtype=float)
    variance_scale = np.ones(len(fill_sources), dtype=float)
    for t, source in enumerate(fill_sources):
        if source == FILL_FALLBACK:
            weights[t] = min(interpolated_weight, 0.35)
            variance_scale[t] = 2.6
        elif source in {FILL_RANGE_LINEAR, FILL_RANGE_NEIGHBOR}:
            weights[t] = 0.45
            variance_scale[t] = 2.1
        elif source != "observed":
            weights[t] = interpolated_weight
            variance_scale[t] = variance_inflation
    return weights, variance_scale


def _state_mean_bounds(zone: dict[str, Any]) -> list[tuple[float, float]]:
    saturation = float(zone["soil"]["saturation"])
    lower = float(zone["soil"]["lower_threshold"]) / saturation
    upper = float(zone["soil"]["upper_threshold"]) / saturation
    lower = min(max(lower, 0.02), 0.96)
    upper = max(min(upper, 0.98), lower + 0.02)
    return [
        (0.001, lower),
        (lower, upper),
        (upper, 0.999),
    ]


def initialize_parameters(
    zone: dict[str, Any],
    observations: np.ndarray,
    seasonal_pressures: np.ndarray | None = None,
    config: dict[str, Any] | None = None,
) -> tuple[HMMParameters, np.ndarray, dict[str, Any]]:
    observations = np.asarray(observations, dtype=float)
    if observations.shape[0] == 0:
        raise ValueError("observations must not be empty")
    pressure = (
        float(np.mean(seasonal_pressures))
        if seasonal_pressures is not None and len(seasonal_pressures)
        else 0.5
    )
    priors = transition_prior_matrix(zone, pressure)
    initial = initial_state_prior(zone, pressure)

    saturation = float(zone["soil"]["saturation"])
    soil = zone["soil"]
    configured = soil.get("state_moisture_means")
    if configured:
        physical_means = np.array(
            [
                float(configured["deficit"]),
                float(configured["suitable"]),
                float(configured["excess"]),
            ]
        )
    else:
        lower = float(soil["lower_threshold"])
        upper = float(soil["upper_threshold"])
        physical_means = np.array(
            [
                max(0.01, lower * 0.62),
                (lower + upper) / 2.0,
                (upper + saturation) / 2.0,
            ]
        )
    means = np.clip(physical_means / saturation, 0.001, 0.999)
    bounds = _state_mean_bounds(zone)
    for index, (low, high) in enumerate(bounds):
        means[index] = float(np.clip(means[index], low, high))

    sensor_sigma_physical = float(
        (config or {}).get("hmm", {}).get(
            "initial_emission_sigma_physical",
            max(0.008, (float(soil["upper_threshold"]) - float(soil["lower_threshold"])) / 8.0),
        )
    )
    sigma = max(1e-4, sensor_sigma_physical / saturation)
    variances = np.array([sigma * sigma] * 3, dtype=float)

    # A weak first-observation likelihood sharpens the initial state prior,
    # while leaving the crop/season prior dominant.
    first = observations[0]
    density = np.exp(
        -0.5 * ((first - means) ** 2) / np.maximum(variances, 1e-12)
    )
    initial = initial * (0.5 + 0.5 * density)
    initial = np.maximum(initial, 1e-6)
    initial /= initial.sum()

    params = HMMParameters(initial, priors, means, variances)
    prior_info = {
        "seasonal_pressure_mean": pressure,
        "crop_type": zone["crop_type"],
        "irrigation_regime": zone["irrigation_regime"],
        "crop_water_demand": float(
            CROP_PROFILES[zone["crop_type"]]["water_demand"]
        ),
        "irrigation_intensity": float(
            IRRIGATION_PROFILES[zone["irrigation_regime"]]["intensity"]
        ),
        "state_mean_bounds_normalized": [
            [float(low), float(high)] for low, high in bounds
        ],
    }
    return params, priors, prior_info


def fit_hmm(
    observations: np.ndarray,
    initial_params: HMMParameters,
    prior_transition: np.ndarray,
    *,
    prior_strength: float = 7.0,
    variance_floor: float = 1e-4,
    mean_bounds: list[tuple[float, float]] | None = None,
    observation_weights: np.ndarray | None = None,
    variance_scale: np.ndarray | None = None,
    max_iterations: int = 40,
    tolerance: float = 1e-5,
) -> dict[str, Any]:
    """Estimate transition and Gaussian emission parameters by Baum-Welch."""

    observations = np.asarray(observations, dtype=float)
    days = observations.shape[0]
    states = initial_params.means.shape[0]
    params = initial_params.copy()
    if observation_weights is None:
        observation_weights = np.ones(days, dtype=float)
    observation_weights = np.asarray(observation_weights, dtype=float)

    initial_fb = forward_backward(observations, params, variance_scale)
    previous_log_likelihood = initial_fb["log_likelihood"]
    iteration_records: list[dict[str, Any]] = []
    converged = False

    for iteration in range(1, int(max_iterations) + 1):
        fb = forward_backward(observations, params, variance_scale)
        posterior = fb["posterior"]
        weighted_gamma = posterior * observation_weights[:, None]

        # Constrained transition update: the crop/irrigation prior acts as
        # pseudo-counts, preventing an unconstrained and unstable estimate.
        expected_counts = fb["transition_counts"]
        updated_transition = expected_counts + float(prior_strength) * prior_transition
        updated_transition = np.maximum(updated_transition, 1e-9)
        updated_transition /= updated_transition.sum(axis=1, keepdims=True)

        state_mass = weighted_gamma.sum(axis=0)
        updated_means = params.means.copy()
        updated_variances = params.variances.copy()
        for state in range(states):
            if state_mass[state] <= 1e-9:
                continue
            updated_means[state] = float(
                np.sum(weighted_gamma[:, state] * observations)
                / state_mass[state]
            )
            centred = observations - updated_means[state]
            updated_variances[state] = float(
                np.sum(weighted_gamma[:, state] * centred * centred)
                / state_mass[state]
            )
            if mean_bounds is not None:
                low, high = mean_bounds[state]
                updated_means[state] = float(
                    np.clip(updated_means[state], low, high)
                )
            updated_variances[state] = max(
                float(variance_floor), updated_variances[state]
            )

        candidate = HMMParameters(
            params.initial.copy(),
            updated_transition,
            updated_means,
            updated_variances,
        )
        candidate_fb = forward_backward(
            observations, candidate, variance_scale
        )
        log_likelihood = float(candidate_fb["log_likelihood"])
        improvement = log_likelihood - previous_log_likelihood

        iteration_records.append(
            {
                "iteration": iteration,
                "log_likelihood": log_likelihood,
                "improvement": improvement,
                "transition_matrix": [
                    [float(value) for value in row]
                    for row in candidate.transition
                ],
                "emission_means_normalized": [
                    float(value) for value in candidate.means
                ],
                "emission_variances_normalized": [
                    float(value) for value in candidate.variances
                ],
            }
        )
        params = candidate
        previous_log_likelihood = log_likelihood

        if improvement < float(tolerance) and iteration >= 2:
            converged = True
            break

    final_fb = forward_backward(observations, params, variance_scale)
    return {
        "params": params,
        "posterior": final_fb["posterior"],
        "log_likelihood": float(final_fb["log_likelihood"]),
        "transition_counts": final_fb["transition_counts"],
        "iterations": iteration_records,
        "converged": converged,
        "initial_log_likelihood": float(initial_fb["log_likelihood"]),
        "n_iterations": len(iteration_records),
        "variance_scale": (
            np.asarray(variance_scale, dtype=float).tolist()
            if variance_scale is not None
            else [1.0] * days
        ),
        "observation_weights": observation_weights.tolist(),
    }


def parameter_drift(
    initial: HMMParameters, final: HMMParameters, saturation: float
) -> dict[str, Any]:
    return {
        "transition_max_abs_change": float(
            np.max(np.abs(final.transition - initial.transition))
        ),
        "emission_means_physical_change": [
            float((final.means[i] - initial.means[i]) * saturation)
            for i in range(3)
        ],
        "emission_variances_physical_change": [
            float(
                (final.variances[i] - initial.variances[i])
                * saturation
                * saturation
            )
            for i in range(3)
        ],
    }


def fit_zone_hmm(
    zone_payload: dict[str, Any],
    preprocessed_zone: dict[str, Any],
    zone: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    matrix = np.asarray(
        preprocessed_zone["normalized_observation_matrix"], dtype=float
    )
    observations = matrix[:, 0]
    pressures = np.asarray(zone_payload["seasonal_pressure"], dtype=float)
    initial_params, prior, prior_info = initialize_parameters(
        zone, observations, pressures, config
    )
    weights, variance_scale = observation_weights_and_variance_scale(
        preprocessed_zone["fill_sources"]["soil_moisture"], config
    )
    hmm_config = config.get("hmm", {})
    fit = fit_hmm(
        observations,
        initial_params,
        prior,
        prior_strength=float(
            hmm_config.get("transition_prior_strength", 7.0)
        ),
        variance_floor=float(
            hmm_config.get("emission_variance_floor", 1e-4)
        ),
        mean_bounds=_state_mean_bounds(zone),
        observation_weights=weights,
        variance_scale=variance_scale,
        max_iterations=int(hmm_config.get("max_iterations", 40)),
        tolerance=float(hmm_config.get("convergence_tolerance", 1e-5)),
    )
    saturation = float(zone["soil"]["saturation"])
    final_params: HMMParameters = fit["params"]
    posterior = np.asarray(fit["posterior"], dtype=float)
    map_state = np.argmax(posterior, axis=1)
    posterior_list = [
        [float(value) for value in row] for row in posterior
    ]
    return {
        "zone_id": zone["zone_id"],
        "initial_parameters": initial_params.as_dict(saturation=saturation),
        "prior_parameters": {
            "transition_matrix": [
                [float(value) for value in row] for row in prior
            ],
            **prior_info,
        },
        "final_parameters": final_params.as_dict(saturation=saturation),
        "parameter_drift": parameter_drift(
            initial_params, final_params, saturation
        ),
        "log_likelihood": fit["log_likelihood"],
        "initial_log_likelihood": fit["initial_log_likelihood"],
        "converged": bool(fit["converged"]),
        "n_iterations": int(fit["n_iterations"]),
        "iterations": fit["iterations"],
        "state_posterior": posterior_list,
        "posterior": posterior_list,
        "map_state_index": map_state.tolist(),
        "map_state_label": [STATE_LABELS[index] for index in map_state],
        "posterior_confidence": [
            float(row.max()) for row in posterior
        ],
        "variance_scale": fit["variance_scale"],
        "observation_weights": fit["observation_weights"],
    }
