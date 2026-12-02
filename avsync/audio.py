from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Iterable

import numpy as np

from .dataset import Dataset
from .util import clean_number, normalize_robust, robust_scale, round_ms


@dataclass
class AudioDetectionResult:
    track_id: str
    anchors: list[dict[str, Any]]
    features: dict[str, Any]
    frame_times_ms: np.ndarray
    energy: np.ndarray
    flux: np.ndarray
    combined: np.ndarray


def compute_audio_features(
    samples: np.ndarray,
    sample_rate: int,
    start_ms: float,
    frame_length: int = 512,
    hop_length: int = 128,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, np.ndarray, dict[str, Any]]:
    if samples.size < frame_length:
        samples = np.pad(samples, (0, frame_length - samples.size))
    sample_count = samples.size
    frame_count = 1 + (sample_count - frame_length) // hop_length
    window = np.hanning(frame_length)
    shape = (frame_count, frame_length)
    strides = (samples.strides[0] * hop_length, samples.strides[0])
    frames = np.lib.stride_tricks.as_strided(
        samples, shape=shape, strides=strides, writeable=False
    )
    windowed = frames * window
    spectrum = np.abs(np.fft.rfft(windowed, axis=1))
    energy = np.mean(np.square(windowed), axis=1)
    flux = np.zeros(frame_count, dtype=np.float64)
    if frame_count > 1:
        positive_diff = np.maximum(np.diff(spectrum, axis=0), 0.0)
        flux[1:] = np.sum(positive_diff, axis=1)
    frame_times = start_ms + (
        np.arange(frame_count, dtype=np.float64) * hop_length + frame_length / 2.0
    ) * 1000.0 / sample_rate
    energy_norm = normalize_robust(energy)
    flux_norm = normalize_robust(flux)
    combined = 0.55 * flux_norm + 0.45 * energy_norm
    return (
        frame_times,
        energy,
        flux,
        combined,
        {
            "frame_length_samples": int(frame_length),
            "hop_length_samples": int(hop_length),
            "frame_count": int(frame_count),
            "frame_time_definition": "window_center",
            "energy_scale": clean_number(robust_scale(energy)),
            "spectral_flux_scale": clean_number(robust_scale(flux)),
        },
    )


def _rising_crossing_time(
    frame_times: np.ndarray,
    energy: np.ndarray,
    peak_index: int,
    search_start: int,
) -> float:
    baseline_indices = np.arange(max(0, search_start - 18), max(1, search_start - 2))
    if baseline_indices.size:
        baseline = float(np.median(energy[baseline_indices]))
    else:
        baseline = float(np.min(energy[max(0, search_start - 5) : peak_index + 1]))
    peak_energy = float(energy[peak_index])
    threshold = baseline + 0.45 * max(peak_energy - baseline, 0.0)
    minimum = max(search_start, 1)
    crossing_index = peak_index
    for index in range(minimum, peak_index + 1):
        if energy[index] >= threshold:
            crossing_index = index
            break
    lower = max(minimum - 1, crossing_index - 1)
    if lower == crossing_index or energy[crossing_index] == energy[lower]:
        return float(frame_times[crossing_index])
    fraction = (threshold - energy[lower]) / (energy[crossing_index] - energy[lower])
    fraction = float(np.clip(fraction, 0.0, 1.0))
    return float(frame_times[lower] + fraction * (frame_times[crossing_index] - frame_times[lower]))


def detect_audio_anchors(
    dataset: Dataset,
    starts: dict[str, float],
    *,
    segment_filter: Iterable[str] | None = None,
    track_filter: Iterable[str] | None = None,
) -> dict[str, AudioDetectionResult]:
    segment_filter = set(segment_filter) if segment_filter is not None else None
    track_filter = set(track_filter) if track_filter is not None else None
    results: dict[str, AudioDetectionResult] = {}
    for track in dataset.tracks:
        track_id = str(track["id"])
        if track_filter is not None and track_id not in track_filter:
            continue
        samples, sample_rate = dataset.load_wav(track_id)
        if sample_rate != int(track["sample_rate"]):
            raise ValueError(
                f"{track_id}: WAV sample rate {sample_rate} != manifest {track['sample_rate']}"
            )
        start_ms = float(starts[track_id])
        frame_times, energy, flux, combined, feature_meta = compute_audio_features(
            samples, sample_rate, start_ms
        )
        annotations = [
            beat
            for beat in dataset.audio_annotations
            if beat["track_id"] == track_id
            and (segment_filter is None or beat["segment_id"] in segment_filter)
        ]
        anchors: list[dict[str, Any]] = []
        used_windows: list[tuple[float, float]] = []
        for annotation in annotations:
            annotation_ms = float(annotation["time_ms"])
            gate_low = annotation_ms - 100.0
            gate_high = annotation_ms + 100.0
            indices = np.nonzero((frame_times >= gate_low) & (frame_times <= gate_high))[0]
            if indices.size == 0:
                continue
            score = combined[indices]
            peak_offset = int(np.argmax(score))
            peak_index = int(indices[peak_offset])
            search_start = int(indices[0])
            event_exact = _rising_crossing_time(
                frame_times, energy, peak_index, search_start
            )
            if used_windows and any(
                abs(event_exact - existing) < 80.0
                for existing, _ in used_windows
            ):
                continue
            used_windows.append((event_exact, event_exact + 1.0))
            segment_id = str(annotation["segment_id"])
            anchors.append(
                {
                    "event_id": f"audio_{track_id}_{len(anchors):04d}",
                    "event_type": "beat_onset",
                    "track_id": track_id,
                    "segment_id": segment_id,
                    "beat_index": int(annotation["beat_index"]),
                    "annotation_time_ms": clean_number(annotation_ms),
                    "time_exact_ms": clean_number(event_exact),
                    "time_ms": round_ms(event_exact),
                    "detection_offset_vs_annotation_ms": clean_number(
                        event_exact - annotation_ms
                    ),
                    "energy": clean_number(float(energy[peak_index])),
                    "spectral_flux": clean_number(float(flux[peak_index])),
                }
            )
        anchors.sort(key=lambda row: (row["time_exact_ms"], row["event_id"]))
        results[track_id] = AudioDetectionResult(
            track_id=track_id,
            anchors=anchors,
            features=feature_meta,
            frame_times_ms=frame_times,
            energy=energy,
            flux=flux,
            combined=combined,
        )
    return results


def audio_anchor_tables(results: dict[str, AudioDetectionResult]) -> dict[str, Any]:
    return {
        "schema": "audio_anchor_events",
        "unit": "millisecond",
        "tracks": [
            {
                "track_id": result.track_id,
                "feature_config": result.features,
                "anchors": result.anchors,
            }
            for result in results.values()
        ],
    }

