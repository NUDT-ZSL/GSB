from __future__ import annotations

import math
from typing import Any, Iterable

import numpy as np

from .audio import EPS, FrameAnalysis
from .lexicon import PhonemeReference, Lexicon


def cosine_distance(left: np.ndarray, right: np.ndarray) -> float:
    denominator = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denominator <= EPS:
        return 1.0
    similarity = float(np.dot(left, right) / denominator)
    return float(np.clip(1.0 - similarity, 0.0, 2.0))


def normalized_mean(analysis: FrameAnalysis, frame_indices: Iterable[int]) -> np.ndarray:
    indices = np.asarray(list(frame_indices), dtype=np.int64)
    if indices.size == 0:
        return np.zeros(analysis.normalized_mel.shape[1], dtype=np.float64)
    vector = np.mean(analysis.normalized_mel[indices], axis=0)
    norm = float(np.linalg.norm(vector))
    if norm <= EPS:
        return np.zeros_like(vector)
    return vector / norm


def nearest_phonemes(
    vector: np.ndarray,
    lexicon: Lexicon,
    *,
    target: str | None,
    category: str | None,
    top_k: int = 5,
) -> list[tuple[str, float]]:
    candidates = []
    for name, reference in lexicon.phonemes.items():
        if name == target:
            continue
        if category and reference.category != category:
            continue
        candidates.append((name, cosine_distance(vector, reference.reference)))
    if not candidates:
        for name, reference in lexicon.phonemes.items():
            if name == target:
                continue
            candidates.append((name, cosine_distance(vector, reference.reference)))
    candidates.sort(key=lambda item: (item[1], item[0]))
    return [(name, round(distance, 6)) for name, distance in candidates[:top_k]]


def _linear_slope(x: np.ndarray, y: np.ndarray) -> float | None:
    if len(x) < 2 or np.allclose(x, x[0]):
        return None
    centered_x = x - x.mean()
    denominator = float(np.sum(centered_x * centered_x))
    if denominator <= EPS:
        return None
    return float(np.sum(centered_x * (y - y.mean())) / denominator)


def _band_directions(
    observed: np.ndarray, reference: np.ndarray, *, threshold: float = 0.015
) -> dict[str, Any]:
    delta = observed - reference
    bands = {
        "low": delta[:8],
        "mid": delta[8:16],
        "high": delta[16:],
    }
    result: dict[str, Any] = {}
    for name, values in bands.items():
        mean_delta = float(np.mean(values)) if values.size else 0.0
        if mean_delta > threshold:
            direction = "higher"
        elif mean_delta < -threshold:
            direction = "lower"
        else:
            direction = "similar"
        result[name] = {
            "delta": round(mean_delta, 6),
            "direction": direction,
        }
    return result


def _f0_contour(
    analysis: FrameAnalysis,
    frame_indices: np.ndarray,
    reference: PhonemeReference | None,
) -> dict[str, Any]:
    finite = np.isfinite(analysis.f0_hz[frame_indices])
    voiced_mask = finite & (analysis.f0_confidence[frame_indices] >= 0.20)
    if not np.any(voiced_mask):
        return {
            "voiced_ratio": 0.0,
            "observed_f0_median_hz": None,
            "reference_f0_hz": reference.f0_hz if reference else None,
            "observed_slope_semitone_per_sec": None,
            "reference_slope_semitone_per_sec": (
                reference.f0_slope_semitone_per_sec if reference else None
            ),
            "f0_median_deviation_semitones": None,
            "f0_trend_deviation_semitones": None,
            "f0_direction": "unvoiced_or_unreliable",
        }

    indices = frame_indices[voiced_mask]
    frequencies = analysis.f0_hz[indices]
    times = analysis.frame_center_samples[indices] / analysis.sample_rate
    median = float(np.median(frequencies))
    semitones = 12.0 * np.log2(frequencies / max(median, EPS))
    slope = _linear_slope(times, semitones)

    if reference and reference.f0_hz:
        reference_f0 = float(reference.f0_hz)
        expected_slope = float(reference.f0_slope_semitone_per_sec)
        observed_semitone_relative = 12.0 * np.log2(frequencies / reference_f0)
        relative_times = times - times[0]
        expected = expected_slope * relative_times
        median_deviation = float(np.median(observed_semitone_relative))
        trend_deviation = float(
            np.sqrt(np.mean((observed_semitone_relative - expected) ** 2))
        )
        observed_slope = slope if slope is not None else 0.0
        direction = "higher" if median_deviation > 2.0 else (
            "lower" if median_deviation < -2.0 else "near_reference"
        )
    else:
        reference_f0 = None
        expected_slope = None
        median_deviation = None
        trend_deviation = None
        observed_slope = slope
        direction = "no_reference"

    return {
        "voiced_ratio": round(float(np.mean(voiced_mask)), 6),
        "observed_f0_median_hz": round(median, 3),
        "reference_f0_hz": round(reference_f0, 3) if reference_f0 else None,
        "observed_slope_semitone_per_sec": (
            round(observed_slope, 3) if observed_slope is not None else None
        ),
        "reference_slope_semitone_per_sec": (
            round(expected_slope, 3) if expected_slope is not None else None
        ),
        "f0_median_deviation_semitones": (
            round(median_deviation, 3) if median_deviation is not None else None
        ),
        "f0_trend_deviation_semitones": (
            round(trend_deviation, 3) if trend_deviation is not None else None
        ),
        "f0_direction": direction,
    }


def extract_phoneme_features(
    analysis: FrameAnalysis,
    frame_indices: list[int],
    reference: PhonemeReference | None,
    lexicon: Lexicon,
    *,
    target_name: str | None = None,
    segment_start_sample: int | None = None,
    segment_end_sample: int | None = None,
) -> dict[str, Any]:
    indices = np.asarray(frame_indices, dtype=np.int64)
    observed = normalized_mean(analysis, indices)
    if reference is None:
        return {
            "spectral_envelope_distance": None,
            "reference_phoneme": None,
            "nearest_other_phoneme": None,
            "nearest_other_distance": None,
            "nearest_candidates": [],
            "duration_ratio": None,
            "duration_deviation_ms": None,
            "band_directions": {},
            "f0": _f0_contour(analysis, indices, None),
        }

    spectral_distance = cosine_distance(observed, reference.reference)
    nearest = nearest_phonemes(
        observed, lexicon, target=target_name, category=reference.category
    )
    nearest_name = nearest[0][0] if nearest else None
    nearest_distance = nearest[0][1] if nearest else None

    if segment_start_sample is None:
        start_sample = int(analysis.frame_start_samples[indices[0]])
    else:
        start_sample = int(segment_start_sample)
    if segment_end_sample is None:
        end_sample = int(analysis.frame_end_samples[indices[-1]])
    else:
        end_sample = int(segment_end_sample)
    actual_duration_ms = (end_sample - start_sample) / analysis.sample_rate * 1000.0
    ratio = actual_duration_ms / max(reference.expected_duration_ms, 1.0)

    f0 = _f0_contour(analysis, indices, reference)
    return {
        "spectral_envelope_distance": round(spectral_distance, 6),
        "reference_phoneme": reference.name,
        "nearest_other_phoneme": nearest_name,
        "nearest_other_distance": nearest_distance,
        "nearest_candidates": [
            {"phoneme": name, "distance": distance} for name, distance in nearest
        ],
        "duration_ms": round(actual_duration_ms, 3),
        "expected_duration_ms": round(reference.expected_duration_ms, 3),
        "duration_ratio": round(ratio, 6),
        "duration_deviation_ms": round(
            actual_duration_ms - reference.expected_duration_ms, 3
        ),
        "band_directions": _band_directions(observed, reference.reference),
        "f0": f0,
    }


def feature_similarity(features: dict[str, Any], *, target_voiced_hint: bool = True) -> dict[str, float]:
    spectral = features.get("spectral_envelope_distance")
    spectral_similarity = (
        float(math.exp(-2.6 * spectral)) if spectral is not None else 0.0
    )
    f0_block = features.get("f0", {})
    trend = f0_block.get("f0_trend_deviation_semitones")
    if trend is None:
        f0_similarity = 1.0 if not target_voiced_hint else 0.55
    else:
        f0_similarity = float(math.exp(-((float(trend) / 6.0) ** 2)))
    duration_ratio = features.get("duration_ratio")
    if duration_ratio and duration_ratio > 0:
        duration_similarity = float(
            math.exp(-1.1 * (math.log(max(float(duration_ratio), EPS)) ** 2))
        )
    else:
        duration_similarity = 0.0
    return {
        "spectral_similarity": round(float(np.clip(spectral_similarity, 0.0, 1.0)), 6),
        "f0_similarity": round(float(np.clip(f0_similarity, 0.0, 1.0)), 6),
        "duration_similarity": round(
            float(np.clip(duration_similarity, 0.0, 1.0)), 6
        ),
    }

