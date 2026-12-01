from __future__ import annotations

from typing import Any, Sequence

import numpy as np

from .geometry import independent_position_azimuth, pair_distance_m, solve_azimuth_grid
from .util import angular_error_deg, clamp, normalize_angle_deg


def bandlimit(audio: np.ndarray, sample_rate: int, low_hz: float, high_hz: float) -> np.ndarray:
    array = np.asarray(audio, dtype=np.float64)
    n = array.shape[-1]
    spectrum = np.fft.rfft(array, n=n, axis=-1)
    freqs = np.fft.rfftfreq(n, d=1.0 / sample_rate)
    mask = ((freqs >= max(1.0, low_hz)) & (freqs <= min(sample_rate / 2.0 - 1.0, high_hz))).astype(np.float64)
    edge = max(1, int(round(0.04 * sample_rate)))
    if n > 2 * edge:
        ramp = np.linspace(0.0, 1.0, edge)
        for start, end in [(0, min(edge, len(mask))), (max(0, len(mask) - edge), len(mask))]:
            if start < end:
                mask[start:end] *= ramp[: end - start] if start == 0 else ramp[::-1][: end - start]
    return np.fft.irfft(spectrum * mask, n=n, axis=-1)


def event_analysis_band(event: dict[str, Any]) -> tuple[float, float]:
    event_type = event["event_type"]
    peak_freq = float(event.get("peak_frequency_hz", 1000.0))
    peak_low = float(event.get("peak_band_low_hz", 500.0))
    peak_high = float(event.get("peak_band_high_hz", 4000.0))
    if event_type == "alarm":
        return max(120.0, peak_freq * 0.78), min(7800.0, peak_freq * 1.28)
    if event_type == "voice":
        return 220.0, 3600.0
    if event_type == "impact":
        return 35.0, 650.0
    if event_type == "water":
        low = max(500.0, min(1800.0, peak_low * 0.60))
        high = min(7900.0, max(4200.0, peak_high * 1.10))
        return low, high
    if event_type == "unknown":
        return max(30.0, peak_low * 0.5), min(7900.0, max(1800.0, peak_high * 3.0))
    return max(40.0, peak_low * 0.8), min(7900.0, max(peak_high * 1.15, peak_low + 200.0))


def gcc_phat_delay(
    signal_i: np.ndarray,
    signal_j: np.ndarray,
    sample_rate: int,
    max_lag_samples: int,
) -> dict[str, float]:
    """Estimate ``tau_ij = t_j - t_i`` with GCC-PHAT.

    Using ``G = FFT(j) * conj(FFT(i))`` places a delayed copy of ``i`` in ``j``
    at the positive lag corresponding to ``t_j - t_i``.
    """
    length = min(len(signal_i), len(signal_j))
    signal_i = np.asarray(signal_i[:length], dtype=np.float64)
    signal_j = np.asarray(signal_j[:length], dtype=np.float64)
    signal_i = signal_i - np.mean(signal_i)
    signal_j = signal_j - np.mean(signal_j)
    nfft = 1
    while nfft < 2 * length:
        nfft *= 2

    spectrum_i = np.fft.rfft(signal_i, n=nfft)
    spectrum_j = np.fft.rfft(signal_j, n=nfft)
    cross = spectrum_j * np.conj(spectrum_i)
    cross /= np.abs(cross) + 1e-10
    gcc = np.fft.irfft(cross, n=nfft)

    lags = np.arange(-int(max_lag_samples), int(max_lag_samples) + 1)
    indices = np.where(lags >= 0, lags, nfft + lags)
    values = gcc[indices]
    peak_local = int(np.argmax(values))
    lag_integer = int(lags[peak_local])
    peak_value = float(values[peak_local])

    left_value = float(values[peak_local - 1]) if peak_local > 0 else peak_value
    right_value = float(values[peak_local + 1]) if peak_local < len(values) - 1 else peak_value
    denominator = left_value - 2.0 * peak_value + right_value
    parabolic = 0.5 * (left_value - right_value) / denominator if abs(denominator) > 1e-12 else 0.0
    parabolic = clamp(parabolic, -1.0, 1.0)
    lag_samples = lag_integer + parabolic
    median_abs = float(np.median(np.abs(values))) + 1e-12
    quality = clamp((peak_value - 0.12) / 0.55)
    peak_snr = peak_value / (float(np.std(values)) + 1e-12)
    return {
        "lag_samples": round(float(lag_samples), 4),
        "lag_integer_samples": lag_integer,
        "tau_s": round(float(lag_samples / sample_rate), 8),
        "peak_value": round(peak_value, 6),
        "peak_snr": round(float(peak_snr), 3),
        "quality": round(float(quality), 4),
        "gcc_peak_to_median": round(peak_value / median_abs, 3),
    }


def _analysis_windows(segment: np.ndarray, sample_rate: int) -> list[np.ndarray]:
    length = segment.shape[1]
    window_len = int(round(0.75 * sample_rate))
    hop_len = int(round(0.30 * sample_rate))
    if length <= window_len:
        return [segment]
    starts = list(range(0, length - window_len + 1, hop_len))
    last_start = length - window_len
    if not starts or starts[-1] != last_start:
        starts.append(last_start)
    if len(starts) > 4:
        chosen = np.linspace(0, len(starts) - 1, 4)
        starts = sorted({int(round(value)) for value in chosen})
    window = np.hanning(window_len)
    return [segment[:, start:start + window_len] * window[None, :] for start in starts]


def _weighted_median(values: list[float], weights: list[float]) -> float:
    pairs = sorted(zip(values, weights), key=lambda item: item[0])
    total = sum(max(0.0, w) for _, w in pairs)
    if total <= 0:
        return float(np.median(values))
    cumulative = 0.0
    for value, weight in pairs:
        cumulative += max(0.0, weight)
        if cumulative >= 0.5 * total:
            return float(value)
    return float(pairs[-1][0])


def localize_event(
    event: dict[str, Any],
    audio: np.ndarray,
    sample_rate: int,
    mics: Sequence[dict[str, Any]],
    sound_speed: float = 343.0,
) -> dict[str, Any]:
    start_sample = max(0, int(event.get("start_sample", int(round(event["start_s"] * sample_rate)))))
    end_sample = min(audio.shape[1], int(event.get("end_sample", int(round(event["end_s"] * sample_rate)))))
    segment = audio[:, start_sample:end_sample]
    if segment.shape[1] < int(0.05 * sample_rate):
        segment = audio[:, max(0, start_sample - int(0.02 * sample_rate)):min(audio.shape[1], end_sample + int(0.02 * sample_rate))]

    low_band, high_band = event_analysis_band(event)
    filtered = bandlimit(segment, sample_rate, low_band, high_band)
    windows = _analysis_windows(filtered, sample_rate)

    pair_results: list[dict[str, Any]] = []
    observations: list[tuple[int, int, float, float]] = []
    pair_count = 0
    valid_pairs = 0
    qualities: list[float] = []

    for i in range(len(mics)):
        for j in range(i + 1, len(mics)):
            distance = pair_distance_m(mics[i], mics[j])
            max_lag = int(np.ceil((distance / sound_speed + 0.003) * sample_rate))
            estimates: list[float] = []
            weights: list[float] = []
            pair_quality_values: list[float] = []
            pair_snr: list[float] = []
            for window in windows:
                if window.shape[1] < 16:
                    continue
                result = gcc_phat_delay(window[i], window[j], sample_rate, max_lag)
                estimates.append(result["tau_s"])
                weights.append(max(0.05, result["quality"]))
                pair_quality_values.append(result["quality"])
                pair_snr.append(result["peak_snr"])
            if not estimates:
                continue
            tau = _weighted_median(estimates, weights)
            quality = float(np.mean(pair_quality_values))
            pair_count += 1
            if quality >= 0.22:
                valid_pairs += 1
            qualities.append(quality)
            pair_record = {
                "pair": f"{mics[i]['id']}-{mics[j]['id']}",
                "mic_i": mics[i]["id"],
                "mic_j": mics[j]["id"],
                "distance_m": round(distance, 4),
                "tau_ij_s": round(tau, 8),
                "tau_ij_ms": round(tau * 1000.0, 4),
                "gcc_quality": round(quality, 4),
                "peak_snr": round(float(np.mean(pair_snr)), 3),
                "window_estimates_ms": [round(value * 1000.0, 4) for value in estimates],
            }
            pair_results.append(pair_record)
            observations.append((i, j, tau, max(0.15, quality)))

    solver = solve_azimuth_grid(observations, mics, sound_speed)
    independent = independent_position_azimuth(observations, mics, sound_speed)
    cross_diff = angular_error_deg(solver["azimuth_deg"], independent["azimuth_deg"])
    gcc_quality = float(np.mean(qualities)) if qualities else 0.0
    residual_ms = float(solver["residual_rms_ms"])
    residual_score = float(np.exp(-residual_ms / 0.75))
    coverage_score = min(1.0, valid_pairs / max(1, min(6, pair_count)))
    confidence = clamp(0.45 * gcc_quality + 0.35 * residual_score + 0.20 * coverage_score)
    low_confidence = bool(confidence < 0.58 or residual_ms > 1.1 or valid_pairs < 3 or cross_diff > 8.0)

    return {
        "event_id": event["event_id"],
        "method": "gcc_phat_bandlimited_weighted_tdoa_grid",
        "band_low_hz": round(low_band, 1),
        "band_high_hz": round(high_band, 1),
        "solver_azimuth_deg": round(solver["azimuth_deg"], 3),
        "independent_azimuth_deg": round(independent["azimuth_deg"], 3),
        "independent_source_x_m": round(independent["source_x_m"], 3),
        "independent_source_y_m": round(independent["source_y_m"], 3),
        "geometry_cross_check_diff_deg": round(cross_diff, 3),
        "geometry_cross_check_ok": bool(cross_diff <= 8.0),
        "azimuth_confidence": round(confidence, 4),
        "low_confidence": low_confidence,
        "tdoa_residual_rms_ms": round(residual_ms, 4),
        "gcc_quality": round(gcc_quality, 4),
        "valid_pairs": valid_pairs,
        "pair_count": pair_count,
        "ambiguity_second_cost_ratio": round(solver["ambiguity_second_cost_ratio"], 4),
        "tdoa_pairs": pair_results,
    }


def localize_events(events: list[dict[str, Any]], audio: np.ndarray, sample_rate: int,
                    mics: Sequence[dict[str, Any]], sound_speed: float = 343.0) -> list[dict[str, Any]]:
    return [localize_event(event, audio, sample_rate, mics, sound_speed) for event in events]
