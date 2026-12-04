"""Missing-value imputation, physical range checks, and normalization."""

from __future__ import annotations

from typing import Any

import numpy as np

from .constants import DEFAULT_PHYSICAL_RANGES, SENSOR_VARIABLES


FILL_OBSERVED = "observed"
FILL_LINEAR = "linear_interpolation"
FILL_RANGE_LINEAR = "range_rejected_linear_interpolation"
FILL_NEIGHBOR = "neighbor_mean"
FILL_RANGE_NEIGHBOR = "range_rejected_neighbor_mean"
FILL_ZERO = "missing_as_zero"
FILL_RANGE_ZERO = "range_rejected_as_zero"
FILL_FALLBACK = "all_missing_fallback"


def _zone_ranges(zone: dict[str, Any]) -> dict[str, tuple[float, float]]:
    ranges = {
        name: tuple(DEFAULT_PHYSICAL_RANGES[name])
        for name in SENSOR_VARIABLES
    }
    for name, limits in zone.get("physical_ranges", {}).items():
        if name in ranges and len(limits) == 2:
            ranges[name] = (float(limits[0]), float(limits[1]))
    ranges["soil_moisture"] = (
        float(ranges["soil_moisture"][0]),
        float(zone["soil"]["saturation"]),
    )
    return ranges


def _as_float_series(values: list[Any]) -> np.ndarray:
    result = np.empty(len(values), dtype=float)
    for index, value in enumerate(values):
        if value is None:
            result[index] = np.nan
        else:
            result[index] = float(value)
    return result


def _valid_mask(values: np.ndarray, low: float, high: float) -> np.ndarray:
    return np.isfinite(values) & (values >= low) & (values <= high)


def _linear_fill(
    values: np.ndarray,
    valid: np.ndarray,
    *,
    low: float,
    high: float,
    fallback: float,
    rejected_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    """Linearly interpolate missing values over a daily series.

    Valid points at either end extend as the nearest valid observation.  The
    output is always clipped to the physical interval, and every cell records
    how it was obtained.
    """

    days = values.shape[0]
    filled = values.copy()
    sources = [
        FILL_OBSERVED if valid[t] else (FILL_RANGE_LINEAR if rejected_mask is not None and rejected_mask[t] else FILL_LINEAR)
        for t in range(days)
    ]
    valid_indices = np.flatnonzero(valid)
    if valid_indices.size == 0:
        filled[:] = float(np.clip(fallback, low, high))
        sources = [FILL_FALLBACK] * days
        return filled, np.zeros(days, dtype=bool), sources

    if valid_indices.size < days:
        missing_indices = np.flatnonzero(~valid)
        filled[missing_indices] = np.interp(
            missing_indices,
            valid_indices,
            values[valid_indices],
        )
    filled = np.clip(filled, low, high)
    return filled, ~valid, sources


def _neighbor_mean_fill(
    values: np.ndarray,
    valid: np.ndarray,
    *,
    low: float,
    high: float,
    fallback: float,
    rejected_mask: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    days = values.shape[0]
    filled = values.copy()
    sources = [
        FILL_OBSERVED if valid[t] else (FILL_RANGE_NEIGHBOR if rejected_mask is not None and rejected_mask[t] else FILL_NEIGHBOR)
        for t in range(days)
    ]
    valid_indices = np.flatnonzero(valid)
    if valid_indices.size == 0:
        filled[:] = float(np.clip(fallback, low, high))
        return filled, np.zeros(days, dtype=bool), [FILL_FALLBACK] * days

    for t in np.flatnonzero(~valid):
        before = valid_indices[valid_indices < t]
        after = valid_indices[valid_indices > t]
        if before.size and after.size:
            value = 0.5 * (values[before[-1]] + values[after[0]])
            source = FILL_NEIGHBOR
        elif before.size:
            value = values[before[-1]]
            source = FILL_NEIGHBOR
        elif after.size:
            value = values[after[0]]
            source = FILL_NEIGHBOR
        else:  # pragma: no cover - guarded by valid_indices.size
            value = fallback
            source = FILL_FALLBACK
        if rejected_mask is not None and rejected_mask[t]:
            source = FILL_RANGE_NEIGHBOR
        filled[t] = float(np.clip(value, low, high))
        sources[t] = source
    return filled, ~valid, sources


def _zero_fill(
    values: np.ndarray,
    valid: np.ndarray,
    *,
    rejected_mask: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, list[str]]:
    filled = values.copy()
    sources = [
        FILL_OBSERVED if valid[t] else (FILL_RANGE_ZERO if rejected_mask[t] else FILL_ZERO)
        for t in range(values.shape[0])
    ]
    filled[~valid] = 0.0
    return filled, ~valid, sources


def _missing_runs(
    raw_mask: np.ndarray,
    *,
    dates: list[str],
    variables: list[str],
) -> list[dict[str, Any]]:
    runs: list[dict[str, Any]] = []
    start: int | None = None
    for t, missing in enumerate(raw_mask.tolist()):
        if missing and start is None:
            start = t
        if not missing and start is not None:
            runs.append(
                {
                    "start_index": start,
                    "end_index": t - 1,
                    "start_date": dates[start],
                    "end_date": dates[t - 1],
                    "length_days": t - start,
                    "variables": variables,
                }
            )
            start = None
    if start is not None:
        runs.append(
            {
                "start_index": start,
                "end_index": len(raw_mask) - 1,
                "start_date": dates[start],
                "end_date": dates[-1],
                "length_days": len(raw_mask) - start,
                "variables": variables,
            }
        )
    return runs


def _normalisation_ranges(
    zone: dict[str, Any], physical: dict[str, tuple[float, float]]
) -> dict[str, tuple[float, float]]:
    ranges = dict(physical)
    ranges["soil_moisture"] = (0.0, float(zone["soil"]["saturation"]))
    return ranges


def _round(value: float, digits: int = 8) -> float:
    return round(float(value), digits)


def preprocess_zone(
    zone_payload: dict[str, Any],
    zone_config: dict[str, Any],
    dates: list[str],
    config: dict[str, Any],
) -> dict[str, Any]:
    ranges = _zone_ranges(zone_config)
    raw_arrays = {
        name: _as_float_series(zone_payload["observations"][name])
        for name in SENSOR_VARIABLES
    }
    observed_mask = {
        name: np.isfinite(raw_arrays[name]) for name in SENSOR_VARIABLES
    }
    valid = {
        name: _valid_mask(raw_arrays[name], *ranges[name])
        for name in SENSOR_VARIABLES
    }
    rejected = {
        name: observed_mask[name] & ~valid[name]
        for name in SENSOR_VARIABLES
    }

    imputed: dict[str, np.ndarray] = {}
    sources: dict[str, list[str]] = {}
    imputed_mask: dict[str, np.ndarray] = {}
    fallbacks = {
        "soil_moisture": float(zone_config["irrigation"]["target_moisture"]),
        "temperature": 16.0,
        "precipitation": 0.0,
        "evaporation": 3.0,
    }

    low, high = ranges["soil_moisture"]
    imputed["soil_moisture"], imputed_mask["soil_moisture"], sources[
        "soil_moisture"
    ] = _linear_fill(
        raw_arrays["soil_moisture"],
        valid["soil_moisture"],
        low=low,
        high=high,
        fallback=fallbacks["soil_moisture"],
        rejected_mask=rejected["soil_moisture"],
    )

    low, high = ranges["precipitation"]
    imputed["precipitation"], imputed_mask["precipitation"], sources[
        "precipitation"
    ] = _zero_fill(
        raw_arrays["precipitation"],
        valid["precipitation"],
        rejected_mask=rejected["precipitation"],
    )

    for name in ("temperature", "evaporation"):
        low, high = ranges[name]
        imputed[name], imputed_mask[name], sources[name] = _neighbor_mean_fill(
            raw_arrays[name],
            valid[name],
            low=low,
            high=high,
            fallback=fallbacks[name],
            rejected_mask=rejected[name],
        )

    normalisation = _normalisation_ranges(zone_config, ranges)
    normalised: dict[str, np.ndarray] = {}
    for name in SENSOR_VARIABLES:
        low, high = normalisation[name]
        span = max(high - low, 1e-12)
        normalised[name] = np.clip(
            (imputed[name] - low) / span,
            0.0,
            1.0,
        )

    matrix = np.column_stack(
        [normalised[name] for name in SENSOR_VARIABLES]
    )

    raw_missing_any = np.zeros(len(dates), dtype=bool)
    for name in SENSOR_VARIABLES:
        raw_missing_any |= ~observed_mask[name]
        raw_missing_any |= rejected[name]

    raw_runs = _missing_runs(
        raw_missing_any,
        dates=dates,
        variables=list(SENSOR_VARIABLES),
    )
    runs_by_sensor = {
        name: _missing_runs(
            ~observed_mask[name] | rejected[name],
            dates=dates,
            variables=[name],
        )
        for name in SENSOR_VARIABLES
    }

    effective_counts = {
        name: int(valid[name].sum()) for name in SENSOR_VARIABLES
    }
    missing_counts = {
        name: int((~observed_mask[name]).sum()) for name in SENSOR_VARIABLES
    }
    out_of_range_counts = {
        name: int(rejected[name].sum()) for name in SENSOR_VARIABLES
    }
    imputed_counts = {
        name: int(imputed_mask[name].sum()) for name in SENSOR_VARIABLES
    }
    complete_case_count = int(
        np.all(
            np.column_stack([valid[name] for name in SENSOR_VARIABLES]),
            axis=1,
        ).sum()
    )

    daily_missing_context: list[dict[str, Any]] = []
    for t in range(len(dates)):
        containing = [
            run
            for run in raw_runs
            if run["start_index"] <= t <= run["end_index"]
        ]
        previous_missing = [
            run["end_index"]
            for run in raw_runs
            if run["end_index"] < t
        ]
        next_missing = [
            run["start_index"]
            for run in raw_runs
            if run["start_index"] > t
        ]
        daily_missing_context.append(
            {
                "any_missing_or_rejected": bool(raw_missing_any[t]),
                "in_missing_run": bool(containing),
                "run_length": (
                    int(containing[0]["length_days"]) if containing else 0
                ),
                "days_since_last_missing": (
                    t - max(previous_missing) if previous_missing else None
                ),
                "days_until_next_missing": (
                    min(next_missing) - t if next_missing else None
                ),
            }
        )

    management_series = _as_float_series(
        zone_payload.get("management", {}).get(
            "irrigation_mm", [0.0] * len(dates)
        )
    )
    management = np.where(
        np.isfinite(management_series), management_series, 0.0
    )
    max_application = max(
        1e-6, float(zone_config["irrigation"]["max_application_mm"])
    )
    irrigation_normalised = np.clip(management / max_application, 0.0, 1.0)

    return {
        "zone_id": zone_config["zone_id"],
        "name": zone_config["name"],
        "crop_type": zone_config["crop_type"],
        "irrigation_regime": zone_config["irrigation_regime"],
        "matrix_columns": list(SENSOR_VARIABLES),
        "normalized_observation_matrix": [
            [_round(value) for value in row] for row in matrix
        ],
        "imputed_physical": {
            name: [_round(value) for value in imputed[name]]
            for name in SENSOR_VARIABLES
        },
        "irrigation_normalized": [
            _round(value) for value in irrigation_normalised
        ],
        "fill_sources": sources,
        "raw_valid_mask": {
            name: valid[name].astype(bool).tolist()
            for name in SENSOR_VARIABLES
        },
        "raw_missing_mask": {
            name: (~observed_mask[name]).astype(bool).tolist()
            for name in SENSOR_VARIABLES
        },
        "range_rejected_mask": {
            name: rejected[name].astype(bool).tolist()
            for name in SENSOR_VARIABLES
        },
        "effective_sample_counts": effective_counts,
        "effective_sample_count": int(valid["soil_moisture"].sum()),
        "complete_case_count": complete_case_count,
        "n_days": len(dates),
        "missing_counts": missing_counts,
        "out_of_range_counts": out_of_range_counts,
        "imputed_counts": imputed_counts,
        "missing_runs": raw_runs,
        "missing_runs_by_sensor": runs_by_sensor,
        "daily_missing_context": daily_missing_context,
        "physical_ranges": {
            name: [float(v) for v in ranges[name]] for name in SENSOR_VARIABLES
        },
        "normalization_ranges": {
            name: [float(v) for v in normalisation[name]]
            for name in SENSOR_VARIABLES
        },
        "fallbacks": fallbacks,
        "config_confidence_floor": float(config.get("confidence_floor", 0.58)),
    }


def preprocess_dataset(dataset: dict[str, Any]) -> dict[str, Any]:
    config = dataset["config"]
    zone_payloads = {
        zone["zone_id"]: zone for zone in dataset["zones"]
    }
    zones: list[dict[str, Any]] = []
    for zone_config in config["zones"]:
        zones.append(
            preprocess_zone(
                zone_payloads[zone_config["zone_id"]],
                zone_config,
                dataset["dates"],
                config,
            )
        )
    return {
        "schema_version": "1.0",
        "config_fingerprint": dataset["config_fingerprint"],
        "dates": dataset["dates"],
        "matrix_columns": list(SENSOR_VARIABLES),
        "zones": zones,
    }
