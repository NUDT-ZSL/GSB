from __future__ import annotations

import math
from typing import Any, Sequence

import numpy as np

from .geometry import independent_position_azimuth, pair_distance_m, solve_azimuth_grid
from .localization import bandlimit, event_analysis_band, gcc_phat_delay
from .util import angular_error_deg, clamp, normalize_angle_deg


def hilbert_envelope(signal: np.ndarray) -> np.ndarray:
    n = len(signal)
    spectrum = np.fft.rfft(signal)
    multiplier = np.zeros(len(spectrum), dtype=np.float64)
    multiplier[0] = 1.0
    multiplier[1:-1] = 2.0
    if n % 2 == 0:
        multiplier[-1] = 1.0
    analytic = np.fft.irfft(spectrum * multiplier, n=n)
    return np.abs(analytic)


def ordinary_xcorr_delay(
    signal_i: np.ndarray,
    signal_j: np.ndarray,
    sample_rate: int,
    max_lag_samples: int,
    envelope: bool = False,
) -> dict[str, float]:
    x = np.asarray(signal_i, dtype=np.float64)
    y = np.asarray(signal_j, dtype=np.float64)
    length = min(len(x), len(y))
    x, y = x[:length], y[:length]
    if envelope:
        x = hilbert_envelope(x)
        y = hilbert_envelope(y)
        smooth = max(1, int(round(0.003 * sample_rate)))
        kernel = np.ones(smooth, dtype=np.float64) / smooth
        x = np.convolve(x, kernel, mode="same")
        y = np.convolve(y, kernel, mode="same")
    x = x - np.mean(x)
    y = y - np.mean(y)
    nfft = 1
    while nfft < 2 * length:
        nfft *= 2
    cross = np.fft.irfft(np.fft.rfft(y, n=nfft) * np.conj(np.fft.rfft(x, n=nfft)), n=nfft)
    lags = np.arange(-int(max_lag_samples), int(max_lag_samples) + 1)
    indices = np.where(lags >= 0, lags, nfft + lags)
    values = cross[indices]
    peak_local = int(np.argmax(values))
    lag_integer = int(lags[peak_local])
    peak_value = float(values[peak_local])
    left = float(values[peak_local - 1]) if peak_local > 0 else peak_value
    right = float(values[peak_local + 1]) if peak_local < len(values) - 1 else peak_value
    denominator = left - 2.0 * peak_value + right
    parabolic = 0.5 * (left - right) / denominator if abs(denominator) > 1e-12 else 0.0
    lag_samples = lag_integer + clamp(parabolic, -1.0, 1.0)
    norm_product = float(np.linalg.norm(x) * np.linalg.norm(y) + 1e-12)
    normalized_peak = clamp(peak_value / norm_product, 0.0, 1.0)
    return {
        "tau_s": round(float(lag_samples / sample_rate), 8),
        "lag_samples": round(float(lag_samples), 4),
        "quality": round(normalized_peak, 4),
        "peak_normalized": round(normalized_peak, 4),
    }


def analysis_chunks(segment: np.ndarray, sample_rate: int) -> list[tuple[str, np.ndarray]]:
    chunks: list[tuple[str, np.ndarray]] = [("full", segment)]
    length = segment.shape[1]
    window_len = int(round(1.5 * sample_rate))
    if length > int(2.0 * sample_rate):
        if length <= window_len:
            window_len = length
        starts = np.linspace(0, max(0, length - window_len), 3, dtype=int)
        for index, start in enumerate(sorted(set(int(value) for value in starts))):
            chunks.append((f"window_{index}", segment[:, start:start + window_len]))
    return chunks


def _pair_observations(
    chunk: np.ndarray,
    method: str,
    sample_rate: int,
    mics: Sequence[dict[str, Any]],
    sound_speed: float,
) -> tuple[list[tuple[int, int, float, float]], list[dict[str, Any]], float]:
    observations: list[tuple[int, int, float, float]] = []
    records: list[dict[str, Any]] = []
    qualities: list[float] = []
    window = np.hanning(chunk.shape[1]) if method == "gcc_phat" else None
    for i in range(len(mics)):
        for j in range(i + 1, len(mics)):
            distance = pair_distance_m(mics[i], mics[j])
            max_lag = int(np.ceil((distance / sound_speed + 0.003) * sample_rate))
            if method == "gcc_phat":
                left = chunk[i] * window
                right = chunk[j] * window
                result = gcc_phat_delay(left, right, sample_rate, max_lag)
                quality = float(result["quality"])
                tau = float(result["tau_s"])
            elif method == "envelope_xcorr":
                result = ordinary_xcorr_delay(chunk[i], chunk[j], sample_rate, max_lag, envelope=True)
                quality = float(result["quality"])
                tau = float(result["tau_s"])
            else:
                raise ValueError(f"unknown localization method {method}")
            weight = max(0.15, quality)
            observations.append((i, j, tau, weight))
            qualities.append(quality)
            records.append({
                "pair": f"{mics[i]['id']}-{mics[j]['id']}",
                "mic_i": mics[i]["id"],
                "mic_j": mics[j]["id"],
                "distance_m": round(distance, 4),
                "method": method,
                "tau_ij_s": tau,
                "tau_ij_ms": round(tau * 1000.0, 4),
                "quality": round(quality, 4),
            })
    return observations, records, float(np.mean(qualities)) if qualities else 0.0


def localize_event_fused(
    event: dict[str, Any],
    audio: np.ndarray,
    sample_rate: int,
    mics: Sequence[dict[str, Any]],
    sound_speed: float = 343.0,
    array_heading_deg: float = 0.0,
) -> dict[str, Any]:
    start_sample = max(0, int(event.get("start_sample", int(round(event["start_s"] * sample_rate)))))
    end_sample = min(audio.shape[1], int(event.get("end_sample", int(round(event["end_s"] * sample_rate)))))
    segment = audio[:, start_sample:end_sample]
    if segment.shape[1] < int(0.05 * sample_rate):
        segment = audio[:, max(0, start_sample - int(0.02 * sample_rate)):min(audio.shape[1], end_sample + int(0.02 * sample_rate))]

    low_band, high_band = event_analysis_band(event)
    filtered = bandlimit(segment, sample_rate, low_band, high_band)
    candidates: list[dict[str, Any]] = []
    gcc_full_result: dict[str, Any] | None = None

    for chunk_name, chunk in analysis_chunks(filtered, sample_rate):
        for method in ("gcc_phat", "envelope_xcorr"):
            observations, pair_records, mean_quality = _pair_observations(
                chunk, method, sample_rate, mics, sound_speed
            )
            solver = solve_azimuth_grid(observations, mics, sound_speed)
            candidate = {
                "chunk": chunk_name,
                "method": method,
                "azimuth_deg": round(solver["azimuth_deg"], 3),
                "residual_rms_ms": round(solver["residual_rms_ms"], 4),
                "mean_quality": round(mean_quality, 4),
                "ambiguity_second_cost_ratio": round(solver["ambiguity_second_cost_ratio"], 4),
                "_observations": observations,
                "_pair_records": pair_records,
            }
            candidates.append(candidate)
            if chunk_name == "full" and method == "gcc_phat":
                gcc_full_result = candidate

    def rank(candidate: dict[str, Any]) -> tuple[float, float]:
        return (float(candidate["residual_rms_ms"]), -float(candidate["mean_quality"]))

    best_by_method: dict[str, dict[str, Any]] = {}
    for candidate in candidates:
        current = best_by_method.get(candidate["method"])
        if current is None or rank(candidate) < rank(current):
            best_by_method[candidate["method"]] = candidate

    preferred_methods = {
        "water": ["gcc_phat", "envelope_xcorr"],
        "alarm": ["envelope_xcorr", "gcc_phat"],
        "voice": ["envelope_xcorr", "gcc_phat"],
        "impact": ["envelope_xcorr", "gcc_phat"],
        "unknown": ["envelope_xcorr", "gcc_phat"],
    }.get(event["event_type"], ["envelope_xcorr", "gcc_phat"])
    best = best_by_method[preferred_methods[0]]
    if float(best["residual_rms_ms"]) > 1.8:
        alternatives = [best_by_method[method] for method in preferred_methods if method in best_by_method]
        best = min(alternatives, key=rank)
    observations = best["_observations"]
    independent = independent_position_azimuth(observations, mics, sound_speed)
    cross_diff = angular_error_deg(best["azimuth_deg"], independent["azimuth_deg"])
    residual_ms = float(best["residual_rms_ms"])
    gcc_quality = float(best["mean_quality"])
    residual_score = float(np.exp(-residual_ms / 0.75))
    valid_pairs = sum(1 for _, _, _, weight in observations if weight >= 0.22)
    coverage_score = min(1.0, valid_pairs / max(1, min(6, len(mics))))
    confidence = clamp(0.40 * gcc_quality + 0.40 * residual_score + 0.20 * coverage_score)
    low_confidence = bool(confidence < 0.58 or residual_ms > 1.4 or valid_pairs < 3 or cross_diff > 8.0)

    candidate_summary = [
        {
            "chunk": item["chunk"],
            "method": item["method"],
            "azimuth_deg": item["azimuth_deg"],
            "residual_rms_ms": item["residual_rms_ms"],
            "mean_quality": item["mean_quality"],
            "ambiguity_second_cost_ratio": item["ambiguity_second_cost_ratio"],
        }
        for item in candidates
    ]
    gcc_azimuth = gcc_full_result["azimuth_deg"] if gcc_full_result else None
    gcc_residual = gcc_full_result["residual_rms_ms"] if gcc_full_result else None

    return {
        "event_id": event["event_id"],
        "method": f"fused_{best['method']}_{best['chunk']}",
        "selected_method": best["method"],
        "selected_chunk": best["chunk"],
        "array_heading_deg": round(float(array_heading_deg), 3),
        "global_azimuth_deg": round(normalize_angle_deg(best["azimuth_deg"] + float(array_heading_deg)), 3),
        "band_low_hz": round(low_band, 1),
        "band_high_hz": round(high_band, 1),
        "solver_azimuth_deg": best["azimuth_deg"],
        "gcc_phat_azimuth_deg": gcc_azimuth,
        "gcc_phat_residual_rms_ms": gcc_residual,
        "independent_azimuth_deg": round(independent["azimuth_deg"], 3),
        "independent_source_x_m": round(independent["source_x_m"], 3),
        "independent_source_y_m": round(independent["source_y_m"], 3),
        "geometry_cross_check_diff_deg": round(cross_diff, 3),
        "geometry_cross_check_ok": bool(cross_diff <= 8.0),
        "azimuth_confidence": round(confidence, 4),
        "low_confidence": low_confidence,
        "tdoa_residual_rms_ms": round(residual_ms, 4),
        "gcc_quality": round(gcc_quality, 4),
        "valid_pairs": int(valid_pairs),
        "pair_count": len(mics) * (len(mics) - 1) // 2,
        "ambiguity_second_cost_ratio": best["ambiguity_second_cost_ratio"],
        "candidates": candidate_summary,
        "tdoa_pairs": best["_pair_records"],
    }


def localize_events_fused(
    events: list[dict[str, Any]],
    audio: np.ndarray,
    sample_rate: int,
    mics: Sequence[dict[str, Any]],
    sound_speed: float = 343.0,
    array_heading_deg: float = 0.0,
) -> list[dict[str, Any]]:
    return [
        localize_event_fused(event, audio, sample_rate, mics, sound_speed, array_heading_deg)
        for event in events
    ]
