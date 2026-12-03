"""Frame-level acoustic features used by both detectors."""

from __future__ import annotations

import numpy as np

EPS = 1e-12


def frame_signal(audio: np.ndarray, frame_length: int, hop_length: int) -> tuple[np.ndarray, np.ndarray]:
    if frame_length <= 0 or hop_length <= 0:
        raise ValueError("frame_length and hop_length must be positive")
    if frame_length > len(audio):
        return np.empty((0, frame_length), dtype=np.float64), np.empty(0, dtype=np.int64)
    starts = np.arange(0, len(audio) - frame_length + 1, hop_length, dtype=np.int64)
    if len(starts) == 0:
        starts = np.array([0], dtype=np.int64)
    index = starts[:, None] + np.arange(frame_length, dtype=np.int64)[None, :]
    return audio[index], starts


def _autocorrelation_peak(frame: np.ndarray, sample_rate: int) -> float:
    centered = frame - np.mean(frame)
    energy = float(np.dot(centered, centered))
    if energy <= EPS:
        return 0.0
    n = len(centered)
    spectrum = np.fft.rfft(centered, n=2 * n)
    acf = np.fft.irfft(np.abs(spectrum) ** 2, n=2 * n)[:n]
    acf = acf / (acf[0] + EPS)
    minimum_lag = max(2, int(sample_rate / 2_500.0))
    maximum_lag = min(n - 1, int(sample_rate / 55.0))
    if maximum_lag <= minimum_lag:
        return 0.0
    return float(np.clip(np.max(acf[minimum_lag : maximum_lag + 1]), 0.0, 1.0))


def compute_frame_features(
    audio: np.ndarray, sample_rate: int, frame_length: int, hop_length: int
) -> dict:
    frames, starts = frame_signal(np.asarray(audio, dtype=np.float64), frame_length, hop_length)
    frame_count = len(frames)
    if frame_count == 0:
        empty = np.empty(0, dtype=np.float64)
        return {
            "starts": starts,
            "energy_db": empty,
            "flatness": empty,
            "harmonicity": empty,
            "spectral_peakiness_db": empty,
            "centroid_hz": empty,
            "band_profile": np.empty((0, 4), dtype=np.float64),
            "band_energy_db": np.empty((0, 4), dtype=np.float64),
        }

    window = np.hanning(frame_length)
    windowed = frames * window[None, :]
    power = np.abs(np.fft.rfft(windowed, axis=1)) ** 2
    power[:, 0] *= 0.5
    if frame_length % 2 == 0:
        power[:, -1] *= 0.5

    rms = np.sqrt(np.mean(frames ** 2, axis=1) + EPS)
    energy_db = 20.0 * np.log10(rms + EPS)

    positive = np.maximum(power[:, 1:], EPS)
    geometric = np.exp(np.mean(np.log(positive), axis=1))
    arithmetic = np.mean(positive, axis=1)
    flatness = np.clip(geometric / (arithmetic + EPS), 0.0, 1.0)

    median_power = np.median(positive, axis=1)
    peak_power = np.max(positive, axis=1)
    spectral_peakiness_db = 10.0 * np.log10((peak_power + EPS) / (median_power + EPS))
    spectral_concentration = np.clip((spectral_peakiness_db - 3.0) / 24.0, 0.0, 1.0)
    acf_peak = np.array(
        [_autocorrelation_peak(frame, sample_rate) for frame in windowed], dtype=np.float64
    )
    harmonicity = np.clip(0.56 * spectral_concentration + 0.44 * acf_peak, 0.0, 1.0)

    frequencies = np.fft.rfftfreq(frame_length, d=1.0 / sample_rate)
    nyquist = sample_rate / 2.0
    band_edges = np.array([0.0, 250.0, 800.0, 2_000.0, nyquist], dtype=np.float64)
    if band_edges[-1] <= band_edges[-2]:
        band_edges[-1] = band_edges[-2] + 1.0
    band_linear = np.zeros((frame_count, 4), dtype=np.float64)
    band_energy_db = np.full((frame_count, 4), -120.0, dtype=np.float64)
    for band in range(4):
        mask = (frequencies >= band_edges[band]) & (frequencies < band_edges[band + 1])
        if not np.any(mask):
            continue
        value = np.sum(power[:, mask], axis=1)
        band_linear[:, band] = value
        band_energy_db[:, band] = 10.0 * np.log10(value + EPS) - 10.0 * np.log10(
            max(frame_length, 1)
        )
    band_profile = band_linear / np.maximum(
        np.sum(band_linear, axis=1, keepdims=True), EPS
    )

    centroid_hz = np.sum(power * frequencies[None, :], axis=1) / (
        np.sum(power, axis=1) + EPS
    )
    return {
        "starts": starts,
        "energy_db": energy_db,
        "flatness": flatness,
        "harmonicity": harmonicity,
        "spectral_peakiness_db": spectral_peakiness_db,
        "centroid_hz": centroid_hz,
        "band_profile": band_profile,
        "band_energy_db": band_energy_db,
    }
