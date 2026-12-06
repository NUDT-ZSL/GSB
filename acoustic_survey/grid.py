from __future__ import annotations

from typing import Any

import numpy as np

from .rhythm import StationRhythm
from .utils import wrap_phase


def fit_station_grid(
    times: np.ndarray,
    beat_period_s: float,
    duration_s: float,
    config: dict[str, Any],
) -> dict[str, Any]:
    grid_cfg = config.get("grid", {})
    phase_points = int(grid_cfg.get("robust_phase_grid_points", 241))
    times = np.asarray(times, dtype=float)
    times = times[np.isfinite(times)]

    if len(times) < 3:
        return {
            "shift_s": None,
            "phase_s": None,
            "rms_residual_s": None,
            "median_abs_residual_s": None,
            "max_abs_residual_s": None,
            "n_markers": int(len(times)),
            "residuals_s": [],
            "anchor_times_s": [],
            "beat_indices": [],
        }

    phases = times % beat_period_s
    phase_grid = np.linspace(0.0, beat_period_s, phase_points, endpoint=False)
    candidate_phases = np.unique(np.concatenate([phases, phase_grid]))
    best_phase = float(candidate_phases[0])
    best_score = float("inf")
    for phase in candidate_phases:
        residuals = wrap_phase(times - phase, beat_period_s)
        score = float(np.median(np.abs(residuals)))
        if score < best_score:
            best_score = score
            best_phase = float(phase)

    beat_indices = np.rint((times - best_phase) / beat_period_s).astype(int)
    residuals = times - (best_phase + beat_indices * beat_period_s)
    robust_update = float(np.median(residuals))
    best_phase = float((best_phase + robust_update) % beat_period_s)
    beat_indices = np.rint((times - best_phase) / beat_period_s).astype(int)
    residuals = times - (best_phase + beat_indices * beat_period_s)

    rms = float(np.sqrt(np.mean(residuals**2)))
    median_abs = float(np.median(np.abs(residuals)))
    max_abs = float(np.max(np.abs(residuals)))
    inlier_threshold = max(0.09, 0.18 * beat_period_s)
    inlier_mask = np.abs(residuals) <= inlier_threshold
    inlier_residuals = residuals[inlier_mask]
    if len(inlier_residuals) >= 3:
        robust_rms = float(np.sqrt(np.mean(inlier_residuals**2)))
        robust_median_abs = float(np.median(np.abs(inlier_residuals)))
        robust_max_abs = float(np.max(np.abs(inlier_residuals)))
    else:
        robust_rms, robust_median_abs, robust_max_abs = rms, median_abs, max_abs

    max_index = int(np.floor((duration_s - best_phase) / beat_period_s + 1e-9))
    anchor_indices = np.arange(0, max_index + 1, dtype=int)
    anchor_times = best_phase + anchor_indices * beat_period_s
    anchor_mask = (anchor_times >= -1e-9) & (anchor_times <= duration_s + 1e-6)
    anchor_indices = anchor_indices[anchor_mask]
    anchor_times = anchor_times[anchor_mask]

    warn = float(grid_cfg.get("residual_warn_s", 0.08))
    fail = float(grid_cfg.get("residual_fail_s", 0.16))
    quality = (
        "good"
        if robust_rms <= warn and robust_max_abs <= fail
        else ("warn" if robust_rms <= fail else "poor")
    )

    return {
        "shift_s": round(best_phase, 6),
        "phase_s": round(best_phase, 6),
        "rms_residual_s": round(robust_rms, 6),
        "median_abs_residual_s": round(robust_median_abs, 6),
        "max_abs_residual_s": round(robust_max_abs, 6),
        "raw_rms_residual_s": round(rms, 6),
        "inlier_residual_s": round(inlier_threshold, 6),
        "inlier_count": int(len(inlier_residuals)),
        "n_markers": int(len(times)),
        "quality": quality,
        "residuals_s": [round(float(value), 6) for value in residuals],
        "inlier_residuals_s": [round(float(value), 6) for value in inlier_residuals],
        "marker_times_s": [round(float(value), 6) for value in times],
        "marker_beat_indices": [int(value) for value in beat_indices],
        "anchor_beat_indices": [int(value) for value in anchor_indices],
        "anchor_times_s": [round(float(value), 6) for value in anchor_times],
    }


def build_beat_grid(
    rhythm_result: dict[str, Any],
    station_rhythms: list[StationRhythm],
    durations: dict[str, float],
    config: dict[str, Any],
) -> dict[str, Any]:
    beat_period = rhythm_result.get("selected_beat_period_s")
    if beat_period is None:
        raise ValueError("rhythm diagnosis did not select a beat period")
    beat_period = float(beat_period)
    beats_per_bar = int(config.get("grid", {}).get("beats_per_bar", config.get("rhythm", {}).get("beats_per_bar", 4)))
    bar_period = beat_period * beats_per_bar
    duration_max = float(max(durations.values())) if durations else float(config.get("duration_s", 96.0))
    canonical_beat_indices = np.arange(0, int(np.floor(duration_max / beat_period + 1e-9)) + 1)
    canonical_anchors = canonical_beat_indices * beat_period
    canonical_bar_indices = np.arange(0, int(np.floor(duration_max / bar_period + 1e-9)) + 1)
    canonical_bar_boundaries = canonical_bar_indices * bar_period

    station_grids: dict[str, dict[str, Any]] = {}
    residual_values: list[float] = []
    for station in station_rhythms:
        duration = float(durations.get(station.station_id, duration_max))
        grid_times = curated_grid_times(station)
        grid = fit_station_grid(grid_times, beat_period, duration, config)
        station_grids[station.station_id] = grid
        residual_values.extend(grid.get("inlier_residuals_s", grid["residuals_s"]))

    residual_array = np.asarray(residual_values, dtype=float)
    aggregate_rms = float(np.sqrt(np.mean(residual_array**2))) if len(residual_array) else None
    aggregate_median = float(np.median(np.abs(residual_array))) if len(residual_array) else None

    shifts = np.asarray([grid["shift_s"] for grid in station_grids.values() if grid["shift_s"] is not None], dtype=float)
    reference_shift = float(np.median(shifts)) if len(shifts) else 0.0
    for station_id, grid in station_grids.items():
        if grid["shift_s"] is not None:
            grid["relative_shift_s"] = round(float(grid["shift_s"] - reference_shift), 6)
        else:
            grid["relative_shift_s"] = None

    return {
        "shared_beat_period_s": round(beat_period, 6),
        "beats_per_bar": beats_per_bar,
        "bar_period_s": round(bar_period, 6),
        "global_origin_s": 0.0,
        "reference_shift_s": round(reference_shift, 6),
        "canonical_beat_anchors_s": [round(float(value), 6) for value in canonical_anchors],
        "canonical_beat_indices": [int(value) for value in canonical_beat_indices],
        "canonical_bar_boundaries_s": [round(float(value), 6) for value in canonical_bar_boundaries],
        "station_grids": station_grids,
        "grid_residual_rms_s": round(aggregate_rms, 6) if aggregate_rms is not None else None,
        "grid_residual_median_abs_s": round(aggregate_median, 6) if aggregate_median is not None else None,
        "grid_residual_max_abs_s": round(float(np.max(np.abs(residual_array))), 6) if len(residual_array) else None,
        "n_residuals": int(len(residual_array)),
    }


def assign_bar_interval(
    start_s: float,
    end_s: float,
    bar_period_s: float,
    shift_s: float = 0.0,
    beats_per_bar: int = 4,
) -> dict[str, Any]:
    """Assign an interval to bars using maximum temporal overlap.

    The shifted bar lattice is ``bar_index * bar_period + shift_s``.  Ties are
    resolved in favour of the bar containing the interval start.
    """
    if end_s < start_s:
        raise ValueError("event end precedes start")
    first_bar = int(np.floor((start_s - shift_s) / bar_period_s - 1e-9)) - 1
    last_bar = int(np.floor((end_s - shift_s) / bar_period_s + 1e-9)) + 1
    overlaps: list[dict[str, Any]] = []
    for bar_index in range(max(0, first_bar), max(0, last_bar) + 1):
        bar_start = bar_index * bar_period_s + shift_s
        bar_end = (bar_index + 1) * bar_period_s + shift_s
        overlap_start = max(start_s, bar_start)
        overlap_end = min(end_s, bar_end)
        overlap = max(0.0, overlap_end - overlap_start)
        if overlap > 1e-9:
            overlaps.append(
                {
                    "bar_number": bar_index,
                    "bar_start_s": round(bar_start, 6),
                    "bar_end_s": round(bar_end, 6),
                    "overlap_s": round(overlap, 6),
                    "overlap_fraction_of_event": round(overlap / max(end_s - start_s, 1e-9), 6),
                }
            )
    if not overlaps:
        bar_number = max(0, int(np.floor((start_s - shift_s) / bar_period_s + 1e-9)))
        overlaps.append(
            {
                "bar_number": bar_number,
                "bar_start_s": round(bar_number * bar_period_s + shift_s, 6),
                "bar_end_s": round((bar_number + 1) * bar_period_s + shift_s, 6),
                "overlap_s": 0.0,
                "overlap_fraction_of_event": 0.0,
            }
        )
    max_overlap = max(item["overlap_s"] for item in overlaps)
    winners = [item for item in overlaps if abs(item["overlap_s"] - max_overlap) <= 1e-6]
    start_bar = int(np.floor((start_s - shift_s) / bar_period_s + 1e-9))
    primary = next((item for item in winners if item["bar_number"] == start_bar), winners[0])
    return {
        "primary_bar": int(primary["bar_number"]),
        "bar_overlaps": overlaps,
        "crossed_bar_count": len(overlaps),
        "crossed_bar_numbers": [item["bar_number"] for item in overlaps],
        "beats_per_bar": int(beats_per_bar),
    }


def curated_grid_times(station: StationRhythm) -> np.ndarray:
    """Combine event onsets with ladder switches close to those onsets.

    Raw rhythm peak markers can contain ambient fluctuations.  The grid phase
    fit is therefore anchored by detected event starts and only retains switch
    candidates that are temporally consistent with an event onset.
    """
    onset_times = np.asarray(station.event_onset_times, dtype=float)
    switch_times = np.asarray([switch.time_s for switch in station.switches], dtype=float)
    aligned_switches: list[float] = []
    if len(onset_times) and len(switch_times):
        for switch_time in switch_times:
            if float(np.min(np.abs(onset_times - switch_time))) <= 0.12:
                aligned_switches.append(float(switch_time))
    parts = [array for array in (onset_times, np.asarray(aligned_switches, dtype=float)) if len(array)]
    if not parts:
        return np.asarray(station.marker_times, dtype=float)
    times = np.sort(np.concatenate(parts))
    deduped: list[float] = []
    for value in times:
        if not deduped or abs(float(value) - deduped[-1]) > 0.045:
            deduped.append(float(value))
    return np.asarray(deduped, dtype=float)
