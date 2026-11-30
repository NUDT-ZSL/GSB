from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Iterable

import numpy as np

from .config import FeatureConfig
from .vad import frame_signal


@dataclass
class SegmentCepstra:
    segment_id: str
    channel: str
    cepstra: np.ndarray
    cepstral_mean: np.ndarray


@dataclass
class EmbeddingResult:
    embedding: np.ndarray
    cepstral_mean: np.ndarray
    used_global_channel_mean: bool
    channel_mean_frames: int
    frame_count: int


def extract_raw_mfcc(
    samples: np.ndarray,
    sample_rate: int,
    active_mask: np.ndarray,
    config: FeatureConfig,
) -> np.ndarray:
    if config.n_mfcc <= 0 or config.n_mfcc > config.n_mels:
        raise ValueError("n_mfcc must be in [1, n_mels]")
    if samples.size == 0:
        return np.zeros((0, config.n_mfcc), dtype=np.float64)

    emphasized = np.empty_like(samples)
    emphasized[0] = samples[0]
    emphasized[1:] = samples[1:] - config.pre_emphasis * samples[:-1]
    frames = frame_signal(emphasized, sample_rate, config)
    usable = min(frames.shape[0], active_mask.size)
    if usable == 0:
        return np.zeros((0, config.n_mfcc), dtype=np.float64)
    active_frames = frames[:usable][active_mask[:usable]]
    if active_frames.shape[0] == 0:
        return np.zeros((0, config.n_mfcc), dtype=np.float64)

    window = np.hamming(active_frames.shape[1])
    n_fft = 1 << int(np.ceil(np.log2(max(2, active_frames.shape[1]))))
    spectrum = np.fft.rfft(active_frames * window, n=n_fft, axis=1)
    power = np.square(np.abs(spectrum)) / max(1.0, float(n_fft))
    filters = _mel_filterbank(
        sample_rate,
        n_fft,
        config.n_mels,
        float(sample_rate) / 2.0,
    )
    mel_energy = power @ filters.T
    log_mel = np.log(np.maximum(mel_energy, 1e-12))
    dct = _dct_matrix(config.n_mels, config.n_mfcc)
    return log_mel @ dct.T


def normalize_and_embed(
    segments: Iterable[SegmentCepstra],
    existing_means: Iterable[tuple[str, np.ndarray]] = (),
    config: FeatureConfig | None = None,
) -> dict[tuple[str, str], EmbeddingResult]:
    config = config or FeatureConfig()
    new_segments = list(segments)
    existing = [(channel, np.asarray(mean, dtype=np.float64)) for channel, mean in existing_means]
    if not new_segments:
        return {}

    all_means: list[np.ndarray] = [item.cepstral_mean for item in new_segments]
    all_means.extend(mean for _, mean in existing)
    global_mean = np.mean(np.stack(all_means, axis=0), axis=0)

    group_means: dict[str, list[np.ndarray]] = {}
    for item in new_segments:
        group_means.setdefault(item.channel, []).append(item.cepstral_mean)
    for channel, mean in existing:
        group_means.setdefault(channel, []).append(mean)

    results: dict[str, EmbeddingResult] = {}
    for item in new_segments:
        channel_means = group_means[item.channel]
        used_global = len(channel_means) < 2
        if used_global:
            subtraction_mean = global_mean
        else:
            subtraction_mean = np.mean(np.stack(channel_means, axis=0), axis=0)

        channel_normalized = item.cepstra - subtraction_mean
        utterance_mean = np.mean(channel_normalized, axis=0)
        cmn = channel_normalized - utterance_mean
        delta = first_order_delta(cmn, config.delta_width)
        # CMN removes the slow fixed offset and supplies the dynamic residual.
        # Keep the channel-normalized long-term cepstral mean as the static
        # speaker descriptor, then pool its variance and the delta statistics.
        # This preserves the speaker's spectral envelope (which a whole-utterance
        # CMN mean would otherwise reduce to an all-zero block).
        pooled = np.concatenate(
            (
                np.mean(channel_normalized, axis=0),
                np.mean(delta, axis=0),
                np.std(channel_normalized, axis=0),
                np.std(delta, axis=0),
            )
        )
        norm = float(np.linalg.norm(pooled))
        if norm <= 1e-12:
            embedding = np.zeros_like(pooled)
            # Degenerate stationary material carries no useful within-segment
            # variation, but the stored vector must still be L2-normalized for
            # downstream cache and cosine invariants.
            embedding[0] = 1.0
        else:
            embedding = pooled / norm

        results[(item.segment_id, item.channel)] = EmbeddingResult(
            embedding=embedding.astype(np.float64),
            cepstral_mean=item.cepstral_mean.astype(np.float64),
            used_global_channel_mean=used_global,
            channel_mean_frames=len(channel_means),
            frame_count=int(item.cepstra.shape[0]),
        )
    return results


def first_order_delta(features: np.ndarray, width: int = 2) -> np.ndarray:
    if features.shape[0] == 0:
        return np.zeros_like(features)
    width = max(1, int(width))
    padded = np.pad(features, ((width, width), (0, 0)), mode="edge")
    denominator = 2.0 * sum(i * i for i in range(1, width + 1))
    delta = np.zeros_like(features)
    for index in range(width):
        offset = index + 1
        delta += offset * (
            padded[width + offset : width + offset + features.shape[0]]
            - padded[width - offset : width - offset + features.shape[0]]
        )
    return delta / denominator


@lru_cache(maxsize=32)
def _dct_matrix(n_mels: int, n_mfcc: int) -> np.ndarray:
    indices = np.arange(n_mels, dtype=np.float64)
    components = np.arange(n_mfcc, dtype=np.float64)[:, None]
    matrix = np.cos(np.pi / n_mels * (indices[None, :] + 0.5) * components)
    matrix *= np.sqrt(2.0 / n_mels)
    matrix[0, :] /= np.sqrt(2.0)
    return matrix


@lru_cache(maxsize=64)
def _mel_filterbank(
    sample_rate: int,
    n_fft: int,
    n_mels: int,
    upper_hz: float,
) -> np.ndarray:
    lower_mel = _hz_to_mel(0.0)
    upper_mel = _hz_to_mel(max(1.0, upper_hz))
    mel_points = np.linspace(lower_mel, upper_mel, n_mels + 2)
    hz_points = _mel_to_hz(mel_points)
    bins = np.floor((n_fft + 1) * hz_points / sample_rate).astype(int)
    bins = np.clip(bins, 0, n_fft // 2)
    filters = np.zeros((n_mels, n_fft // 2 + 1), dtype=np.float64)
    for index in range(n_mels):
        left, center, right = bins[index], bins[index + 1], bins[index + 2]
        if center <= left:
            center = left + 1
        if right <= center:
            right = center + 1
        left_ramp = np.arange(left, min(center, filters.shape[1]))
        right_ramp = np.arange(center, min(right, filters.shape[1]))
        if left_ramp.size:
            filters[index, left:center] = (left_ramp - left) / max(1, center - left)
        if right_ramp.size:
            filters[index, center:right] = (right - right_ramp) / max(1, right - center)
    return filters


def _hz_to_mel(hz: float) -> float:
    return 2595.0 * np.log10(1.0 + hz / 700.0)


def _mel_to_hz(mel: np.ndarray) -> np.ndarray:
    return 700.0 * (np.power(10.0, mel / 2595.0) - 1.0)
