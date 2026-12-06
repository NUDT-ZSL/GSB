from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .utils import median_filter_1d, moving_average


@dataclass
class FrameFeatures:
    station_id: str
    sample_rate: int
    frame_length: int
    hop_length: int
    times_s: np.ndarray
    centroid_hz: np.ndarray
    low_energy: np.ndarray
    mid_energy: np.ndarray
    high_energy: np.ndarray
    low_fraction: np.ndarray
    mid_fraction: np.ndarray
    high_fraction: np.ndarray
    hf_lf_ratio: np.ndarray
    rms_db: np.ndarray
    power: np.ndarray | None = None
    frequencies_hz: np.ndarray | None = None
    stable_categories: np.ndarray | None = None

    @property
    def n_frames(self) -> int:
        return int(self.times_s.shape[0])


def frame_time_axis(n_samples: int, sample_rate: int, frame_length: int, hop_length: int) -> np.ndarray:
    n_frames = max(1, 1 + (max(0, n_samples - frame_length) // hop_length))
    starts = np.arange(n_frames, dtype=float) * hop_length
    return (starts + frame_length / 2.0) / float(sample_rate)


def compute_frame_features(signal: np.ndarray, station_id: str, config: dict[str, Any]) -> FrameFeatures:
    audio = np.asarray(signal, dtype=np.float64)
    if audio.ndim != 1:
        audio = audio.mean(axis=1)
    sample_rate = int(config["sample_rate"])
    frame_cfg = config["frame"]
    frame_length = int(frame_cfg["frame_length"])
    hop_length = int(frame_cfg["hop_length"])
    if frame_length <= 0 or hop_length <= 0 or hop_length > frame_length:
        raise ValueError("frame_length/hop_length must be positive and hop <= frame")

    n_samples = audio.shape[0]
    n_frames = max(1, 1 + (max(0, n_samples - frame_length) // hop_length))
    if n_samples < frame_length:
        padded = np.zeros(frame_length, dtype=audio.dtype)
        padded[:n_samples] = audio
        audio_for_frames = padded
        starts = np.zeros(n_frames, dtype=int)
    else:
        audio_for_frames = audio
        starts = np.arange(n_frames, dtype=int) * hop_length

    indices = starts[:, None] + np.arange(frame_length)[None, :]
    window = np.hanning(frame_length).astype(np.float64)
    frames = audio_for_frames[indices] * window[None, :]
    spectrum = np.fft.rfft(frames, n=frame_length, axis=1)
    power = np.abs(spectrum) ** 2
    frequencies = np.fft.rfftfreq(frame_length, d=1.0 / sample_rate)

    total_energy = power.sum(axis=1) + 1e-12
    centroid = (power * frequencies[None, :]).sum(axis=1) / total_energy

    bands = config.get("bands_hz", {})
    low_max = float(bands.get("low_max", 250.0))
    mid_max = float(bands.get("mid_max", 1800.0))
    low_mask = frequencies <= low_max
    mid_mask = (frequencies > low_max) & (frequencies <= mid_max)
    high_mask = frequencies > mid_max

    low_energy = power[:, low_mask].sum(axis=1)
    mid_energy = power[:, mid_mask].sum(axis=1)
    high_energy = power[:, high_mask].sum(axis=1)
    total_band = low_energy + mid_energy + high_energy + 1e-12
    low_fraction = low_energy / total_band
    mid_fraction = mid_energy / total_band
    high_fraction = high_energy / total_band
    hf_lf_ratio = high_energy / (low_energy + 1e-12)

    rms = np.sqrt(np.mean(frames**2, axis=1))
    rms_db = 20.0 * np.log10(rms + 1e-12)
    times_s = (starts + frame_length / 2.0) / float(sample_rate)

    return FrameFeatures(
        station_id=station_id,
        sample_rate=sample_rate,
        frame_length=frame_length,
        hop_length=hop_length,
        times_s=times_s,
        centroid_hz=centroid,
        low_energy=low_energy,
        mid_energy=mid_energy,
        high_energy=high_energy,
        low_fraction=low_fraction,
        mid_fraction=mid_fraction,
        high_fraction=high_fraction,
        hf_lf_ratio=hf_lf_ratio,
        rms_db=rms_db,
        power=power,
        frequencies_hz=frequencies,
    )


def smoothed_rhythm_signal(features: FrameFeatures, window_frames: int = 5) -> np.ndarray:
    ratio = np.log1p(np.maximum(features.hf_lf_ratio, 0.0))
    ratio_smooth = moving_average(ratio, window_frames)
    trend = moving_average(ratio_smooth, max(11, window_frames * 3))
    return ratio_smooth - trend


def feature_row(
    features: FrameFeatures,
    index: int,
    raw_code: str,
    stable_code: str,
    centroid_smoothed_hz: float,
) -> dict[str, float | int | str]:
    return {
        "station_id": features.station_id,
        "frame_index": int(index),
        "time_s": round(float(features.times_s[index]), 6),
        "centroid_hz": round(float(features.centroid_hz[index]), 3),
        "centroid_smoothed_hz": round(float(centroid_smoothed_hz), 3),
        "low_fraction": round(float(features.low_fraction[index]), 6),
        "mid_fraction": round(float(features.mid_fraction[index]), 6),
        "high_fraction": round(float(features.high_fraction[index]), 6),
        "hf_lf_ratio": round(float(features.hf_lf_ratio[index]), 6),
        "rms_db": round(float(features.rms_db[index]), 3),
        "raw_category": raw_code,
        "stable_category": stable_code,
    }
