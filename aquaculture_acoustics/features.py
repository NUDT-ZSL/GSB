from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np


@dataclass
class FeatureSet:
    times: np.ndarray
    mel_power: np.ndarray
    log_mel: np.ndarray
    frame_energy_db: np.ndarray
    spectral_flatness: np.ndarray
    harmonic_energy: np.ndarray
    harmonic_ratio: np.ndarray
    f0_hz: np.ndarray
    stft: np.ndarray
    pad_length: int
    n_frames: int


def hz_to_mel(freq: np.ndarray | float) -> np.ndarray:
    return 2595.0 * np.log10(1.0 + np.asarray(freq, dtype=np.float64) / 700.0)


def mel_to_hz(mel: np.ndarray | float) -> np.ndarray:
    return 700.0 * (10.0 ** (np.asarray(mel, dtype=np.float64) / 2595.0) - 1.0)


def mel_filterbank(
    sample_rate: int,
    frame_length: int,
    n_mels: int,
    fmin_hz: float,
    fmax_hz: float,
) -> np.ndarray:
    n_freq = frame_length // 2 + 1
    fft_freqs = np.linspace(0.0, sample_rate / 2.0, n_freq)
    mel_points = np.linspace(
        float(hz_to_mel(fmin_hz)),
        float(hz_to_mel(fmax_hz)),
        n_mels + 2,
    )
    hz_points = mel_to_hz(mel_points)
    filters = np.zeros((n_mels, n_freq), dtype=np.float64)
    for index in range(n_mels):
        left, center, right = hz_points[index : index + 3]
        rising = (fft_freqs - left) / max(center - left, 1e-12)
        falling = (right - fft_freqs) / max(right - center, 1e-12)
        filters[index] = np.maximum(0.0, np.minimum(rising, falling))
    row_sums = filters.sum(axis=1, keepdims=True)
    return filters / np.maximum(row_sums, 1e-12)


def frame_audio(
    audio: np.ndarray,
    frame_length: int,
    hop_length: int,
) -> tuple[np.ndarray, int]:
    values = np.asarray(audio, dtype=np.float64).reshape(-1)
    if values.size == 0:
        values = np.zeros(frame_length, dtype=np.float64)
    if values.size < frame_length:
        values = np.pad(values, (0, frame_length - values.size))
    remaining = values.size - frame_length
    n_frames = 1 + int(math.ceil(max(0, remaining) / hop_length))
    needed = (n_frames - 1) * hop_length + frame_length
    pad_length = max(0, needed - values.size)
    padded = np.pad(values, (0, pad_length))
    shape = (n_frames, frame_length)
    strides = (padded.strides[0] * hop_length, padded.strides[0])
    frames = np.lib.stride_tricks.as_strided(
        padded, shape=shape, strides=strides, writeable=False
    )
    return frames, pad_length


def _harmonic_features(
    frames: np.ndarray,
    power_spectrum: np.ndarray,
    sample_rate: int,
    f0_min: float = 70.0,
    f0_max: float = 600.0,
) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    n_frames, frame_length = frames.shape
    n_freq = power_spectrum.shape[1]
    centered = frames - frames.mean(axis=1, keepdims=True)
    spectrum = np.fft.rfft(centered, axis=1)
    autocorr = np.fft.irfft(np.abs(spectrum) ** 2, n=frame_length, axis=1)
    min_lag = max(1, int(sample_rate / f0_max))
    max_lag = min(frame_length - 1, int(sample_rate / f0_min))
    harmonic_energy = np.zeros(n_frames, dtype=np.float64)
    harmonic_ratio = np.zeros(n_frames, dtype=np.float64)
    f0_hz = np.zeros(n_frames, dtype=np.float64)
    total_power = power_spectrum.sum(axis=1) + 1e-18
    frequencies = np.linspace(0.0, sample_rate / 2.0, n_freq)

    for index in range(n_frames):
        if max_lag <= min_lag:
            continue
        window = autocorr[index, min_lag : max_lag + 1]
        lag = int(np.argmax(window)) + min_lag
        f0 = sample_rate / float(lag)
        f0_hz[index] = f0
        if f0 <= 0.0:
            continue
        harmonic_bins: list[int] = []
        harmonic = 1
        while harmonic * f0 < sample_rate / 2.0 and harmonic <= 16:
            bin_index = int(round(harmonic * f0 / (sample_rate / frame_length)))
            if 0 <= bin_index < n_freq:
                harmonic_bins.append(bin_index)
            harmonic += 1
        if harmonic_bins:
            energy = float(np.sum(power_spectrum[index, harmonic_bins]))
            harmonic_energy[index] = energy
            harmonic_ratio[index] = energy / float(total_power[index])
    del frequencies
    return harmonic_energy, harmonic_ratio, f0_hz


def extract_features(
    audio: np.ndarray,
    sample_rate: int,
    frame_config: dict[str, Any],
) -> FeatureSet:
    frame_length = int(frame_config["frame_length"])
    hop_length = int(frame_config["hop_length"])
    n_mels = int(frame_config["n_mels"])
    frames, pad_length = frame_audio(audio, frame_length, hop_length)
    window = 0.5 - 0.5 * np.cos(
        2.0 * np.pi * np.arange(frame_length, dtype=np.float64) / frame_length
    )
    windowed = frames * window[None, :]
    stft = np.fft.rfft(windowed, n=frame_length, axis=1)
    power = np.abs(stft) ** 2
    filters = mel_filterbank(
        sample_rate,
        frame_length,
        n_mels,
        float(frame_config["fmin_hz"]),
        float(frame_config["fmax_hz"]),
    )
    mel_power = power @ filters.T
    floor = max(1e-14, float(mel_power.max()) * 1e-12)
    log_mel = np.log(mel_power + floor)
    frame_rms = np.sqrt(np.mean(frames * frames, axis=1) + 1e-20)
    frame_energy_db = 20.0 * np.log10(frame_rms + 1e-10)
    flatness_denominator = mel_power.mean(axis=1) + 1e-18
    spectral_flatness = np.exp(np.mean(np.log(mel_power + 1e-18), axis=1))
    spectral_flatness = spectral_flatness / flatness_denominator
    harmonic_energy, harmonic_ratio, f0_hz = _harmonic_features(
        frames, power, sample_rate
    )
    times = np.arange(frames.shape[0], dtype=np.float64) * hop_length / sample_rate
    return FeatureSet(
        times=times,
        mel_power=mel_power.T,
        log_mel=log_mel.T,
        frame_energy_db=frame_energy_db,
        spectral_flatness=spectral_flatness,
        harmonic_energy=harmonic_energy,
        harmonic_ratio=harmonic_ratio,
        f0_hz=f0_hz,
        stft=stft,
        pad_length=pad_length,
        n_frames=frames.shape[0],
    )


def expand_mel_mask_to_fft(
    mel_mask: np.ndarray,
    filters: np.ndarray,
) -> np.ndarray:
    """Expand a (n_mels, frames) soft mask to (n_freq, frames)."""
    weights = filters.T
    denominator = weights.sum(axis=1, keepdims=True)
    normalized = weights / np.maximum(denominator, 1e-12)
    expanded = normalized @ mel_mask
    valid = denominator[:, 0] > 1e-12
    expanded[~valid, :] = 0.0
    return np.clip(expanded, 0.0, 1.0)


def istft(
    stft: np.ndarray,
    frame_length: int,
    hop_length: int,
    output_length: int,
) -> np.ndarray:
    n_frames, n_freq = stft.shape
    length = (n_frames - 1) * hop_length + frame_length
    frames = np.fft.irfft(stft, n=frame_length, axis=1)
    window = 0.5 - 0.5 * np.cos(
        2.0 * np.pi * np.arange(frame_length, dtype=np.float64) / frame_length
    )
    output = np.zeros(length, dtype=np.float64)
    normalization = np.zeros(length, dtype=np.float64)
    window_square = window * window
    for index in range(n_frames):
        start = index * hop_length
        output[start : start + frame_length] += frames[index] * window
        normalization[start : start + frame_length] += window_square
    output = output / np.maximum(normalization, 1e-8)
    return output[:output_length]


def reconstruct_with_mask(
    stft: np.ndarray,
    mel_mask: np.ndarray,
    filters: np.ndarray,
    frame_length: int,
    hop_length: int,
    output_length: int,
) -> tuple[np.ndarray, np.ndarray]:
    fft_mask = expand_mel_mask_to_fft(mel_mask, filters)
    target = istft(
        stft * fft_mask.T,
        frame_length=frame_length,
        hop_length=hop_length,
        output_length=output_length,
    )
    interference = istft(
        stft * (1.0 - fft_mask.T),
        frame_length=frame_length,
        hop_length=hop_length,
        output_length=output_length,
    )
    return target, interference
