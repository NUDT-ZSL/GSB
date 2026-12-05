from __future__ import annotations

from typing import Any

import numpy as np

from .config import PipelineConfig
from .sample import Sample


def _apply_correction(values: np.ndarray, gain: float, gamma: float) -> np.ndarray:
    normalized = np.clip(np.asarray(values, dtype=np.float64) / 255.0, 0.0, 1.0)
    corrected = gain * np.power(normalized, gamma) * 255.0
    return np.clip(corrected, 0.0, 255.0)


def _estimate_parameters(
    segment: np.ndarray,
    target_median: float,
    target_log_spread: float,
) -> tuple[float, float, float, float, float]:
    values = np.asarray(segment, dtype=np.float64).ravel()
    raw_median = float(np.median(values))
    q25, q75 = np.percentile(values, [25, 75])
    q25 = float(q25)
    q75 = float(q75)
    normalized_median = max(raw_median / 255.0, 1.0e-6)
    segment_log_spread = math_log_ratio(q25, q75)
    if segment_log_spread <= 1.0e-6:
        best_gamma = 1.0
    else:
        best_gamma = float(np.clip(target_log_spread / segment_log_spread, 0.55, 1.85))

    gain = target_median / (255.0 * np.power(normalized_median, best_gamma))
    corrected = _apply_correction(values, gain, best_gamma)
    corrected_median = float(np.median(corrected))
    corrected_q25, corrected_q75 = np.percentile(corrected, [25, 75])
    fit_error = abs(math_log_ratio(float(corrected_q25), float(corrected_q75)) - target_log_spread)
    return float(gain), float(best_gamma), raw_median, corrected_median, float(fit_error)


def math_log_ratio(low: float, high: float) -> float:
    return float(np.log(max(high, 1.0e-6) / max(low, 1.0e-6)))


def estimate_illumination(
    sample: Sample,
    config: PipelineConfig,
) -> tuple[list[np.ndarray], list[dict[str, Any]]]:
    overlap = sample.overlap
    valid_segments = [
        np.asarray(raw[:, overlap : overlap + int(block["width"])], dtype=np.float64)
        for raw, block in zip(sample.raw_blocks, sample.blocks)
    ]
    all_values = np.concatenate([segment.ravel() for segment in valid_segments])
    target_median = float(np.median(all_values))
    segment_spreads = []
    for segment in valid_segments:
        q25, q75 = np.percentile(segment, [25, 75])
        segment_spreads.append(math_log_ratio(float(q25), float(q75)))
    target_log_spread = float(np.median(segment_spreads))

    corrected_blocks: list[np.ndarray] = []
    rows: list[dict[str, Any]] = []
    previous: dict[str, Any] | None = None
    for block, raw, segment in zip(sample.blocks, sample.raw_blocks, valid_segments):
        gain, gamma, raw_median, corrected_median, fit_error = _estimate_parameters(
            segment,
            target_median,
            target_log_spread,
        )
        corrected_full = _apply_correction(raw, gain, gamma)
        corrected_blocks.append(corrected_full)

        row: dict[str, Any] = {
            "segment_id": block["segment_id"],
            "block_id": int(block["block_id"]),
            "x_start": int(block["x_start"]),
            "x_end": int(block["x_end"]),
            "width": int(block["width"]),
            "raw_median": raw_median,
            "target_median": target_median,
            "estimated_gain": gain,
            "estimated_gamma": gamma,
            "corrected_median": corrected_median,
            "median_error": abs(corrected_median - target_median),
            "fit_error": fit_error,
            "injected_gain_mean": float(block["injected_gain_mean"]),
            "injected_gamma_mean": float(block["injected_gamma_mean"]),
        }
        if previous is None:
            row.update(
                {
                    "adjacent_previous_segment": "",
                    "injected_gain_delta": 0.0,
                    "estimated_gain_delta": 0.0,
                    "gain_direction_match": True,
                    "injected_gamma_delta": 0.0,
                    "estimated_gamma_delta": 0.0,
                    "gamma_direction_match": True,
                    "direction_consistent": True,
                }
            )
        else:
            injected_gain_delta = float(row["injected_gain_mean"] - previous["injected_gain_mean"])
            estimated_gain_delta = float(gain - previous["estimated_gain"])
            injected_gamma_delta = float(
                row["injected_gamma_mean"] - previous["injected_gamma_mean"]
            )
            estimated_gamma_delta = float(gamma - previous["estimated_gamma"])
            gain_match = _opposite_direction(injected_gain_delta, estimated_gain_delta, 0.012)
            gamma_match = _opposite_direction(injected_gamma_delta, estimated_gamma_delta, 0.010)
            row.update(
                {
                    "adjacent_previous_segment": previous["segment_id"],
                    "injected_gain_delta": injected_gain_delta,
                    "estimated_gain_delta": estimated_gain_delta,
                    "gain_direction_match": gain_match,
                    "injected_gamma_delta": injected_gamma_delta,
                    "estimated_gamma_delta": estimated_gamma_delta,
                    "gamma_direction_match": gamma_match,
                    "direction_consistent": bool(gain_match and gamma_match),
                }
            )
        rows.append(row)
        previous = row
    return corrected_blocks, rows


def _opposite_direction(injected: float, estimated: float, tolerance: float) -> bool:
    if abs(injected) <= tolerance:
        return True
    if abs(estimated) <= tolerance:
        return False
    return injected * estimated < 0.0


def assemble_valid_mosaic(
    corrected_blocks: list[np.ndarray],
    sample: Sample,
    block_shifts: list[tuple[int, int]] | None = None,
) -> np.ndarray:
    height = sample.height
    mosaic = np.zeros((height, sample.width), dtype=np.float64)
    for index, (block, corrected) in enumerate(zip(sample.blocks, corrected_blocks)):
        x_start = int(block["x_start"])
        x_end = int(block["x_end"])
        shift_x, shift_y = block_shifts[index] if block_shifts else (0, 0)
        columns = sample.overlap + np.arange(0, x_end - x_start) + shift_x
        rows = np.arange(height) + shift_y
        columns = np.clip(columns, 0, corrected.shape[1] - 1)
        rows = np.clip(rows, 0, corrected.shape[0] - 1)
        mosaic[:, x_start:x_end] = corrected[np.ix_(rows, columns)]
    return mosaic
