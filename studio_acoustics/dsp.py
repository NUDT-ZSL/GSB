from __future__ import annotations

import math
from functools import lru_cache
from typing import Any

import numpy as np


def octave_band_mask(frequencies: np.ndarray, center_hz: float) -> np.ndarray:
    """Raised-cosine octave-band mask with unity pass-band transmission."""

    low = center_hz / math.sqrt(2.0)
    high = center_hz * math.sqrt(2.0)
    transition = np.maximum(1.0, 0.08 * center_hz)
    mask = np.zeros_like(frequencies, dtype=np.float64)
    inside = (frequencies >= low) & (frequencies <= high)
    mask[inside] = 1.0
    lower_t = (frequencies >= low - transition) & (frequencies < low)
    phase = (frequencies[lower_t] - (low - transition)) / transition
    mask[lower_t] = 0.5 - 0.5 * np.cos(np.pi * phase)
    upper_t = (frequencies > high) & (frequencies <= high + transition)
    phase = (frequencies[upper_t] - high) / transition
    mask[upper_t] = 0.5 + 0.5 * np.cos(np.pi * phase)
    return mask


@lru_cache(maxsize=32)
def _octave_fir(sample_rate_hz: float, center_hz: float) -> np.ndarray:
    """Return a compact symmetric, zero-phase FIR octave-band kernel."""

    taps = min(511, max(31, int(round(8.0 * sample_rate_hz / center_hz))))
    if taps % 2 == 0:
        taps += 1
    frequencies = np.fft.rfftfreq(taps, d=1.0 / sample_rate_hz)
    kernel = np.fft.irfft(octave_band_mask(frequencies, center_hz), n=taps)
    kernel = np.fft.fftshift(kernel)
    kernel *= np.hanning(taps)
    positions = np.arange(taps, dtype=np.float64) - (taps - 1) / 2.0
    center_response = np.sum(kernel * np.exp(-2j * np.pi * center_hz * positions / sample_rate_hz))
    if abs(center_response) < 1e-20:
        return kernel
    return kernel / float(abs(center_response))


def octave_band_filter(signal: np.ndarray, sample_rate_hz: float, center_hz: float) -> np.ndarray:
    """Filter with a compact symmetric FIR to avoid full-length FFT ringing."""

    values = np.asarray(signal, dtype=np.float64)
    kernel = _octave_fir(float(sample_rate_hz), float(center_hz))
    return np.convolve(values, kernel, mode="same")


def energy_envelope(signal: np.ndarray, sample_rate_hz: float, smoothing_ms: float = 0.35) -> np.ndarray:
    values = np.asarray(signal, dtype=np.float64)
    energy = values * values
    width = max(1, int(round(sample_rate_hz * smoothing_ms / 1000.0)))
    if width <= 1:
        return energy
    kernel = np.ones(width, dtype=np.float64) / width
    return np.convolve(energy, kernel, mode="same")


def parabolic_fraction(previous: float, center: float, following: float) -> float:
    denominator = previous - 2.0 * center + following
    if abs(denominator) < 1e-20:
        return 0.0
    return float(np.clip(0.5 * (previous - following) / denominator, -0.5, 0.5))


def _local_maxima(values: np.ndarray, start: int, end: int) -> np.ndarray:
    if end <= start + 2:
        return np.empty(0, dtype=np.int64)
    segment = values[start:end]
    middle = segment[1:-1]
    indices = np.where((middle > segment[:-2]) & (middle >= segment[2:]))[0] + start + 1
    return indices


def detect_direct_and_reflections(
    samples: np.ndarray,
    sample_rate_hz: float,
    early_window_ms: float = 30.0,
    reflection_threshold_db: float = -18.0,
    max_reflections: int = 24,
) -> dict[str, Any]:
    """Detect the direct peak and early reflections from an energy envelope.

    No geometric truth is used here. The first significant envelope rise defines
    the direct arrival; subsequent local maxima over the threshold are reported.
    """

    values = np.asarray(samples, dtype=np.float64)
    envelope = energy_envelope(values, sample_rate_hz)
    if not np.any(envelope > 0.0):
        raise ValueError("impulse response has no energy")
    peak_energy = float(np.max(envelope))
    # The 5% onset threshold rejects filter pre-ringing and low-level numerical
    # noise while still detecting a direct path well below the late tail.
    crossing_threshold = peak_energy * 0.05
    crossings = np.flatnonzero(envelope >= crossing_threshold)
    first_crossing = int(crossings[0])
    search_end = min(values.size, first_crossing + max(1, int(round(sample_rate_hz * 0.0007))))
    direct_index = first_crossing + int(np.argmax(envelope[first_crossing:search_end]))
    direct_fraction = 0.0
    if 0 < direct_index < envelope.size - 1:
        direct_fraction = parabolic_fraction(
            float(envelope[direct_index - 1]),
            float(envelope[direct_index]),
            float(envelope[direct_index + 1]),
        )
    direct_total = direct_index + direct_fraction
    direct_energy = float(envelope[direct_index])
    direct_amplitude = math.sqrt(max(direct_energy, 1e-30))

    window_start = direct_index + max(1, int(round(sample_rate_hz * 0.0008)))
    window_end = min(values.size, direct_index + int(round(sample_rate_hz * early_window_ms / 1000.0)))
    reflection_energy_floor = direct_energy * 10.0 ** (reflection_threshold_db / 10.0)
    minima_gap = max(1, int(round(sample_rate_hz * 0.0008)))
    candidates = _local_maxima(envelope, window_start, window_end)
    candidates = [int(index) for index in candidates if envelope[index] >= reflection_energy_floor]
    selected: list[int] = []
    for index in candidates:
        if not selected or index - selected[-1] >= minima_gap:
            selected.append(index)
        elif envelope[index] > envelope[selected[-1]]:
            selected[-1] = index
    selected = selected[:max_reflections]

    reflections: list[dict[str, Any]] = []
    for index in selected:
        fraction = 0.0
        if 0 < index < envelope.size - 1:
            fraction = parabolic_fraction(
                float(envelope[index - 1]),
                float(envelope[index]),
                float(envelope[index + 1]),
            )
        relative_db = 10.0 * math.log10(max(envelope[index], 1e-30) / max(direct_energy, 1e-30))
        reflections.append(
            {
                "sample_index": int(index),
                "fractional_offset": round(fraction, 8),
                "total_samples": round(index + fraction, 8),
                "delay_seconds": round((index + fraction) / sample_rate_hz, 10),
                "relative_level_db": round(relative_db, 6),
                "peak_energy": float(envelope[index]),
            }
        )

    return {
        "direct": {
            "sample_index": int(direct_index),
            "fractional_offset": round(direct_fraction, 8),
            "total_samples": round(direct_total, 8),
            "delay_seconds": round(direct_total / sample_rate_hz, 10),
            "peak_energy": direct_energy,
            "peak_amplitude": direct_amplitude,
        },
        "early_reflections": reflections,
        "method": {
            "envelope": "short-window energy",
            "direct_search_ms": 4.0,
            "reflection_window_ms": early_window_ms,
            "reflection_energy_threshold_db": reflection_threshold_db,
        },
    }


def classify_reflections(
    detected: list[dict[str, Any]],
    geometric: list[dict[str, Any]],
    sample_rate_hz: float,
    tolerance_samples: float,
    match_window_ms: float,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Match detected early peaks to first-order geometric image paths."""

    used_geometry: set[int] = set()
    classified: list[dict[str, Any]] = []
    for peak in detected:
        peak_samples = float(peak["total_samples"])
        match_index = None
        best_error = math.inf
        for index, path in enumerate(geometric):
            if index in used_geometry:
                continue
            truth_samples = path["delay_seconds"] * sample_rate_hz
            error = abs(truth_samples - peak_samples)
            if error < best_error:
                best_error = error
                match_index = index
        if match_index is not None and best_error <= tolerance_samples:
            used_geometry.add(match_index)
            path = geometric[match_index]
            plane = path["plane"]
            surface = path["surface"]
            error_samples = peak_samples - path["delay_seconds"] * sample_rate_hz
            classified.append(
                {
                    **peak,
                    "plane": plane,
                    "surface": surface,
                    "matched_delay_samples": round(
                        path["delay_seconds"] * sample_rate_hz, 8
                    ),
                    "delay_error_samples": round(error_samples, 8),
                    "classification": "matched",
                }
            )
        else:
            within_window = peak["delay_seconds"] * 1000.0 <= match_window_ms
            classified.append(
                {
                    **peak,
                    "plane": "undetermined",
                    "surface": None,
                    "matched_delay_samples": None,
                    "delay_error_samples": None,
                    "classification": "unmatched_early_path" if within_window else "outside_reflection_window",
                }
            )
    truth_matches = [
        {
            **path,
            "delay_samples": round(path["delay_seconds"] * sample_rate_hz, 8),
            "detected": index in used_geometry,
        }
        for index, path in enumerate(geometric)
    ]
    summary = {
        "geometric_reflections": len(geometric),
        "detected_reflections": len(detected),
        "matched_reflections": len(used_geometry),
        "horizontal_matched": sum(1 for item in classified if item["plane"] == "horizontal"),
        "vertical_matched": sum(1 for item in classified if item["plane"] == "vertical"),
        "truth": truth_matches,
    }
    return classified, summary


def schroeder_rt60(
    samples: np.ndarray,
    sample_rate_hz: float,
    center_hz: float,
    fit_start_db: float = -5.0,
    fit_end_db: float = -25.0,
) -> dict[str, Any]:
    """Estimate octave-band RT60 from the Schroeder reverse energy integral."""

    band_signal = octave_band_filter(samples, sample_rate_hz, center_hz)
    return schroeder_rt60_from_signal(
        band_signal,
        sample_rate_hz,
        fit_start_db=fit_start_db,
        fit_end_db=fit_end_db,
    )


def schroeder_rt60_from_signal(
    band_signal: np.ndarray,
    sample_rate_hz: float,
    fit_start_db: float = -5.0,
    fit_end_db: float = -25.0,
) -> dict[str, Any]:
    """Estimate RT60 from an already octave-band-filtered signal."""

    energy = np.asarray(band_signal, dtype=np.float64) ** 2
    total_energy = float(np.sum(energy))
    if total_energy <= 1e-30:
        return {
            "rt60_seconds": None,
            "fit_start_seconds": None,
            "fit_end_seconds": None,
            "fit_start_db": fit_start_db,
            "fit_end_db": fit_end_db,
            "valid": False,
            "reason": "empty_band_energy",
        }
    backward = np.cumsum(energy[::-1])[::-1]
    decay_db = 10.0 * np.log10(np.maximum(backward, 1e-30) / backward[0])
    time_seconds = np.arange(band_signal.size, dtype=np.float64) / sample_rate_hz

    # A short dB-domain smoothing suppresses statistical fluctuation without
    # altering the fitted global slope.
    smooth_width = max(1, int(round(sample_rate_hz * 0.002)))
    if smooth_width > 1:
        decay_db = np.convolve(decay_db, np.ones(smooth_width) / smooth_width, mode="same")
    fit_indices = np.flatnonzero((decay_db <= fit_start_db) & (decay_db >= fit_end_db))
    if fit_indices.size < max(12, int(sample_rate_hz * 0.01)):
        return {
            "rt60_seconds": None,
            "fit_start_seconds": None,
            "fit_end_seconds": None,
            "fit_start_db": fit_start_db,
            "fit_end_db": fit_end_db,
            "valid": False,
            "reason": "edc_does_not_reach_fit_interval",
        }
    times = time_seconds[fit_indices]
    levels = decay_db[fit_indices]
    slope, intercept = np.polyfit(times, levels, 1)
    if slope >= 0:
        return {
            "rt60_seconds": None,
            "fit_start_seconds": None,
            "fit_end_seconds": None,
            "fit_start_db": fit_start_db,
            "fit_end_db": fit_end_db,
            "valid": False,
            "reason": "non_decaying_edc",
        }
    rt60 = -60.0 / float(slope)
    return {
        "rt60_seconds": round(rt60, 8),
        "fit_start_seconds": round(float(times[0]), 8),
        "fit_end_seconds": round(float(times[-1]), 8),
        "fit_start_db": fit_start_db,
        "fit_end_db": fit_end_db,
        "regression_slope_db_per_second": round(float(slope), 8),
        "valid": True,
        "reason": None,
    }


def band_energy_metrics_from_signal(
    band_signal: np.ndarray,
    sample_rate_hz: float,
    direct_delay_seconds: float,
    direct_window_ms: float,
    late_start_ms: float,
) -> dict[str, Any]:
    values = np.asarray(band_signal, dtype=np.float64)
    direct_start = max(0, int(round((direct_delay_seconds - 0.0015) * sample_rate_hz)))
    direct_end = min(
        values.size,
        int(round((direct_delay_seconds + direct_window_ms / 1000.0) * sample_rate_hz)),
    )
    late_start = min(
        values.size,
        int(round((direct_delay_seconds + late_start_ms / 1000.0) * sample_rate_hz)),
    )
    early_window_end = min(
        values.size,
        int(round((direct_delay_seconds + 0.030) * sample_rate_hz)),
    )
    energy = values * values
    direct_energy = float(np.sum(energy[direct_start:direct_end]))
    early_energy = float(np.sum(energy[direct_end:early_window_end]))
    late_energy = float(np.sum(energy[late_start:]))
    total_energy = float(np.sum(energy))
    drr = 10.0 * math.log10(max(direct_energy, 1e-30) / max(late_energy, 1e-30))
    early_ratio = 10.0 * math.log10(max(early_energy, 1e-30) / max(direct_energy, 1e-30))
    return {
        "direct_energy": direct_energy,
        "early_energy": early_energy,
        "late_energy": late_energy,
        "total_energy": total_energy,
        "drr_db": round(drr, 6),
        "early_reflection_to_direct_db": round(early_ratio, 6),
    }


def band_energies(
    samples: np.ndarray,
    sample_rate_hz: float,
    bands_hz: list[int],
    direct_delay_seconds: float,
    direct_window_ms: float,
    late_start_ms: float,
) -> dict[str, dict[str, Any]]:
    """Compute per-band direct and reverberant energy around a direct arrival."""

    values = np.asarray(samples, dtype=np.float64)
    direct_start = max(0, int(round((direct_delay_seconds - 0.0015) * sample_rate_hz)))
    direct_end = min(
        values.size,
        int(round((direct_delay_seconds + direct_window_ms / 1000.0) * sample_rate_hz)),
    )
    late_start = min(values.size, int(round((direct_delay_seconds + late_start_ms / 1000.0) * sample_rate_hz)))
    result: dict[str, dict[str, Any]] = {}
    for band in bands_hz:
        filtered = octave_band_filter(values, sample_rate_hz, float(band))
        energy = filtered * filtered
        direct_energy = float(np.sum(energy[direct_start:direct_end]))
        late_energy = float(np.sum(energy[late_start:]))
        total_energy = float(np.sum(energy))
        drr = 10.0 * math.log10(max(direct_energy, 1e-30) / max(late_energy, 1e-30))
        result[str(band)] = {
            "direct_energy": direct_energy,
            "late_energy": late_energy,
            "total_energy": total_energy,
            "drr_db": round(drr, 6),
        }
    return result
