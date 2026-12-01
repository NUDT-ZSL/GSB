from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np


DEFAULT_BAND_EDGES_HZ = [20.0, 120.0, 250.0, 500.0, 1000.0, 2000.0, 4000.0, 7000.0, 8000.0]
DEFAULT_BAND_NAMES = [
    "20-120Hz",
    "120-250Hz",
    "250-500Hz",
    "500-1kHz",
    "1k-2kHz",
    "2k-4kHz",
    "4k-7kHz",
    "7k-8kHz",
]


@dataclass
class FrameFeatures:
    sample_rate: int
    frame_len: int
    hop_len: int
    frame_starts_s: np.ndarray
    frame_centers_s: np.ndarray
    band_edges_hz: list[float]
    band_names: list[str]
    rms: np.ndarray
    rms_db: np.ndarray
    flatness: np.ndarray
    zcr: np.ndarray
    centroid_hz: np.ndarray
    peak_frequency_hz: np.ndarray
    peak_concentration: np.ndarray
    narrow_ratio: np.ndarray
    harmonicity: np.ndarray
    spectral_flux: np.ndarray
    band_ratio: np.ndarray
    band_energy_db: np.ndarray
    channel_rms_db: np.ndarray

    def to_row(self, index: int, scores: dict[str, np.ndarray] | None = None) -> dict[str, Any]:
        row: dict[str, Any] = {
            "frame_index": index,
            "frame_start_s": round(float(self.frame_starts_s[index]), 6),
            "frame_center_s": round(float(self.frame_centers_s[index]), 6),
            "rms_db": round(float(self.rms_db[index]), 3),
            "spectral_flatness": round(float(self.flatness[index]), 5),
            "zero_crossing_rate": round(float(self.zcr[index]), 5),
            "spectral_centroid_hz": round(float(self.centroid_hz[index]), 2),
            "peak_frequency_hz": round(float(self.peak_frequency_hz[index]), 2),
            "peak_concentration": round(float(self.peak_concentration[index]), 5),
            "narrow_band_ratio": round(float(self.narrow_ratio[index]), 5),
            "harmonicity": round(float(self.harmonicity[index]), 5),
            "spectral_flux": round(float(self.spectral_flux[index]), 8),
        }
        for band_index, name in enumerate(self.band_names):
            row[f"band_ratio_{name}"] = round(float(self.band_ratio[index, band_index]), 5)
            row[f"band_db_{name}"] = round(float(self.band_energy_db[index, band_index]), 3)
        if scores:
            for name, values in scores.items():
                row[f"score_{name}"] = round(float(values[index]), 5)
        return row

    def csv_fieldnames(self, score_names: list[str] | None = None) -> list[str]:
        fields = [
            "frame_index", "frame_start_s", "frame_center_s", "rms_db",
            "spectral_flatness", "zero_crossing_rate", "spectral_centroid_hz",
            "peak_frequency_hz", "peak_concentration", "narrow_band_ratio",
            "harmonicity", "spectral_flux",
        ]
        for name in self.band_names:
            fields.append(f"band_ratio_{name}")
            fields.append(f"band_db_{name}")
        for name in score_names or []:
            fields.append(f"score_{name}")
        return fields


def _autocorr_harmonicity(windowed: np.ndarray, sample_rate: int) -> np.ndarray:
    frame_count = windowed.shape[0]
    n = windowed.shape[1]
    fft_size = 1
    while fft_size < 2 * n:
        fft_size *= 2
    spectrum = np.fft.rfft(windowed, n=fft_size, axis=1)
    autocorr = np.fft.irfft(np.abs(spectrum) ** 2, n=fft_size, axis=1)[:, :n]
    zero = autocorr[:, 0:1] + 1e-12
    normalized = autocorr / zero
    lag_min = max(2, int(round(sample_rate / 400.0)))
    lag_max = min(n - 1, int(round(sample_rate / 70.0)))
    if lag_max <= lag_min:
        lag_max = min(n - 1, lag_min + 1)
    return np.max(normalized[:, lag_min:lag_max + 1], axis=1)


def compute_frame_features(
    audio: np.ndarray,
    sample_rate: int,
    frame_ms: float = 30.0,
    hop_ms: float = 10.0,
    band_edges_hz: list[float] | None = None,
) -> FrameFeatures:
    if audio.ndim == 1:
        audio = audio[None, :]
    band_edges = band_edges_hz or DEFAULT_BAND_EDGES_HZ
    band_names = DEFAULT_BAND_NAMES[: len(band_edges) - 1]
    frame_len = max(16, int(round(sample_rate * frame_ms / 1000.0)))
    hop_len = max(1, int(round(sample_rate * hop_ms / 1000.0)))
    channel_count, total_samples = audio.shape
    if total_samples < frame_len:
        raise ValueError("录音长度小于一帧，无法分帧")
    starts = np.arange(0, total_samples - frame_len + 1, hop_len, dtype=np.int64)
    frame_starts_s = starts / sample_rate
    frame_centers_s = (starts + frame_len / 2.0) / sample_rate
    frame_count = len(starts)
    window = np.hanning(frame_len)

    rms_channels = np.zeros((frame_count, channel_count))
    flatness_channels = np.zeros((frame_count, channel_count))
    zcr_channels = np.zeros((frame_count, channel_count))
    centroid_channels = np.zeros((frame_count, channel_count))
    peak_channels = np.zeros((frame_count, channel_count))
    concentration_channels = np.zeros((frame_count, channel_count))
    narrow_channels = np.zeros((frame_count, channel_count))
    harmonic_channels = np.zeros((frame_count, channel_count))
    flux_channels = np.zeros((frame_count, channel_count))
    band_energy_channels = np.zeros((frame_count, channel_count, len(band_names)))

    freqs = np.fft.rfftfreq(frame_len, d=1.0 / sample_rate)
    band_masks = []
    for low, high in zip(band_edges[:-1], band_edges[1:]):
        band_masks.append((freqs >= low) & (freqs < high))
    analysis_mask = (freqs >= max(20.0, band_edges[0])) & (freqs <= min(sample_rate / 2.0, band_edges[-1]))

    for channel in range(channel_count):
        frames = np.lib.stride_tricks.sliding_window_view(audio[channel], frame_len)[starts]
        windowed = frames * window[None, :]
        rms_channels[:, channel] = np.sqrt(np.mean(frames ** 2, axis=1))
        spectrum = np.fft.rfft(windowed, axis=1)
        power = np.abs(spectrum) ** 2
        analysis_power = power[:, analysis_mask]
        total_power = np.sum(analysis_power, axis=1) + 1e-18

        log_power = np.log(analysis_power + 1e-12)
        geometric_mean = np.exp(np.mean(log_power, axis=1))
        arithmetic_mean = np.mean(analysis_power, axis=1) + 1e-12
        flatness_channels[:, channel] = np.clip(geometric_mean / arithmetic_mean, 0.0, 1.0)

        signs = np.sign(frames)
        zcr_channels[:, channel] = np.mean(signs[:, 1:] != signs[:, :-1], axis=1)

        centroid_channels[:, channel] = np.sum(freqs[analysis_mask][None, :] * analysis_power, axis=1) / total_power
        peak_index = np.argmax(power[:, analysis_mask], axis=1)
        analysis_freqs = freqs[analysis_mask]
        peak_channels[:, channel] = analysis_freqs[peak_index]
        concentration_channels[:, channel] = np.max(analysis_power, axis=1) / total_power

        for frame_index, peak_freq in enumerate(peak_channels[:, channel]):
            width = max(80.0, 0.10 * peak_freq)
            narrow_mask = np.abs(freqs - peak_freq) <= width
            narrow_channels[frame_index, channel] = np.sum(power[frame_index, narrow_mask]) / (np.sum(power[frame_index]) + 1e-18)

        harmonic_channels[:, channel] = _autocorr_harmonicity(windowed, sample_rate)
        flux_channels[:, channel] = np.mean(np.maximum(np.diff(power, axis=0, prepend=power[:1]), 0.0), axis=1)

        for band_index, mask in enumerate(band_masks):
            band_energy_channels[:, channel, band_index] = np.sum(power[:, mask], axis=1)

    band_energy = np.median(band_energy_channels, axis=1)
    band_total = np.sum(band_energy, axis=1, keepdims=True) + 1e-18
    band_ratio = band_energy / band_total
    band_energy_db = 10.0 * np.log10(band_energy + 1e-12)
    rms = np.median(rms_channels, axis=1)
    rms_db = 20.0 * np.log10(rms + 1e-12)

    return FrameFeatures(
        sample_rate=sample_rate,
        frame_len=frame_len,
        hop_len=hop_len,
        frame_starts_s=frame_starts_s,
        frame_centers_s=frame_centers_s,
        band_edges_hz=band_edges,
        band_names=band_names,
        rms=rms,
        rms_db=rms_db,
        flatness=np.median(flatness_channels, axis=1),
        zcr=np.median(zcr_channels, axis=1),
        centroid_hz=np.median(centroid_channels, axis=1),
        peak_frequency_hz=np.median(peak_channels, axis=1),
        peak_concentration=np.median(concentration_channels, axis=1),
        narrow_ratio=np.median(narrow_channels, axis=1),
        harmonicity=np.median(harmonic_channels, axis=1),
        spectral_flux=np.median(flux_channels, axis=1),
        band_ratio=band_ratio,
        band_energy_db=band_energy_db,
        channel_rms_db=20.0 * np.log10(rms_channels + 1e-12),
    )


def rolling_median(values: np.ndarray, window: int = 7) -> np.ndarray:
    if window <= 1:
        return values.copy()
    half = window // 2
    padded = np.pad(values, (half, half), mode="edge")
    result = np.empty_like(values, dtype=np.float64)
    for index in range(len(values)):
        result[index] = np.median(padded[index:index + window])
    return result


def rolling_std(values: np.ndarray, window: int = 7) -> np.ndarray:
    if window <= 1:
        return np.zeros_like(values, dtype=np.float64)
    half = window // 2
    padded = np.pad(values, (half, half), mode="edge")
    result = np.empty_like(values, dtype=np.float64)
    for index in range(len(values)):
        result[index] = float(np.std(padded[index:index + window]))
    return result
