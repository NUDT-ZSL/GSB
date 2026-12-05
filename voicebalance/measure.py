"""Per-bar windowed energy, loudness, and masking measurement."""

from __future__ import annotations

import math
from typing import Any

import numpy as np

from .config import Config
from .score import Score


EPS = 1e-30


def _window(length: int) -> np.ndarray:
    if length >= 3:
        return np.hanning(length)
    return np.ones(length, dtype=np.float64)


def power_to_db(power: float) -> float:
    return 10.0 * math.log10(max(float(power), EPS))


def rms_to_db(rms: float) -> float:
    return 20.0 * math.log10(max(float(rms), EPS))


def window_power(samples: np.ndarray, window_length: int, hop_length: int) -> dict[str, Any]:
    """Integrate windowed energy over a slice.

    Each frame estimates local mean-square power as
    ``sum(w^2 x^2) / sum(w^2)``.  The bar power is the mean of those frame
    estimates, which is unbiased for a stationary sinusoidal or noise voice.
    Overlapping frames are averaged rather than added, so hop size changes
    resolution but not the absolute power calibration.
    """

    values = np.asarray(samples, dtype=np.float64)
    n = int(values.shape[0])
    if n <= 0:
        return {
            "frame_count": 0,
            "power": 0.0,
            "rms": 0.0,
            "loudness_db": power_to_db(0.0),
            "peak": 0.0,
            "peak_dbfs": rms_to_db(0.0),
            "dynamic_range_db": 0.0,
            "frame_powers": [],
            "frame_levels_db": [],
        }

    frame_powers: list[float] = []
    frame_levels: list[float] = []
    starts = list(range(0, n, max(1, int(hop_length))))
    if not starts:
        starts = [0]
    for start in starts:
        length = min(int(window_length), n - start)
        if length <= 0:
            continue
        chunk = values[start : start + length]
        window = _window(length)
        denominator = float(np.sum(window * window))
        if denominator <= 0.0:
            continue
        local_power = float(np.sum(window * window * chunk * chunk) / denominator)
        local_power = max(local_power, 0.0)
        frame_powers.append(local_power)
        frame_levels.append(power_to_db(local_power))

    if not frame_powers:
        frame_powers = [0.0]
        frame_levels = [power_to_db(0.0)]
    power = float(np.mean(np.asarray(frame_powers, dtype=np.float64)))
    level = power_to_db(power)
    peak = float(np.max(np.abs(values)))
    if len(frame_levels) >= 2 and peak > 0.0:
        dynamic_range = float(max(frame_levels) - min(frame_levels))
    else:
        dynamic_range = 0.0
    return {
        "frame_count": len(frame_levels),
        "power": power,
        "rms": math.sqrt(power),
        "loudness_db": level,
        "peak": peak,
        "peak_dbfs": rms_to_db(peak),
        "dynamic_range_db": dynamic_range,
        "frame_powers": frame_powers,
        "frame_levels_db": frame_levels,
    }


def measure_bar(
    config: Config,
    samples: np.ndarray,
    bar_start: int,
    bar_end: int,
    *,
    include_frames: bool = False,
) -> dict[str, Any]:
    result = window_power(
        samples[bar_start:bar_end],
        config.measurement.window_length,
        config.measurement.hop_length,
    )
    length = bar_end - bar_start
    row = {
        "frame_count": result["frame_count"],
        "power": result["power"],
        "energy": result["power"] * length,
        "rms": result["rms"],
        "loudness_db": result["loudness_db"],
        "peak": result["peak"],
        "peak_dbfs": result["peak_dbfs"],
        "dynamic_range_db": result["dynamic_range_db"],
        "length_samples": length,
    }
    if include_frames:
        row["frame_powers"] = result["frame_powers"]
        row["frame_levels_db"] = result["frame_levels_db"]
    return row


def measure_all(
    config: Config,
    stems_float: dict[int, np.ndarray],
    truth_rows: list[dict[str, Any]] | None = None,
    *,
    include_frames: bool = False,
) -> tuple[list[dict[str, Any]], dict[tuple[int, int], dict[str, Any]]]:
    """Measure every voice/bar cell and compare with embedded true power."""

    truth_map: dict[tuple[int, int], dict[str, Any]] = {}
    if truth_rows:
        for row in truth_rows:
            truth_map[(int(row["voice_id"]), int(row["bar_index"]))] = row

    rows: list[dict[str, Any]] = []
    for bar in sorted(config.bars, key=lambda item: item.index):
        for voice_id in sorted(config.voice_ids):
            measured = measure_bar(
                config,
                stems_float[voice_id],
                bar.start_sample,
                bar.end_sample,
                include_frames=include_frames,
            )
            truth = truth_map.get((voice_id, bar.index))
            row = {
                "bar_index": bar.index,
                "voice_id": voice_id,
                "role": "melody" if voice_id == bar.melody_voice else "inner",
                "start_sample": bar.start_sample,
                "end_sample": bar.end_sample,
                **measured,
            }
            if truth is not None:
                true_power = float(truth["true_power"])
                row["true_power"] = true_power
                row["power_error_db"] = power_to_db(row["power"]) - power_to_db(
                    true_power
                )
                row["true_loudness_db"] = float(truth["true_loudness_db"])
                row["loudness_error_db"] = (
                    row["loudness_db"] - float(truth["true_loudness_db"])
                )
            rows.append(row)

    measurement_map = {
        (int(row["voice_id"]), int(row["bar_index"])): row for row in rows
    }
    return rows, measurement_map


def masking_analysis(
    config: Config,
    measurements: list[dict[str, Any]],
    measurement_map: dict[tuple[int, int], dict[str, Any]],
    score: Score,
) -> dict[str, Any]:
    """Compute masking relative to the melody voice and weak-segment coverage."""

    masking_rows: list[dict[str, Any]] = []
    for bar in sorted(config.bars, key=lambda item: item.index):
        melody_row = measurement_map[(bar.melody_voice, bar.index)]
        melody_loudness = float(melody_row["loudness_db"])
        for voice_id in sorted(config.voice_ids):
            row = measurement_map[(voice_id, bar.index)]
            is_melody = voice_id == bar.melody_voice
            masking_db = 0.0 if is_melody else melody_loudness - float(
                row["loudness_db"]
            )
            weak_events = [
                event
                for event in score.weak_events
                if event.voice_id == voice_id and event.bar_index == bar.index
            ]
            entry = {
                "bar_index": bar.index,
                "voice_id": voice_id,
                "role": "melody" if is_melody else "inner",
                "is_melody_reference": is_melody,
                "reference_voice_id": bar.melody_voice,
                "reference_loudness_db": melody_loudness,
                "voice_loudness_db": float(row["loudness_db"]),
                "masking_db": masking_db,
                "masked": bool((not is_melody) and masking_db > 0.0),
                "weak_overlap": bool(weak_events),
                "weak_ids": [event.id for event in weak_events],
                "weak_attenuation_db": (
                    sum(event.attenuation_db for event in weak_events)
                    if weak_events
                    else 0.0
                ),
                "expected_weak_visibility": bool(weak_events),
                "measured_weak_visibility": bool(weak_events and masking_db > 0.0),
            }
            masking_rows.append(entry)

    masking_map = {
        (int(row["voice_id"]), int(row["bar_index"])): row
        for row in masking_rows
    }
    coverage: list[dict[str, Any]] = []
    for event in score.weak_events:
        entry = masking_map.get((event.voice_id, event.bar_index))
        found = entry is not None
        coverage.append(
            {
                "weak_id": event.id,
                "voice_id": event.voice_id,
                "bar_index": event.bar_index,
                "start_sample": event.start_sample,
                "end_sample": event.end_sample,
                "attenuation_db": event.attenuation_db,
                "present_in_masking_manifest": found,
                "present_in_non_melody_entries": bool(
                    found and not entry["is_melody_reference"]
                ),
                "masking_db": None if entry is None else entry["masking_db"],
                "measured_loudness_db": (
                    None if entry is None else entry["voice_loudness_db"]
                ),
                "reference_loudness_db": (
                    None if entry is None else entry["reference_loudness_db"]
                ),
                "visible_after_measurement": bool(
                    found and entry["masking_db"] > 0.0
                ),
            }
        )

    summary = {
        "bars": len(config.bars),
        "voices": len(config.voices),
        "manifest_entries": len(masking_rows),
        "non_melody_entries": sum(
            1 for row in masking_rows if not row["is_melody_reference"]
        ),
        "weak_segments_total": len(score.weak_events),
        "weak_segments_covered": sum(
            1 for item in coverage if item["present_in_masking_manifest"]
        ),
        "weak_segments_visible": sum(
            1 for item in coverage if item["visible_after_measurement"]
        ),
        "all_weak_segments_covered": all(
            item["present_in_masking_manifest"] for item in coverage
        )
        if coverage
        else True,
        "all_weak_segments_visible": all(
            item["visible_after_measurement"] for item in coverage
        )
        if coverage
        else True,
    }
    return {
        "masking": masking_rows,
        "coverage": coverage,
        "summary": summary,
    }
