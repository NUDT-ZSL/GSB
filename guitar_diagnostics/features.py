"""Frame-level spectral/formant extraction and paired-template distances."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np

from .templates import OCTAVE_CENTERS_HZ


@dataclass
class FrameFeatures:
    sample_rate: int
    frame_length: int
    hop_length: int
    band_centers_hz: np.ndarray
    bands_db: np.ndarray
    formants_hz: np.ndarray

    @property
    def frame_count(self) -> int:
        return int(self.bands_db.shape[0])


@dataclass
class PhoneFeatures:
    duration_s: float
    bands_db: np.ndarray
    formants_hz: np.ndarray
    median_formants_hz: np.ndarray
    frame_count: int
    formant_frame_ratio: float


def analyze_frames(
    samples: np.ndarray,
    sample_rate: int,
    *,
    frame_length: int = 400,
    hop_length: int = 160,
) -> FrameFeatures:
    signal = np.asarray(samples, dtype=np.float64) / 32768.0
    if signal.size < 2:
        raise ValueError("分析片段过短")
    if signal.size <= frame_length:
        frame_count = 1
        padded = np.zeros(frame_length, dtype=np.float64)
        padded[: signal.size] = signal
        frames = padded[np.newaxis, :]
    else:
        frame_count = 1 + (signal.size - frame_length) // hop_length
        indices = (
            np.arange(frame_count, dtype=np.int64)[:, np.newaxis] * hop_length
            + np.arange(frame_length, dtype=np.int64)[np.newaxis, :]
        )
        frames = signal[indices]
    window = np.hanning(frame_length)
    spectra = np.abs(np.fft.rfft(frames * window[np.newaxis, :], axis=1))
    frequencies = np.fft.rfftfreq(frame_length, d=1.0 / sample_rate)
    power = spectra * spectra

    centers = np.asarray(OCTAVE_CENTERS_HZ, dtype=np.float64)
    bands = np.zeros((frame_count, centers.size), dtype=np.float64)
    for index, center in enumerate(centers):
        lower = center / np.sqrt(2.0)
        upper = min(center * np.sqrt(2.0), sample_rate / 2.0)
        mask = (frequencies >= lower) & (frequencies < upper)
        if not np.any(mask):
            nearest = int(np.argmin(np.abs(frequencies - center)))
            bands[:, index] = power[:, nearest]
        else:
            bands[:, index] = np.mean(power[:, mask], axis=1)
    total = np.sum(bands, axis=1, keepdims=True) + 1e-12
    bands_db = 10.0 * np.log10(bands / total + 1e-12)
    bands_db -= np.mean(bands_db, axis=1, keepdims=True)

    formants = np.full((frame_count, 3), np.nan, dtype=np.float64)
    for frame_index in range(frame_count):
        formants[frame_index] = _frame_formants(
            spectra[frame_index], frequencies, sample_rate
        )
    formants = _median_smooth_formants(formants, window=5)
    formants = _fill_formant_gaps(formants)
    return FrameFeatures(
        sample_rate=sample_rate,
        frame_length=frame_length,
        hop_length=hop_length,
        band_centers_hz=centers,
        bands_db=bands_db,
        formants_hz=formants,
    )


def analyze_phone(
    samples: np.ndarray,
    sample_rate: int,
    *,
    frame_length: int = 400,
    hop_length: int = 160,
) -> PhoneFeatures:
    frames = analyze_frames(
        samples,
        sample_rate,
        frame_length=frame_length,
        hop_length=hop_length,
    )
    available = np.all(np.isfinite(frames.formants_hz), axis=1)
    if np.any(available):
        formant_matrix = frames.formants_hz[available]
        median_formants = np.median(formant_matrix, axis=0)
    else:
        median_formants = np.full(3, np.nan, dtype=np.float64)
    return PhoneFeatures(
        duration_s=float(np.asarray(samples).size / sample_rate),
        bands_db=np.median(frames.bands_db, axis=0),
        formants_hz=np.median(frames.formants_hz, axis=0),
        median_formants_hz=median_formants,
        frame_count=frames.frame_count,
        formant_frame_ratio=float(np.mean(available)),
    )


def paired_template_distances(
    features: PhoneFeatures,
    pair: dict[str, Any],
    *,
    global_weights: dict[str, float] | None = None,
) -> dict[str, Any]:
    weights = dict(global_weights or pair.get("feature_weights") or {})
    weights = {
        "spectral": float(weights.get("spectral", 0.30)),
        "formant": float(weights.get("formant", 0.55)),
        "duration": float(weights.get("duration", 0.15)),
    }
    total_weight = sum(weights.values())
    if total_weight <= 0:
        raise ValueError("特征权重之和必须为正")
    for key in weights:
        weights[key] /= total_weight

    distance_rows: dict[str, dict[str, Any]] = {}
    for side_key in ("side_a", "side_b"):
        side = pair[side_key]
        template_bands = np.asarray(side["octave_bands_db"], dtype=np.float64)
        template_formants = np.mean(
            np.asarray(side["formants_hz"], dtype=np.float64), axis=0
        )
        spectral_raw = float(np.mean(np.abs(features.bands_db - template_bands)))
        if np.all(np.isfinite(features.median_formants_hz)):
            formant_raw = float(
                np.mean(
                    np.abs(features.median_formants_hz - template_formants)
                    / np.asarray((600.0, 900.0, 1100.0))
                )
            )
        else:
            # No stable resonance peaks is an explicitly bad match, not a NaN.
            formant_raw = 1.0
        duration_ratio = features.duration_s / float(side["expected_duration_s"])
        duration_raw = float(abs(np.log(max(duration_ratio, 1e-6))))
        normalized = {
            "spectral": spectral_raw / 8.0,
            "formant": formant_raw,
            "duration": duration_raw,
        }
        weighted_components = {
            key: weights[key] * normalized[key] for key in normalized
        }
        distance_rows[side_key] = {
            "template_id": side["template_id"],
            "side": side["id"],
            "phoneme": side["phoneme"],
            "raw": {
                "spectral_db_mae": spectral_raw,
                "formant_hz_scaled_mae": formant_raw,
                "duration_log_ratio": duration_raw,
            },
            "normalized": normalized,
            "weighted_components": weighted_components,
            "distance": float(sum(weighted_components.values())),
            "duration_ratio": duration_ratio,
        }
    d_a = distance_rows["side_a"]["distance"]
    d_b = distance_rows["side_b"]["distance"]
    denominator = d_a + d_b
    signed_margin = (d_b - d_a) / denominator if denominator > 1e-12 else 0.0
    feature_contributions = []
    for feature_name in ("spectral", "formant", "duration"):
        a_value = distance_rows["side_a"]["weighted_components"][feature_name]
        b_value = distance_rows["side_b"]["weighted_components"][feature_name]
        delta = a_value - b_value
        if delta < 0:
            direction = "A"
            direction_label = distance_rows["side_a"]["phoneme"]
        elif delta > 0:
            direction = "B"
            direction_label = distance_rows["side_b"]["phoneme"]
        else:
            direction = "neutral"
            direction_label = "无偏向"
        feature_contributions.append(
            {
                "feature": feature_name,
                "weight": round(weights[feature_name], 6),
                "distance_a": round(a_value, 8),
                "distance_b": round(b_value, 8),
                "delta_a_minus_b": round(delta, 8),
                "favors_side": direction,
                "favors_phoneme": direction_label,
                "direction": (
                    "toward_side_a"
                    if direction == "A"
                    else "toward_side_b"
                    if direction == "B"
                    else "neutral"
                ),
            }
        )
    largest = max(
        feature_contributions,
        key=lambda item: abs(float(item["delta_a_minus_b"])),
    )
    return {
        "pair_id": pair["pair_id"],
        "category_id": pair["category_id"],
        "category": pair["category"],
        "weights": {key: round(value, 6) for key, value in weights.items()},
        "side_distances": distance_rows,
        "signed_margin": float(signed_margin),
        "absolute_margin": float(abs(signed_margin)),
        "distance_gap": float(abs(d_a - d_b)),
        "feature_contributions": feature_contributions,
        "largest_deviating_feature": largest,
    }


def _frame_formants(
    magnitude: np.ndarray,
    frequencies: np.ndarray,
    sample_rate: int,
) -> np.ndarray:
    usable = (frequencies >= 80.0) & (frequencies <= min(4500.0, sample_rate / 2.0))
    local_freq = frequencies[usable]
    local_mag = magnitude[usable]
    if local_mag.size < 5:
        return np.full(3, np.nan)
    kernel = np.ones(5, dtype=np.float64) / 5.0
    smoothed = np.convolve(local_mag, kernel, mode="same")
    peak_mask = np.zeros(smoothed.size, dtype=bool)
    peak_mask[1:-1] = (
        (smoothed[1:-1] > smoothed[:-2]) & (smoothed[1:-1] >= smoothed[2:])
    )
    candidate_indices = np.flatnonzero(peak_mask)
    if candidate_indices.size == 0:
        return np.full(3, np.nan)
    threshold = float(np.max(smoothed)) * 0.08
    candidate_indices = candidate_indices[smoothed[candidate_indices] >= threshold]
    if candidate_indices.size == 0:
        return np.full(3, np.nan)
    ordered = candidate_indices[np.argsort(smoothed[candidate_indices])[::-1]]
    selected: list[int] = []
    for candidate in ordered:
        frequency = float(local_freq[candidate])
        minimum_distance = max(145.0, frequency * 0.09)
        if all(
            abs(frequency - float(local_freq[existing])) >= minimum_distance
            for existing in selected
        ):
            selected.append(int(candidate))
        if len(selected) == 3:
            break
    if len(selected) < 3:
        # Relax separation rather than dropping a resonance entirely.
        for candidate in ordered:
            if int(candidate) in selected:
                continue
            if all(
                abs(float(local_freq[candidate]) - float(local_freq[existing]))
                >= 80.0
                for existing in selected
            ):
                selected.append(int(candidate))
            if len(selected) == 3:
                break
    if len(selected) < 3:
        return np.full(3, np.nan)
    return np.sort(local_freq[np.asarray(selected, dtype=np.int64)])


def _median_smooth_formants(formants: np.ndarray, window: int) -> np.ndarray:
    if formants.shape[0] <= 1:
        return formants.copy()
    half = max(0, window // 2)
    smoothed = np.empty_like(formants)
    for frame_index in range(formants.shape[0]):
        left = max(0, frame_index - half)
        right = min(formants.shape[0], frame_index + half + 1)
        local = formants[left:right]
        for formant_index in range(formants.shape[1]):
            finite = local[:, formant_index][
                np.isfinite(local[:, formant_index])
            ]
            smoothed[frame_index, formant_index] = (
                float(np.median(finite)) if finite.size else np.nan
            )
    return smoothed


def _fill_formant_gaps(formants: np.ndarray) -> np.ndarray:
    filled = formants.copy()
    x = np.arange(filled.shape[0])
    for formant_index in range(filled.shape[1]):
        finite = np.isfinite(filled[:, formant_index])
        if np.all(finite):
            continue
        if np.any(finite):
            filled[:, formant_index] = np.interp(
                x, x[finite], filled[finite, formant_index]
            )
        else:
            filled[:, formant_index] = np.nan
    return filled

