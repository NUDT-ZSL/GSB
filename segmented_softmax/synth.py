"""Deterministic deep-sea observation-station feature synthesizer."""

from __future__ import annotations

from typing import Any, Mapping

import numpy as np


def _channel_names(columns: int) -> list[str]:
    acoustic_count = max(1, columns * 3 // 4)
    names = [f"acoustic_{index:02d}" for index in range(acoustic_count)]
    names.extend(
        f"pressure_{index:02d}" for index in range(columns - acoustic_count)
    )
    return names


def generate_sample(
    config: Mapping[str, Any],
) -> tuple[np.ndarray, dict[str, Any]]:
    """Generate the same feature matrix for the same seed and config."""

    shape = config["feature_shape"]
    rows = int(shape["rows"])
    columns = int(shape["columns"])
    sample_config = config["sample"]
    seed = int(config["random_seed"])
    rng = np.random.default_rng(seed)

    time = np.arange(rows, dtype=np.float64)[:, None]
    channel = np.arange(columns, dtype=np.float64)[None, :]
    acoustic_count = max(1, columns * 3 // 4)

    phases = rng.uniform(0.0, 2.0 * np.pi, size=(1, columns))
    frequencies = 0.22 + 0.09 * channel
    amplitudes = 0.72 + 0.38 * channel / max(columns, 1)
    acoustic = amplitudes * np.sin(time * frequencies + phases)

    pressure = np.zeros((rows, columns), dtype=np.float64)
    pressure_columns = np.arange(columns - acoustic_count, columns)
    pressure[:, pressure_columns] = (
        0.22
        * np.sin(
            time
            * (0.05 + 0.01 * channel[:, pressure_columns])
            + phases[:, pressure_columns]
        )
        + 0.12 * np.cos(time * 0.017)
    )

    steady = np.where(
        channel < acoustic_count,
        acoustic,
        pressure,
    )
    drift = (
        float(sample_config["station_drift_scale"])
        * time
        * (0.75 + 0.25 * np.sin(0.12 * channel))
    )
    channel_offsets = rng.normal(0.0, 0.28, size=(1, columns))
    noise = rng.normal(
        loc=0.0,
        scale=float(sample_config["noise_scale"]),
        size=(rows, columns),
    )
    matrix = steady + drift + channel_offsets + noise
    matrix = np.asarray(matrix, dtype=np.float32)

    injection_records: list[dict[str, Any]] = []
    for injection in sample_config["injections"]:
        row = int(injection["row"])
        kind = str(injection["kind"])
        if kind == "all_max_positive":
            value = float(injection["value"])
            matrix[row, :] = np.float32(value)
            injection_records.append(
                {
                    "kind": kind,
                    "row": row,
                    "value": value,
                    "affected_columns": list(range(columns)),
                }
            )
        elif kind == "all_min_negative":
            value = float(injection["value"])
            matrix[row, :] = np.float32(value)
            injection_records.append(
                {
                    "kind": kind,
                    "row": row,
                    "value": value,
                    "affected_columns": list(range(columns)),
                }
            )
        elif kind == "nan":
            positions = [int(position) for position in injection["positions"]]
            if "fill_value" in injection:
                fill = np.float32(float(injection["fill_value"]))
                matrix[row, :] = fill
            for column in positions:
                matrix[row, column] = np.float32(np.nan)
            injection_records.append(
                {
                    "kind": kind,
                    "row": row,
                    "affected_columns": positions,
                    "fill_value": (
                        float(injection["fill_value"])
                        if "fill_value" in injection
                        else None
                    ),
                }
            )
        else:  # pragma: no cover - guarded by config validation
            raise ValueError(f"unsupported injection kind: {kind}")

    nonfinite = [
        {
            "row": int(row),
            "column": int(column),
            "source_value": "NaN" if np.isnan(matrix[row, column]) else (
                "+Infinity" if matrix[row, column] > 0 else "-Infinity"
            ),
        }
        for row, column in np.argwhere(~np.isfinite(matrix))
    ]
    metadata = {
        "generator": "deep_sea_multichannel_v1",
        "random_seed": seed,
        "shape": [rows, columns],
        "channel_names": _channel_names(columns),
        "injections": injection_records,
        "nonfinite_positions": nonfinite,
        "reproducible_with_same_seed_and_config": True,
    }
    return matrix, metadata
