"""Per-note acoustic features derived only from NumPy and the standard library."""

from __future__ import annotations

import math
from typing import Any

import numpy as np


EPS = np.finfo(float).eps


def _seconds_to_samples(seconds: float, sample_rate: int) -> int:
    return max(1, int(round(seconds * sample_rate)))


def _safe_db(value: float) -> float:
    return float(10.0 * math.log10(max(float(value), EPS)))


def _finite_or_none(value: float | int | None) -> float | None:
    if value is None:
        return None
    number = float(value)
    return number if math.isfinite(number) else None


def _frames(samples: np.ndarray, frame_length: int, hop_length: int) -> np.ndarray:
    if samples.size == 0:
        return np.zeros((1, frame_length), dtype=np.float64)
    frame_length = max(1, int(frame_length))
    hop_length = max(1, int(hop_length))
    starts = np.arange(0, samples.size, hop_length, dtype=np.int64)
    padded = np.pad(samples, (frame_length, frame_length), mode="constant")
    windows = np.lib.stride_tricks.sliding_window_view(padded, frame_length)
    return np.asarray(windows[starts + frame_length], dtype=np.float64)


def _short_time_energy(
    samples: np.ndarray, sample_rate: int, window_ms: float, hop_ms: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    frame_length = _seconds_to_samples(window_ms / 1000.0, sample_rate)
    hop_length = _seconds_to_samples(hop_ms / 1000.0, sample_rate)
    windows = _frames(samples, frame_length, hop_length)
    taper = np.hanning(frame_length)
    if np.sum(taper) <= 0:
        taper = np.ones(frame_length)
    energy = np.mean((windows * taper) ** 2, axis=1)
    times = (
        np.arange(windows.shape[0], dtype=np.float64) * hop_length
        + frame_length / 2.0
    ) / sample_rate
    level_db = 10.0 * np.log10(np.maximum(energy, EPS))
    return times, energy, level_db


def _crossing_time(
    times: np.ndarray, values: np.ndarray, threshold: float, start: int, end: int
) -> float | None:
    for index in range(max(1, start), min(end, values.size - 1) + 1):
        left = values[index - 1]
        right = values[index]
        if left < threshold <= right:
            span = right - left
            fraction = 0.0 if span <= 0 else (threshold - left) / span
            return float(times[index - 1] + fraction * (times[index] - times[index - 1]))
    return None


def extract_onset_features(
    samples: np.ndarray, sample_rate: int, analysis: dict[str, Any]
) -> dict[str, Any]:
    times, energy, level_db = _short_time_energy(
        samples,
        sample_rate,
        float(analysis["onset_window_ms"]),
        float(analysis["onset_hop_ms"]),
    )
    if energy.size < 2 or float(np.max(energy)) <= EPS:
        return {
            "method": "fixed_short_time_energy",
            "window_ms": float(analysis["onset_window_ms"]),
            "hop_ms": float(analysis["onset_hop_ms"]),
            "level_scale": "db_relative_to_note_peak",
            "error": "音符能量不足，无法提取起音",
        }

    peak_index = int(np.argmax(energy))
    peak_energy = float(energy[peak_index])
    relative_db = level_db - level_db[peak_index]
    floor_energy = peak_energy * (10.0 ** (float(analysis["onset_floor_db"]) / 10.0))

    onset_index = 0
    for index in range(0, peak_index + 1):
        if energy[index] >= floor_energy:
            following = energy[index : min(index + 3, peak_index + 1)]
            if following.size == 0 or np.all(following >= floor_energy * 0.5):
                onset_index = index
                break

    low_db = float(analysis["onset_slope_low_db"])
    high_db = float(analysis["onset_slope_high_db"])
    slope_indices = [
        index
        for index in range(onset_index, peak_index + 1)
        if low_db <= relative_db[index] <= high_db
    ]
    if len(slope_indices) < 2:
        slope_indices = list(range(onset_index, peak_index + 1))
    if len(slope_indices) >= 2:
        slope_times = times[slope_indices]
        slope_values = level_db[slope_indices]
        slope = float(np.polyfit(slope_times, slope_values, 1)[0])
    else:
        slope = 0.0

    low_energy = 0.10 * peak_energy
    high_energy = 0.90 * peak_energy
    low_time = _crossing_time(
        times, energy, low_energy, onset_index, peak_index
    )
    high_time = _crossing_time(
        times, energy, high_energy, onset_index, peak_index
    )
    if low_time is None:
        low_time = float(times[onset_index])
    if high_time is None:
        high_time = float(times[peak_index])

    centroid_slice = slice(onset_index, peak_index + 1)
    centroid_weights = energy[centroid_slice]
    if float(np.sum(centroid_weights)) > EPS:
        transient_centroid = float(
            np.sum(times[centroid_slice] * centroid_weights)
            / np.sum(centroid_weights)
        )
    else:
        transient_centroid = float(times[peak_index])

    return {
        "method": "fixed_short_time_energy",
        "window_ms": float(analysis["onset_window_ms"]),
        "hop_ms": float(analysis["onset_hop_ms"]),
        "level_scale": "db_relative_to_note_peak",
        "detected_onset_ms": 1000.0 * float(times[onset_index]),
        "peak_ms": 1000.0 * float(times[peak_index]),
        "energy_rise_slope_db_per_s": slope,
        "transient_centroid_ms": 1000.0 * transient_centroid,
        "rise_time_ms": 1000.0 * max(0.0, high_time - low_time),
        "onset_level_db_re_peak": float(relative_db[onset_index]),
        "attack_peak_energy": peak_energy,
    }


def _find_decay_start(
    times: np.ndarray,
    energy: np.ndarray,
    level_db: np.ndarray,
    onset_s: float,
    analysis: dict[str, Any],
) -> tuple[int, int, int, str]:
    if energy.size < 5:
        return 0, 0, energy.size - 1, "too_short"
    peak_index = int(np.argmax(energy))
    hop_s = float(times[1] - times[0]) if times.size > 1 else 0.005
    confirm = max(1, int(analysis["decay_confirm_frames"]))
    drop_db = float(analysis["decay_drop_db"])

    search_start = max(
        peak_index + 2,
        onset_index_from_time(times, onset_s) + max(2, int(0.05 / hop_s)),
    )
    threshold = level_db[peak_index] - drop_db
    decay_index = energy.size - 1
    status = "no_decay_detected"
    for index in range(search_start, energy.size - confirm + 1):
        if np.all(level_db[index : index + confirm] < threshold):
            decay_index = index
            status = "detected"
            break

    if status != "detected":
        decay_index = max(search_start + 2, int(0.78 * energy.size))
        decay_index = min(decay_index, energy.size - 2)

    guard_s = float(analysis["stable_guard_ms"]) / 1000.0
    guard_frames = max(1, int(round(guard_s / max(hop_s, EPS))))
    stable_start = max(
        onset_index_from_time(times, onset_s) + guard_frames,
        int(round(0.06 / max(hop_s, EPS))),
    )
    stable_end = max(stable_start + 2, decay_index - max(1, guard_frames // 3))
    stable_end = min(stable_end, energy.size - 1)
    if stable_start >= stable_end:
        stable_start = max(0, stable_end - 3)
    return stable_start, stable_end, decay_index, status


def onset_index_from_time(times: np.ndarray, onset_s: float) -> int:
    if times.size == 0:
        return 0
    return int(np.searchsorted(times, onset_s, side="left"))


def _next_power_of_two(value: int) -> int:
    return 1 << max(1, int(value - 1).bit_length())


def _interp_power(frequencies: np.ndarray, power: np.ndarray, at: float) -> float:
    return float(np.interp(at, frequencies, power, left=0.0, right=0.0))


def _refine_peak(
    frequencies: np.ndarray, magnitude: np.ndarray, index: int
) -> float:
    if index <= 0 or index >= magnitude.size - 1:
        return float(frequencies[index])
    y0 = math.log(max(float(magnitude[index - 1]), EPS))
    y1 = math.log(max(float(magnitude[index]), EPS))
    y2 = math.log(max(float(magnitude[index + 1]), EPS))
    denominator = y0 - 2.0 * y1 + y2
    if abs(denominator) < 1e-15:
        return float(frequencies[index])
    offset = 0.5 * (y0 - y2) / denominator
    offset = max(-0.5, min(0.5, offset))
    bin_width = float(frequencies[1] - frequencies[0])
    return float(frequencies[index] + offset * bin_width)


def _parabolic_frequency(
    values: np.ndarray, frequencies: np.ndarray, index: int
) -> float:
    if index <= 0 or index >= values.size - 1:
        return float(frequencies[index])
    y0, y1, y2 = float(values[index - 1]), float(values[index]), float(values[index + 1])
    denominator = y0 - 2.0 * y1 + y2
    if abs(denominator) < 1e-15:
        return float(frequencies[index])
    offset = 0.5 * (y0 - y2) / denominator
    offset = max(-0.5, min(0.5, offset))
    return float(frequencies[index] + offset * (frequencies[1] - frequencies[0]))


def _estimate_f0_hps(
    frequencies: np.ndarray,
    power: np.ndarray,
    annotated_pitch_hz: float,
    sample_rate: int,
    max_harmonics: int,
) -> float:
    candidate_low = annotated_pitch_hz * 0.97
    candidate_high = annotated_pitch_hz * 1.03
    candidates = np.linspace(candidate_low, candidate_high, 361)
    harmonic_limit = min(max_harmonics, int(sample_rate * 0.45 / annotated_pitch_hz))
    harmonic_limit = max(1, harmonic_limit)
    score = np.zeros_like(candidates)
    for harmonic in range(1, harmonic_limit + 1):
        expected = candidates * harmonic
        valid = expected < sample_rate / 2.0
        if not np.any(valid):
            continue
        interpolated = np.interp(
            expected[valid], frequencies, power, left=0.0, right=0.0
        )
        score[valid] += np.log10(np.maximum(interpolated, EPS))
    if float(np.max(score)) <= -10.0:
        return float(annotated_pitch_hz)
    index = int(np.argmax(score))
    if 0 < index < score.size - 1:
        refined_index = index + 0.5 * (score[index - 1] - score[index + 1]) / max(
            score[index - 1] - 2.0 * score[index] + score[index + 1], EPS
        )
        refined_index = max(index - 0.5, min(index + 0.5, refined_index))
        return float(candidates[0] + refined_index * (candidates[1] - candidates[0]))
    return float(candidates[index])


def _band_power(
    frequencies: np.ndarray,
    power: np.ndarray,
    low_hz: float,
    high_hz: float,
) -> float:
    mask = (frequencies >= low_hz) & (frequencies <= high_hz)
    return float(np.sum(power[mask]))


def analyze_harmonics(
    stable_samples: np.ndarray,
    sample_rate: int,
    annotated_pitch_hz: float,
    band_config: dict[str, Any],
    analysis: dict[str, Any],
) -> dict[str, Any]:
    if stable_samples.size < 32:
        raise ValueError("稳定段过短，无法进行谐波跟踪")
    centered = stable_samples - float(np.mean(stable_samples))
    taper = np.hanning(centered.size)
    taper_energy = float(np.sum(taper**2))
    nfft = _next_power_of_two(max(8192, centered.size * 2))
    spectrum = np.fft.rfft(centered * taper, n=nfft)
    magnitude = np.abs(spectrum)
    power = magnitude**2
    frequencies = np.fft.rfftfreq(nfft, d=1.0 / sample_rate)
    power_scale = 2.0 / (sample_rate * max(taper_energy, EPS))

    f0 = _estimate_f0_hps(
        frequencies,
        power,
        annotated_pitch_hz,
        sample_rate,
        int(analysis["max_harmonics"]),
    )
    nyquist = sample_rate / 2.0
    max_harmonic = min(
        int(analysis["max_harmonics"]),
        max(1, int(math.floor(0.96 * nyquist / max(f0, EPS)))),
    )
    search_ratio = float(analysis["harmonic_search_ratio"])
    bandwidth_ratio = float(analysis["harmonic_bandwidth_ratio"])
    minimum_bandwidth = float(analysis["harmonic_min_bandwidth_hz"])
    snr_floor_db = float(analysis["harmonic_snr_db"])

    harmonics: list[dict[str, Any]] = []
    for harmonic_number in range(1, max_harmonic + 1):
        expected = harmonic_number * f0
        search_halfwidth = max(search_ratio * expected, 2.0 * frequencies[1])
        search_halfwidth = min(search_halfwidth, 0.42 * f0)
        low = max(0.0, expected - search_halfwidth)
        high = min(nyquist, expected + search_halfwidth)
        indices = np.flatnonzero((frequencies >= low) & (frequencies <= high))
        if indices.size == 0:
            continue
        local_magnitude = magnitude[indices]
        local_index = int(indices[int(np.argmax(local_magnitude))])
        peak_hz = _refine_peak(frequencies, magnitude, local_index)
        half_bandwidth = max(minimum_bandwidth, bandwidth_ratio * expected)
        half_bandwidth = min(half_bandwidth, 0.35 * f0)
        energy_mask = (
            (frequencies >= peak_hz - half_bandwidth)
            & (frequencies <= peak_hz + half_bandwidth)
        )
        energy = float(np.sum(power[energy_mask]) * power_scale)

        noise_mask = (
            (frequencies >= max(0.0, expected - 0.42 * f0))
            & (frequencies <= min(nyquist, expected + 0.42 * f0))
            & ~(
                (frequencies >= peak_hz - 2.0 * half_bandwidth)
                & (frequencies <= peak_hz + 2.0 * half_bandwidth)
            )
        )
        noise_median = float(np.median(power[noise_mask])) if np.any(noise_mask) else EPS
        peak_power = float(np.max(local_magnitude)) ** 2
        snr_db = _safe_db(peak_power / max(noise_median, EPS))
        tracked = snr_db >= snr_floor_db

        if peak_hz < band_config["body_resonance_hz"][0]:
            band_role = "below_body_band"
        elif peak_hz <= band_config["body_resonance_hz"][1]:
            band_role = "body_resonance"
        elif band_config["bow_noise_hz"][0] <= peak_hz <= band_config["bow_noise_hz"][1]:
            band_role = "bow_noise_band_harmonic"
        elif peak_hz > band_config["body_resonance_hz"][1]:
            band_role = (
                "transition"
                if peak_hz < band_config["bow_noise_hz"][0]
                else "upper_harmonic"
            )
        else:
            band_role = "transition"

        harmonics.append(
            {
                "harmonic": harmonic_number,
                "expected_hz": expected,
                "frequency_hz": peak_hz,
                "frequency_error_hz": peak_hz - expected,
                "bandwidth_hz": 2.0 * half_bandwidth,
                "energy_linear": energy,
                "snr_db": snr_db,
                "tracked": bool(tracked),
                "band_role": band_role,
            }
        )

    tracked_harmonics = [item for item in harmonics if item["tracked"]]
    if not tracked_harmonics:
        tracked_harmonics = harmonics
    total_energy = float(sum(item["energy_linear"] for item in tracked_harmonics))
    total_energy = max(total_energy, EPS)
    for item in harmonics:
        item["energy_relative_db"] = _safe_db(item["energy_linear"] / total_energy)

    body_low, body_high = [float(value) for value in band_config["body_resonance_hz"]]
    noise_low, noise_high = [float(value) for value in band_config["bow_noise_hz"]]
    body_harmonics = [
        item
        for item in tracked_harmonics
        if body_low <= item["frequency_hz"] <= body_high
    ]
    bow_band_harmonics = [
        item
        for item in tracked_harmonics
        if noise_low <= item["frequency_hz"] <= noise_high
    ]
    body_energy = float(sum(item["energy_linear"] for item in body_harmonics))
    body_band_total = _band_power(frequencies, power, body_low, body_high) * power_scale
    bow_band_total = _band_power(frequencies, power, noise_low, noise_high) * power_scale
    bow_harmonic_energy = float(
        sum(item["energy_linear"] for item in bow_band_harmonics)
    )
    bow_noise_energy = max(0.0, bow_band_total - bow_harmonic_energy)
    body_residual_energy = max(0.0, body_band_total - body_energy)

    resonance = _resonance_track(
        tracked_harmonics,
        body_low,
        body_high,
        float(analysis["source_amplitude_tilt"]),
    )
    peak_band_ratio_db = None
    peak_band_energy = None
    if resonance["strongest_peak_hz"] is not None:
        peak_halfwidth = max(0.45 * f0, float(analysis["harmonic_min_bandwidth_hz"]))
        peak_low = max(0.0, float(resonance["strongest_peak_hz"]) - peak_halfwidth)
        peak_high = float(resonance["strongest_peak_hz"]) + peak_halfwidth
        peak_band_energy = float(
            sum(
                item["energy_linear"]
                for item in tracked_harmonics
                if peak_low <= item["frequency_hz"] <= peak_high
            )
        )
        peak_band_ratio_db = _safe_db(peak_band_energy / total_energy)
    strongest = max(tracked_harmonics, key=lambda item: item["energy_linear"])
    return {
        "annotated_pitch_hz": float(annotated_pitch_hz),
        "estimated_f0_hz": float(f0),
        "pitch_error_hz": float(f0 - annotated_pitch_hz),
        "harmonic_count": len(harmonics),
        "tracked_harmonic_count": len(tracked_harmonics),
        "harmonics": harmonics,
        "total_harmonic_energy": total_energy,
        "strongest_harmonic": int(strongest["harmonic"]),
        "body_resonance_hz": [body_low, body_high],
        "bow_noise_hz": [noise_low, noise_high],
        "body_resonance_harmonic_energy": body_energy,
        "body_resonance_energy_ratio_db": _safe_db(body_energy / total_energy),
        "body_band_total_energy": body_band_total,
        "body_residual_energy": body_residual_energy,
        "noise_band_total_energy": bow_band_total,
        "bow_band_harmonic_energy": bow_harmonic_energy,
        "bow_noise_energy": bow_noise_energy,
        "bow_noise_ratio_db": _safe_db(bow_noise_energy / total_energy),
        "resonance_peaks_hz": resonance["peaks_hz"],
        "resonance_peak_hz": resonance["strongest_peak_hz"],
        "resonance_centroid_hz": resonance["centroid_hz"],
        "resonance_strength_db": resonance["strength_db"],
        "resonance_peak_band_energy": peak_band_energy,
        "resonance_peak_band_energy_ratio_db": peak_band_ratio_db,
    }


def _resonance_track(
    harmonics: list[dict[str, Any]],
    low_hz: float,
    high_hz: float,
    source_amplitude_tilt: float,
) -> dict[str, Any]:
    candidates = [
        item
        for item in harmonics
        if low_hz <= item["frequency_hz"] <= high_hz
        and item["energy_linear"] > EPS
    ]
    if not candidates:
        return {
            "peaks_hz": [],
            "strongest_peak_hz": None,
            "centroid_hz": None,
            "strength_db": None,
        }

    frequencies = np.asarray(
        [item["frequency_hz"] for item in candidates], dtype=np.float64
    )
    energies = np.asarray(
        [item["energy_linear"] for item in candidates], dtype=np.float64
    )
    numbers = np.asarray(
        [item["harmonic"] for item in candidates], dtype=np.float64
    )
    shape_db = (
        10.0 * np.log10(np.maximum(energies, EPS))
        + 20.0 * source_amplitude_tilt * np.log10(np.maximum(numbers, 1.0))
    )

    local_peaks: list[int] = []
    for index in range(len(candidates)):
        left = shape_db[index - 1] if index > 0 else -np.inf
        right = shape_db[index + 1] if index < len(candidates) - 1 else -np.inf
        if shape_db[index] >= left and shape_db[index] >= right:
            local_peaks.append(index)
    if not local_peaks:
        local_peaks = [int(np.argmax(shape_db))]

    peaks = sorted(
        _parabolic_frequency(shape_db, frequencies, index)
        for index in local_peaks
    )
    strongest_index = int(np.argmax(shape_db))
    strongest_peak = _parabolic_frequency(shape_db, frequencies, strongest_index)
    centroid = float(np.sum(frequencies * energies) / np.sum(energies))
    baseline = float(np.median(shape_db))
    return {
        "peaks_hz": [float(value) for value in peaks],
        "strongest_peak_hz": float(strongest_peak),
        "centroid_hz": centroid,
        "strength_db": float(shape_db[strongest_index] - baseline),
    }


def _stft(
    samples: np.ndarray, sample_rate: int, window_ms: float, hop_ms: float
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    frame_length = _seconds_to_samples(window_ms / 1000.0, sample_rate)
    hop_length = _seconds_to_samples(hop_ms / 1000.0, sample_rate)
    windows = _frames(samples, frame_length, hop_length)
    taper = np.hanning(frame_length)
    nfft = _next_power_of_two(max(4096, frame_length))
    spectrum = np.fft.rfft(windows * taper, n=nfft, axis=1)
    magnitude = np.abs(spectrum)
    times = (
        np.arange(windows.shape[0], dtype=np.float64) * hop_length
        + frame_length / 2.0
    ) / sample_rate
    frequencies = np.fft.rfftfreq(nfft, d=1.0 / sample_rate)
    return times, frequencies, magnitude


def _fit_decay(
    times: np.ndarray,
    amplitude: np.ndarray,
    decay_start_s: float,
    duration_s: float,
    analysis: dict[str, Any],
    residual_limit_db: float,
) -> dict[str, Any]:
    window_s = float(analysis["decay_demod_window_ms"]) / 1000.0
    skip_s = float(analysis["decay_fit_skip_ms"]) / 1000.0
    reflection_s = float(analysis["reflection_window_ms"]) / 1000.0
    min_fit_s = float(analysis["decay_min_fit_ms"]) / 1000.0
    fit_start = min(duration_s - 0.5 * window_s, decay_start_s + skip_s)
    if amplitude.size == 0 or float(np.max(amplitude)) <= EPS:
        return {
            "valid": False,
            "reason": "empty_harmonic_envelope",
            "decay_time_constant_s": None,
            "residual_rms_db": None,
            "residual_over_limit": True,
        }

    peak_amplitude = float(np.max(amplitude))
    end_limit = max(fit_start + min_fit_s, duration_s - 0.5 * window_s)
    fit_mask = (times >= fit_start) & (times <= end_limit)
    above = amplitude >= max(peak_amplitude * float(analysis["decay_snr_ratio"]), EPS)
    candidate_indices = np.flatnonzero(fit_mask & above)
    if candidate_indices.size < 4:
        return {
            "valid": False,
            "reason": "insufficient_decay_points",
            "fit_start_s": fit_start,
            "decay_time_constant_s": None,
            "residual_rms_db": None,
            "residual_over_limit": True,
        }

    first = int(candidate_indices[0])
    last = first
    for index in candidate_indices:
        if index > last + 2:
            break
        last = int(index)
    selected = np.arange(first, last + 1)
    selected = selected[above[selected]]
    if selected.size < 4:
        selected = candidate_indices

    fit_times = times[selected]
    fit_amplitudes = np.maximum(amplitude[selected], EPS)
    log_amplitude = np.log(fit_amplitudes)
    slope, intercept = np.polyfit(fit_times, log_amplitude, 1)
    fitted_log = slope * fit_times + intercept
    residual = 20.0 * (log_amplitude - fitted_log) / math.log(10.0)
    residual_rms = float(np.sqrt(np.mean(residual**2)))

    if slope < -1e-6:
        tau = float(-1.0 / slope)
    else:
        tau = None

    early_mask = (times >= decay_start_s) & (times < decay_start_s + reflection_s)
    total_mask = (times >= decay_start_s) & (times <= times[last])
    observed_early = float(np.sum(amplitude[early_mask] ** 2))
    predicted_early = float(
        np.sum(np.exp(np.clip(2.0 * (slope * times[early_mask] + intercept), -40, 40)))
    )
    observed_total = float(np.sum(amplitude[total_mask] ** 2))
    excess = max(0.0, observed_early - predicted_early)
    reflection_ratio = (
        float(min(1.0, excess / observed_total)) if observed_total > EPS else 0.0
    )
    early_fraction = (
        float(observed_early / observed_total) if observed_total > EPS else 0.0
    )
    ss_total = float(np.sum((log_amplitude - np.mean(log_amplitude)) ** 2))
    ss_residual = float(np.sum((log_amplitude - fitted_log) ** 2))
    r_squared = 1.0 - ss_residual / ss_total if ss_total > EPS else 0.0

    return {
        "valid": bool(tau is not None and tau > 0),
        "reason": None if tau is not None else "non_decaying_slope",
        "fit_start_s": float(fit_times[0]),
        "fit_end_s": float(fit_times[-1]),
        "fit_points": int(selected.size),
        "decay_time_constant_s": tau,
        "decay_slope_per_s": float(slope),
        "residual_rms_db": residual_rms,
        "residual_over_limit": bool(residual_rms > residual_limit_db),
        "fit_r_squared": float(max(0.0, min(1.0, r_squared))),
        "early_reflection_energy_ratio": reflection_ratio,
        "early_energy_fraction": early_fraction,
    }


def analyze_harmonic_decay(
    note_samples: np.ndarray,
    sample_rate: int,
    harmonics: list[dict[str, Any]],
    decay_start_s: float,
    duration_s: float,
    analysis: dict[str, Any],
    residual_limit_db: float,
) -> dict[str, Any]:
    demod_window = _seconds_to_samples(
        float(analysis["decay_demod_window_ms"]) / 1000.0, sample_rate
    )
    hop = _seconds_to_samples(
        float(analysis["stft_hop_ms"]) / 1000.0, sample_rate
    )
    sample_times = np.arange(note_samples.size, dtype=np.float64) / sample_rate
    times = sample_times[::hop]
    rows: list[dict[str, Any]] = []
    max_decay_harmonics = int(analysis["max_analysis_harmonics_decay"])
    for harmonic in harmonics[:max_decay_harmonics]:
        center = float(harmonic["frequency_hz"])
        demodulated = note_samples * np.exp(
            -2j * np.pi * center * sample_times
        )
        half = demod_window // 2
        padded = np.pad(
            demodulated,
            (half, demod_window - half - 1),
            mode="constant",
        )
        cumulative = np.concatenate(
            ([0.0 + 0.0j], np.cumsum(padded, dtype=np.complex128))
        )
        smoothed = (
            cumulative[demod_window:] - cumulative[:-demod_window]
        ) / demod_window
        amplitude = 2.0 * np.abs(smoothed[::hop])
        fit = _fit_decay(
            times,
            amplitude,
            decay_start_s,
            duration_s,
            analysis,
            residual_limit_db,
        )
        rows.append(
            {
                "harmonic": int(harmonic["harmonic"]),
                "frequency_hz": center,
                **fit,
            }
        )

    valid_rows = [
        row
        for row in rows
        if row["valid"] and row["decay_time_constant_s"] is not None
    ]
    weights = np.asarray([1.0 / (row["residual_rms_db"] + 0.25) for row in valid_rows])
    taus = np.asarray([row["decay_time_constant_s"] for row in valid_rows])
    median_tau = float(np.median(taus)) if taus.size else None
    weighted_tau = float(np.sum(taus * weights) / np.sum(weights)) if taus.size else None
    reflection_values = [
        row["early_reflection_energy_ratio"]
        for row in rows
        if row["valid"]
    ]
    return {
        "fit_method": "log_linear_exponential",
        "decay_start_s": decay_start_s,
        "fit_skip_ms": float(analysis["decay_fit_skip_ms"]),
        "reflection_window_ms": float(analysis["reflection_window_ms"]),
        "harmonics": rows,
        "valid_harmonic_count": len(valid_rows),
        "median_decay_time_constant_s": median_tau,
        "weighted_decay_time_constant_s": weighted_tau,
        "mean_early_reflection_energy_ratio": (
            float(np.mean(reflection_values)) if reflection_values else None
        ),
        "residual_over_limit_harmonics": [
            int(row["harmonic"]) for row in rows if row["residual_over_limit"]
        ],
    }


def extract_note_features(
    note_samples: np.ndarray,
    sample_rate: int,
    note: dict[str, Any],
    band_config: dict[str, Any],
    analysis: dict[str, Any],
    residual_limit_db: float = 3.0,
) -> dict[str, Any]:
    duration_s = note_samples.size / sample_rate
    onset = extract_onset_features(note_samples, sample_rate, analysis)
    if "error" in onset:
        raise ValueError(onset["error"])

    envelope_times, envelope_energy, envelope_db = _short_time_energy(
        note_samples,
        sample_rate,
        float(analysis["envelope_window_ms"]),
        float(analysis["envelope_hop_ms"]),
    )
    onset_s = float(onset["detected_onset_ms"]) / 1000.0
    stable_start_i, stable_end_i, decay_i, decay_status = _find_decay_start(
        envelope_times, envelope_energy, envelope_db, onset_s, analysis
    )
    stable_start_s = float(envelope_times[stable_start_i])
    stable_end_s = float(envelope_times[stable_end_i])
    decay_start_s = float(envelope_times[decay_i])

    stable_start_sample = max(0, int(round(stable_start_s * sample_rate)))
    stable_end_sample = min(note_samples.size, int(round(stable_end_s * sample_rate)))
    if stable_end_sample - stable_start_sample < max(128, int(0.04 * sample_rate)):
        stable_start_s = min(duration_s * 0.12, max(onset_s + 0.02, 0.02))
        stable_end_s = max(stable_start_s + 0.05, duration_s * 0.65)
        stable_start_sample = max(0, int(round(stable_start_s * sample_rate)))
        stable_end_sample = min(note_samples.size, int(round(stable_end_s * sample_rate)))
    stable_samples = note_samples[stable_start_sample:stable_end_sample]

    harmonic_result = analyze_harmonics(
        stable_samples,
        sample_rate,
        float(note["pitch_hz"]),
        band_config,
        analysis,
    )
    decay_result = analyze_harmonic_decay(
        note_samples,
        sample_rate,
        harmonic_result["harmonics"],
        decay_start_s,
        duration_s,
        analysis,
        residual_limit_db,
    )

    warnings: list[str] = []
    if decay_status != "detected":
        warnings.append("未检测到持续衰减段，衰减常数可信度较低")
    if harmonic_result["tracked_harmonic_count"] < 2:
        warnings.append("有效谐波簇过少")
    if decay_result["valid_harmonic_count"] == 0:
        warnings.append("没有可拟合的谐波衰减段")
    if decay_result["residual_over_limit_harmonics"]:
        warnings.append(
            "拟合残差超限谐波: "
            + ",".join(
                str(value)
                for value in decay_result["residual_over_limit_harmonics"]
            )
        )

    features = {
        "note_id": note["note_id"],
        "audio_file": note["audio_file"],
        "start_sample": int(note["start_sample"]),
        "end_sample": int(note["end_sample"]),
        "pitch_hz": float(note["pitch_hz"]),
        "performer": note["performer"],
        "instrument": note["instrument"],
        "pair_id": note["pair_id"],
        "variant": note["variant"],
        "duration_s": duration_s,
        "onset": onset,
        "onset_slope_db_per_s": onset["energy_rise_slope_db_per_s"],
        "transient_centroid_ms": onset["transient_centroid_ms"],
        "rise_time_ms": onset["rise_time_ms"],
        "stable_segment": {
            "start_s": stable_start_s,
            "end_s": stable_end_s,
            "start_sample": stable_start_sample,
            "end_sample": stable_end_sample,
            "decay_start_s": decay_start_s,
            "decay_detection": decay_status,
        },
        "f0_hz": harmonic_result["estimated_f0_hz"],
        "harmonic_count": harmonic_result["tracked_harmonic_count"],
        "harmonic_energy_distribution": harmonic_result["harmonics"],
        "body_resonance_hz": harmonic_result["body_resonance_hz"],
        "bow_noise_hz": harmonic_result["bow_noise_hz"],
        "body_resonance_energy_ratio_db": harmonic_result[
            "body_resonance_energy_ratio_db"
        ],
        "bow_noise_ratio_db": harmonic_result["bow_noise_ratio_db"],
        "resonance_peak_hz": harmonic_result["resonance_peak_hz"],
        "resonance_peaks_hz": harmonic_result["resonance_peaks_hz"],
        "resonance_centroid_hz": harmonic_result["resonance_centroid_hz"],
        "resonance_strength_db": harmonic_result["resonance_strength_db"],
        "resonance_peak_band_energy_ratio_db": harmonic_result[
            "resonance_peak_band_energy_ratio_db"
        ],
        "decay_constants": decay_result,
        "median_decay_time_constant_s": decay_result[
            "median_decay_time_constant_s"
        ],
        "weighted_decay_time_constant_s": decay_result[
            "weighted_decay_time_constant_s"
        ],
        "mean_early_reflection_energy_ratio": decay_result[
            "mean_early_reflection_energy_ratio"
        ],
        "warnings": warnings,
    }
    return _sanitize(features)


def _sanitize(value: Any) -> Any:
    if isinstance(value, dict):
        return {str(key): _sanitize(item) for key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_sanitize(item) for item in value]
    if isinstance(value, (np.floating, float)):
        return _finite_or_none(float(value))
    if isinstance(value, (np.integer,)):
        return int(value)
    if isinstance(value, np.bool_):
        return bool(value)
    return value
