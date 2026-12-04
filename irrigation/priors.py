"""Crop/irrigation driven transition priors shared by generation and HMM fitting."""

from __future__ import annotations

from typing import Any

import numpy as np

from .config import CROP_PROFILES, IRRIGATION_PROFILES


BASE_TRANSITION = np.array(
    [
        [0.86, 0.12, 0.02],
        [0.05, 0.90, 0.05],
        [0.02, 0.12, 0.86],
    ],
    dtype=float,
)


def crop_profile(zone: dict[str, Any]) -> dict[str, Any]:
    return CROP_PROFILES[zone["crop_type"]]


def irrigation_profile(zone: dict[str, Any]) -> dict[str, float]:
    return IRRIGATION_PROFILES[zone["irrigation_regime"]]


def seasonal_pressure(day_of_year: int, zone: dict[str, Any]) -> float:
    """Return a crop-stage water-pressure factor in [0, 1].

    Peak summer growth has a value near one, while the dormant/off-season
    period stays near 0.15.  This is the seasonality that makes the same zone's
    root-zone state differ between seasons.
    """

    crop = crop_profile(zone)
    start = crop["season_start_doy"]
    end = crop["season_end_doy"]
    if start <= day_of_year <= end:
        phase = (day_of_year - start) / max(1.0, float(end - start))
        return 0.18 + 0.82 * float(np.sin(np.pi * phase))
    if day_of_year < start:
        distance = min(abs(day_of_year - start), 365 - abs(day_of_year - start))
    else:
        distance = min(abs(day_of_year - end), 365 - abs(day_of_year - end))
    return float(np.clip(0.20 - distance / 180.0, 0.08, 0.20))


def transition_prior_matrix(
    zone: dict[str, Any],
    pressure: float,
    *,
    weather_rain: float = 0.0,
    weather_irrigation: float = 0.0,
    weather_evaporation: float = 0.0,
) -> np.ndarray:
    """Build a row-stochastic transition prior for one zone/day.

    The crop profile controls drought/excess sensitivity, and the irrigation
    regime controls how strongly a dry state can recover.  Optional daily
    weather terms allow the generator to produce physically plausible state
    transitions while the HMM uses the weather-free seasonal prior.
    """

    crop = crop_profile(zone)
    regime = irrigation_profile(zone)
    intensity = regime["intensity"]
    matrix = BASE_TRANSITION.copy()

    # Deficit persistence and recovery respond to irrigation intensity.
    matrix[0, 0] += regime["deficit_persistence"] - 0.035 * pressure * crop[
        "drought_sensitivity"
    ]
    matrix[0, 1] += regime["recovery_boost"] + 0.020 * intensity
    matrix[0, 2] += max(0.0, regime["excess_risk"] * 0.4)

    # Suitable state is pushed toward deficit by seasonal demand and toward
    # excess by irrigation intensity.
    matrix[1, 0] += (
        0.055 * pressure * crop["drought_sensitivity"]
        - 0.030 * intensity
    )
    matrix[1, 2] += (
        0.022 * pressure * crop["excess_sensitivity"]
        + max(0.0, regime["excess_risk"])
    )
    matrix[1, 1] = 1.0

    # Excess water drains/recover according to crop tolerance.
    matrix[2, 1] += (
        0.030 * intensity
        + 0.025 * pressure * crop["excess_sensitivity"]
    )
    matrix[2, 0] += 0.006 * pressure

    # Daily weather perturbation used by the deterministic generator.  The
    # HMM prior passes zeroes here because weather is part of the observation
    # process, not a re-estimated parameter.
    if weather_rain > 0.0:
        rain_signal = min(1.0, weather_rain / 35.0)
        matrix[0, 1] += 0.14 * rain_signal
        matrix[0, 2] += 0.06 * rain_signal
        matrix[1, 2] += 0.10 * rain_signal
        matrix[1, 0] -= 0.05 * rain_signal
        matrix[2, 1] -= 0.04 * rain_signal
    if weather_irrigation > 0.0:
        irrigation_signal = min(1.0, weather_irrigation / 30.0)
        matrix[0, 1] += 0.14 * irrigation_signal
        matrix[0, 2] += 0.02 * irrigation_signal
        matrix[1, 2] += 0.03 * irrigation_signal
        matrix[2, 1] += 0.015 * irrigation_signal
    if weather_evaporation > 0.0:
        evaporation_signal = min(1.0, weather_evaporation / 10.0)
        matrix[0, 1] -= 0.04 * evaporation_signal
        matrix[1, 0] += 0.08 * evaporation_signal
        matrix[2, 1] += 0.07 * evaporation_signal

    matrix = np.clip(matrix, 1e-6, None)
    matrix /= matrix.sum(axis=1, keepdims=True)
    return matrix


def initial_state_prior(zone: dict[str, Any], pressure: float) -> np.ndarray:
    crop = crop_profile(zone)
    regime = irrigation_profile(zone)
    deficit = (
        0.18
        + 0.33 * pressure * crop["drought_sensitivity"]
        - 0.10 * regime["intensity"]
    )
    excess = (
        0.08
        + 0.08 * pressure * crop["excess_sensitivity"]
        + 0.10 * regime["intensity"]
    )
    suitable = max(0.05, 1.0 - deficit - excess)
    prior = np.array([deficit, suitable, excess], dtype=float)
    return prior / prior.sum()
