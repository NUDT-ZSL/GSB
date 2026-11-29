from __future__ import annotations

import math
from typing import Any

import numpy as np

from .audio import rms


def psola_time_stretch(
    signal: np.ndarray,
    sample_rate: int,
    f0_hz: float | np.ndarray,
    ratio: float,
) -> np.ndarray:
    """Pitch-synchronous overlap-add time scaling with unchanged pitch."""
    source = np.asarray(signal, dtype=np.float64)
    if source.size == 0:
        return source.copy()
    ratio = float(max(0.25, min(4.0, ratio)))
    output_length = max(1, int(math.floor(source.size * ratio + 1e-9)))
    if abs(output_length / source.size - 1.0) < 1e-9:
        return source.copy()
    if np.isscalar(f0_hz):
        f0_curve = np.full(source.size, float(f0_hz), dtype=np.float64)
    else:
        provided = np.asarray(f0_hz, dtype=np.float64).reshape(-1)
        if provided.size == source.size:
            f0_curve = provided.copy()
        elif provided.size == 0:
            f0_curve = np.full(source.size, 220.0, dtype=np.float64)
        else:
            f0_curve = np.interp(
                np.linspace(0.0, 1.0, source.size),
                np.linspace(0.0, 1.0, provided.size),
                provided,
            )
    f0_curve = np.where(
        np.isfinite(f0_curve) & (f0_curve > 0.0),
        f0_curve,
        220.0,
    )
    period_curve = np.clip(sample_rate / f0_curve, 12.0, 400.0)
    max_period = int(math.ceil(float(np.max(period_curve))))
    marks: list[float] = []
    expected_mark = 0.0
    while expected_mark < source.size + max_period:
        index = min(
            max(int(round(expected_mark)), 0),
            period_curve.size - 1,
        )
        local_period = float(period_curve[index])
        radius = max(1, int(round(0.28 * local_period)))
        search_lo = max(0, int(round(expected_mark)) - radius)
        search_hi = min(
            source.size, int(round(expected_mark)) + radius + 1
        )
        if search_hi > search_lo:
            local = np.abs(source[search_lo:search_hi])
            snapped = search_lo + int(np.argmax(local))
        else:
            snapped = int(round(expected_mark))
        if marks and snapped <= marks[-1] + 0.5 * local_period:
            snapped = int(round(marks[-1] + local_period))
        marks.append(float(snapped))
        expected_mark = marks[-1] + local_period
    output = np.zeros(
        output_length + max_period * 2 + 4, dtype=np.float64
    )
    weight = np.zeros_like(output)
    output_center = 0.0
    analysis_cursor = 0.0
    while output_center < output_length + max_period:
        source_period_index = min(
            max(int(math.floor(analysis_cursor + 1e-9)), 0),
            len(marks) - 1,
        )
        source_center = marks[source_period_index]
        source_index = int(round(source_center))
        if source_period_index + 1 < len(marks):
            local_period = max(
                6.0, marks[source_period_index + 1] - source_center
            )
        else:
            local_period = float(
                period_curve[
                    min(max(source_index, 0), period_curve.size - 1)
                ]
            )
        half = max(2, int(round(local_period)))
        grain_size = 2 * half + 1
        window = np.hanning(grain_size)
        source_start = source_index - half
        source_end = source_index + half + 1
        source_lo = max(0, source_start)
        source_hi = min(source.size, source_end)
        output_index = int(round(output_center))
        output_start = output_index - half
        output_end = output_index + half + 1
        output_lo = max(0, output_start)
        output_hi = min(output.size, output_end)
        if source_hi > source_lo and output_hi > output_lo:
            src_lo = source_lo - source_start
            src_hi = src_lo + (source_hi - source_lo)
            out_lo = output_lo - output_start
            out_hi = out_lo + (output_hi - output_lo)
            grain = np.zeros(grain_size, dtype=np.float64)
            grain[src_lo:src_hi] = source[source_lo:source_hi]
            grain *= window
            output[output_lo:output_hi] += grain[out_lo:out_hi]
            weight[output_lo:output_hi] += window[out_lo:out_hi]
        analysis_cursor += 1.0 / ratio
        output_center += local_period
    valid = weight > 1e-10
    output[valid] /= weight[valid]
    output = output[:output_length]
    source_rms = rms(source)
    output_rms = rms(output)
    if source_rms > 1e-12 and output_rms > 1e-12:
        output *= source_rms / output_rms
    return output


def build_ratio_curve(
    notes: list[dict[str, Any]],
    sample_rate: int,
    total_samples: int,
    upper_bound: float,
    lower_bound: float = 0.5,
) -> list[dict[str, Any]]:
    curve: list[dict[str, Any]] = []
    cursor = 0
    for note in notes:
        start = int(note["start_sample"])
        end = int(note["end_sample"])
        if start > cursor:
            curve.append(
                {
                    "start_sample": cursor,
                    "end_sample": start,
                    "kind": "consonant_or_silence",
                    "note_id": None,
                    "ratio_start": 1.0,
                    "ratio_end": 1.0,
                    "interpolation": "piecewise_linear",
                }
            )
        requested = float(note.get("requested_stretch_ratio", 1.0))
        effective = float(min(max(requested, lower_bound), upper_bound))
        curve.append(
            {
                "start_sample": start,
                "end_sample": end,
                "kind": "vowel",
                "note_id": note["note_id"],
                "ratio_start": effective,
                "ratio_end": effective,
                "interpolation": "piecewise_linear",
            }
        )
        cursor = max(cursor, end)
    if cursor < total_samples:
        curve.append(
            {
                "start_sample": cursor,
                "end_sample": total_samples,
                "kind": "consonant_or_silence",
                "note_id": None,
                "ratio_start": 1.0,
                "ratio_end": 1.0,
                "interpolation": "piecewise_linear",
            }
        )
    return curve


def stretch_note(
    signal: np.ndarray,
    sample_rate: int,
    fps: float,
    requested_ratio: float,
    upper_bound: float,
    lower_bound: float = 0.5,
) -> tuple[np.ndarray, dict[str, Any]]:
    source = np.asarray(signal, dtype=np.float64)
    effective = float(min(max(requested_ratio, lower_bound), upper_bound))
    output = psola_time_stretch(source, sample_rate, fps, effective)
    actual = float(output.size / max(source.size, 1))
    return output, {
        "requested_ratio": float(requested_ratio),
        "effective_ratio": effective,
        "actual_ratio": actual,
        "clamped": bool(
            requested_ratio > upper_bound or requested_ratio < lower_bound
        ),
        "within_upper_bound": bool(actual <= upper_bound + 1e-12),
    }


def nearest_beat(
    time_seconds: float, tempo_bpm: float, offset_seconds: float
) -> tuple[float, float]:
    beat_duration = 60.0 / max(tempo_bpm, 1.0)
    beat_number = max(1, int(round((time_seconds - offset_seconds) / beat_duration)) + 1)
    beat_time = offset_seconds + (beat_number - 1) * beat_duration
    return beat_time, 1000.0 * (time_seconds - beat_time)


def stretch_residual_semitones(source_f0: float, output_f0: float) -> float:
    if source_f0 <= 0.0 or output_f0 <= 0.0:
        return 0.0
    return float(12.0 * math.log2(output_f0 / source_f0))
