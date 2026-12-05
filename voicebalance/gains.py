"""Target-loudness gain solving and peak-aware application."""

from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .config import Config
from .measure import power_to_db, rms_to_db
from .pcm import FULL_SCALE, int16_to_float
from .score import Score


EPS = 1e-30


def db_to_linear(db: float) -> float:
    return 10.0 ** (float(db) / 20.0)


def linear_to_db(value: float) -> float:
    return 20.0 * math.log10(max(float(value), EPS))


def solve_cell(
    config: Config,
    measurement: dict[str, Any],
    target_db: float,
    *,
    gain_delta_db: float = 0.0,
    dynamic_range_limit_db: float | None = None,
) -> dict[str, Any]:
    """Solve one voice/bar gain under target, ceiling, and gain-range limits.

    ``gain_delta_db`` is a researcher adjustment added on top of the normal
    target-derived gain.  The peak ceiling is re-applied after the adjustment,
    so a manual gain change can never push a sample above the configured
    ceiling.
    """

    limits = config.gain_limits
    ceiling = db_to_linear(limits.ceiling_dbfs)
    input_loudness = float(measurement["loudness_db"])
    input_power = float(measurement["power"])
    input_rms = float(measurement["rms"])
    input_peak = float(measurement["peak"])
    dr_limit = (
        float(dynamic_range_limit_db)
        if dynamic_range_limit_db is not None
        else float(measurement.get("dynamic_range_limit_db", 12.0))
    )
    required_gain = float(target_db) - input_loudness + float(gain_delta_db)
    if input_peak > 0.0:
        peak_limit_gain = linear_to_db(ceiling / input_peak)
    else:
        peak_limit_gain = float("inf")

    binding = min(required_gain, peak_limit_gain, limits.max_gain_db)
    min_gain_conflict = False
    if binding < limits.min_gain_db:
        if peak_limit_gain >= limits.min_gain_db:
            binding = limits.min_gain_db
        else:
            # The ceiling is stricter than the configured gain floor; the
            # physical peak constraint wins and the conflict is reported.
            binding = peak_limit_gain
            min_gain_conflict = True

    tol = limits.target_tolerance_db
    peak_limited = (
        peak_limit_gain < required_gain - tol
        and peak_limit_gain < limits.max_gain_db - tol
    )
    max_gain_limited = (
        limits.max_gain_db < required_gain - tol
        and limits.max_gain_db <= peak_limit_gain + tol
    )
    min_gain_limited = (
        required_gain < limits.min_gain_db - tol
        and limits.min_gain_db <= peak_limit_gain + tol
    )
    target_reached = abs(binding - required_gain) <= tol

    applied_linear = db_to_linear(binding)
    output_power = input_power * applied_linear * applied_linear
    output_rms = math.sqrt(max(output_power, 0.0))
    output_peak = min(input_peak * applied_linear, ceiling)
    output_loudness = power_to_db(output_power)
    output_peak_db = rms_to_db(output_peak)
    dynamic_range = float(measurement.get("dynamic_range_db", 0.0))
    dynamic_range_exceeded = dynamic_range > dr_limit + tol

    if peak_limited:
        limited_by = "peak"
    elif max_gain_limited:
        limited_by = "max_gain"
    elif min_gain_limited:
        limited_by = "min_gain"
    else:
        limited_by = "none"

    limited = bool(
        peak_limited
        or max_gain_limited
        or min_gain_limited
        or dynamic_range_exceeded
        or min_gain_conflict
    )
    recommendation_codes: list[str] = []
    if peak_limited:
        recommendation_codes.append("peak_ceiling")
    if dynamic_range_exceeded:
        recommendation_codes.append("dynamic_range")
    if max_gain_limited:
        recommendation_codes.append("max_gain")
    if min_gain_limited:
        recommendation_codes.append("min_gain")
    if min_gain_conflict:
        recommendation_codes.append("ceiling_vs_gain_floor")

    recommended_gain_low = limits.min_gain_db
    recommended_gain_high = binding
    if not peak_limited and not max_gain_limited:
        recommended_gain_low = binding
        recommended_gain_high = binding
    recommended_target_low = input_loudness + recommended_gain_low
    recommended_target_high = min(
        input_loudness + recommended_gain_high,
        input_loudness + peak_limit_gain,
        input_loudness + limits.max_gain_db,
    )
    if recommended_target_high < recommended_target_low:
        recommended_target_high = recommended_target_low

    if dynamic_range_exceeded:
        message = (
            "该声部小节的小节内短时动态范围超过上限；标量增益会同时抬升"
            "峰值与均方根，无法单独修复动态范围，建议压缩或重录。"
        )
    elif peak_limited:
        message = (
            "增益因满幅峰值上限回退；建议降低目标响度或使用压缩/限幅。"
        )
    elif max_gain_limited:
        message = "所需增益超过最大允许增益，建议提高录音电平或放宽增益上限。"
    elif min_gain_limited:
        message = "所需衰减超过最小允许增益，建议提高目标响度。"
    elif min_gain_conflict:
        message = "峰值上限低于允许的最小增益，需先降低素材峰值。"
    else:
        message = "目标响度可达且峰值未超限。"

    ratio = db_to_linear(binding)
    return {
        "input_loudness_db": input_loudness,
        "input_power": input_power,
        "input_rms": input_rms,
        "input_peak": input_peak,
        "input_peak_dbfs": rms_to_db(input_peak),
        "target_db": float(target_db),
        "gain_delta_db": float(gain_delta_db),
        "required_gain_db": required_gain,
        "peak_limit_gain_db": (
            None if math.isinf(peak_limit_gain) else peak_limit_gain
        ),
        "max_gain_db": limits.max_gain_db,
        "min_gain_db": limits.min_gain_db,
        "applied_gain_db": binding,
        "applied_gain_linear": ratio,
        "gain_limited_by": limited_by,
        "peak_limited": peak_limited,
        "max_gain_limited": max_gain_limited,
        "min_gain_limited": min_gain_limited,
        "min_gain_conflict": min_gain_conflict,
        "target_reached": target_reached,
        "target_error_db": output_loudness - float(target_db),
        "output_loudness_db": output_loudness,
        "output_power": output_power,
        "output_rms": output_rms,
        "output_peak": output_peak,
        "output_peak_dbfs": output_peak_db,
        "peak_margin_db": limits.ceiling_dbfs - output_peak_db,
        "ceiling_dbfs": limits.ceiling_dbfs,
        "dynamic_range_db": dynamic_range,
        "dynamic_range_limit_db": dr_limit,
        "dynamic_range_exceeded": dynamic_range_exceeded,
        "limited": limited,
        "recommendation_codes": recommendation_codes,
        "recommended_gain_db_range": [
            recommended_gain_low,
            recommended_gain_high,
        ],
        "recommended_target_db_range": [
            recommended_target_low,
            recommended_target_high,
        ],
        "recommendation": message,
    }


def solve_all(
    config: Config,
    measurement_map: dict[tuple[int, int], dict[str, Any]],
    score: Score,
    *,
    target_override: dict[tuple[int, int], float] | None = None,
    gain_delta_map: dict[tuple[int, int], float] | None = None,
    cells: Iterable[tuple[int, int]] | None = None,
) -> list[dict[str, Any]]:
    """Solve all requested cells; returns rows sorted by bar and voice."""

    target_override = target_override or {}
    gain_delta_map = gain_delta_map or {}
    requested = set(cells) if cells is not None else None
    rows: list[dict[str, Any]] = []
    for bar in sorted(config.bars, key=lambda item: item.index):
        for voice_id in sorted(config.voice_ids):
            key = (voice_id, bar.index)
            if requested is not None and key not in requested:
                continue
            measurement = measurement_map[key]
            target = target_override.get(
                key, config.target_for(bar.index, voice_id)
            )
            delta = float(gain_delta_map.get(key, 0.0))
            solved = solve_cell(
                config,
                measurement,
                target,
                gain_delta_db=delta,
                dynamic_range_limit_db=bar.dynamic_range_limit_db,
            )
            weak_events = score.weak_for(voice_id, bar.index)
            row = {
                "bar_index": bar.index,
                "voice_id": voice_id,
                "role": "melody" if voice_id == bar.melody_voice else "inner",
                "start_sample": bar.start_sample,
                "end_sample": bar.end_sample,
                "weak_overlap": bool(weak_events),
                "weak_ids": [event.id for event in weak_events],
                "dynamic_range_limit_db": bar.dynamic_range_limit_db,
                **solved,
            }
            rows.append(row)
    return rows


def gain_map_from_rows(rows: Iterable[dict[str, Any]]) -> dict[tuple[int, int], dict[str, Any]]:
    return {(int(row["voice_id"]), int(row["bar_index"])): row for row in rows}


def limits_from_rows(rows: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    return [dict(row) for row in rows if bool(row.get("limited", False))]


def _ceil_limit(config: Config) -> float:
    return db_to_linear(config.gain_limits.ceiling_dbfs)


def _apply_slice(
    samples: np.ndarray,
    gain_db: float,
    ceiling: float,
) -> np.ndarray:
    ratio = db_to_linear(gain_db)
    adjusted = np.asarray(samples, dtype=np.float64) * ratio
    adjusted = np.clip(adjusted, -ceiling, ceiling)
    return adjusted


def _quantize_with_ceiling(
    samples_float: np.ndarray,
    ceiling: float,
) -> np.ndarray:
    rounded = np.rint(np.asarray(samples_float, dtype=np.float64) * FULL_SCALE)
    limit = int(np.floor(ceiling * FULL_SCALE + 1e-9))
    rounded = np.clip(rounded, -limit, limit)
    return rounded.astype(np.int16)


def apply_gains(
    config: Config,
    stems_float: dict[int, np.ndarray],
    gain_rows: Iterable[dict[str, Any]],
    *,
    previous_gained_int16: dict[int, np.ndarray] | None = None,
    changed_cells: Iterable[tuple[int, int]] | None = None,
) -> dict[str, Any]:
    """Apply per-bar gains and return quantized/float stems and a mix.

    When ``previous_gained_int16`` and ``changed_cells`` are supplied, only
    affected voice/bar slices are recomputed; all other PCM is copied from the
    previous round.  This mirrors the incremental analysis contract.
    """

    gain_map = gain_map_from_rows(gain_rows)
    ceiling = _ceil_limit(config)
    changed = set(changed_cells) if changed_cells is not None else None
    gained_int16: dict[int, np.ndarray] = {}
    gained_float: dict[int, np.ndarray] = {}

    for voice_id in sorted(config.voice_ids):
        source = np.asarray(stems_float[voice_id], dtype=np.float64)
        if previous_gained_int16 is not None and voice_id in previous_gained_int16:
            output = previous_gained_int16[voice_id].copy()
            for bar in sorted(config.bars, key=lambda item: item.index):
                key = (voice_id, bar.index)
                if changed is not None and key not in changed:
                    continue
                gain_db = float(gain_map[key]["applied_gain_db"])
                output[bar.start_sample : bar.end_sample] = _quantize_with_ceiling(
                    _apply_slice(source[bar.start_sample : bar.end_sample], gain_db, ceiling),
                    ceiling,
                )
        else:
            output = np.zeros_like(source, dtype=np.int16)
            for bar in sorted(config.bars, key=lambda item: item.index):
                key = (voice_id, bar.index)
                gain_db = float(gain_map[key]["applied_gain_db"])
                output[bar.start_sample : bar.end_sample] = _quantize_with_ceiling(
                    _apply_slice(source[bar.start_sample : bar.end_sample], gain_db, ceiling),
                    ceiling,
                )
        gained_int16[voice_id] = output
        gained_float[voice_id] = int16_to_float(output)

    total = config.total_samples
    mix = np.zeros(total, dtype=np.float64)
    for voice_id in sorted(gained_int16):
        mix += int16_to_float(gained_int16[voice_id])
    raw_peak = float(np.max(np.abs(mix))) if mix.size else 0.0
    max_peak = 0.999
    mix_scale = 1.0 if raw_peak <= max_peak else max_peak / raw_peak
    mix_int16 = _quantize_with_ceiling(mix * mix_scale, 1.0)
    mix_float = int16_to_float(mix_int16)

    actual_peaks = {
        voice_id: float(np.max(np.abs(gained_float[voice_id])))
        for voice_id in gained_float
    }
    return {
        "gained_int16": gained_int16,
        "gained_float": gained_float,
        "mix_int16": mix_int16,
        "mix_float": mix_float,
        "mix_scale": mix_scale,
        "actual_peak_linear": actual_peaks,
        "actual_peak_dbfs": {
            voice_id: rms_to_db(peak) for voice_id, peak in actual_peaks.items()
        },
        "ceiling_linear": ceiling,
        "ceiling_dbfs": config.gain_limits.ceiling_dbfs,
    }
