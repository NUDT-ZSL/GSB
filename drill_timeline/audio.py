"""Audio cue detection and piecewise cross-correlation."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import numpy as np

from .io import AudioTrack


@dataclass
class DetectedCue:
    time_s: float
    kind: str
    frequency_hz: float
    strength: float
    duration_s: float
    sample_rate: int
    extras: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        value = {
            "time_s": round(self.time_s, 6),
            "kind": self.kind,
            "frequency_hz": round(self.frequency_hz, 2),
            "strength": round(self.strength, 6),
            "duration_s": round(self.duration_s, 4),
            "sample_rate": self.sample_rate,
        }
        value.update(self.extras)
        return value


def _spectral_frames(samples: np.ndarray, sample_rate: int) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    frame_size = int(2 ** round(np.log2(max(0.055 * sample_rate, 256.0))))
    frame_size = max(frame_size, 256)
    hop = max(32, int(round(0.008 * sample_rate)))
    if samples.size < frame_size:
        samples = np.pad(samples, (0, frame_size - samples.size))
    count = 1 + (samples.size - frame_size) // hop
    windows = np.lib.stride_tricks.sliding_window_view(samples, frame_size)[::hop][:count]
    windows = windows * np.hanning(frame_size)[None, :]
    spectrum = np.fft.rfft(windows, axis=1)
    power = (np.abs(spectrum) ** 2).astype(np.float64)
    freqs = np.fft.rfftfreq(frame_size, d=1.0 / sample_rate)
    times = (np.arange(count) * hop + frame_size / 2.0) / sample_rate
    return power, freqs, times


def _band_mask(freqs: np.ndarray, low: float, high: float) -> np.ndarray:
    return (freqs >= low) & (freqs <= high)


def _adaptive_candidates(
    score: np.ndarray,
    times: np.ndarray,
    kind: str,
    sample_rate: int,
    fixed_threshold: float,
) -> list[DetectedCue]:
    if score.size == 0:
        return []
    median = float(np.median(score))
    mad = float(np.median(np.abs(score - median)))
    threshold = max(fixed_threshold, median + 7.0 * max(mad, 1e-9))
    active = score >= threshold
    if not np.any(active):
        return []
    starts = np.flatnonzero(active & np.r_[True, ~active[:-1]])
    ends = np.flatnonzero(active & np.r_[~active[1:], True])
    result: list[DetectedCue] = []
    for start, end in zip(starts, ends):
        if end - start < 1:
            continue
        local = score[start : end + 1]
        weights = local - np.min(local) + 1e-12
        center = float(np.sum(times[start : end + 1] * weights) / np.sum(weights))
        duration = float(times[end] - times[start] + 0.008)
        result.append(
            DetectedCue(
                time_s=center,
                kind=kind,
                frequency_hz=0.0,
                strength=float(np.max(local)),
                duration_s=duration,
                sample_rate=sample_rate,
            )
        )
    return result


def detect_cues(
    track: AudioTrack,
    *,
    minimum_snr: float = 4.0,
) -> list[DetectedCue]:
    """Detect short PA and whistle cues from a mono PCM track.

    Detection uses a short-time spectrum to separate tonal cue bands.  The
    returned time is in the track's own timestamp domain.
    """

    if track.samples.size < 256:
        return []
    power, freqs, frame_times = _spectral_frames(track.samples, track.sample_rate)
    pa_mask = _band_mask(freqs, 450.0, 1100.0)
    whistle_mask = _band_mask(freqs, 1200.0, 2300.0)
    if not np.any(pa_mask) or not np.any(whistle_mask):
        return []
    total = np.sum(power, axis=1) + 1e-15
    pa_power = np.sum(power[:, pa_mask], axis=1)
    whistle_power = np.sum(power[:, whistle_mask], axis=1)
    pa_score = pa_power / np.sqrt(total)
    whistle_score = whistle_power / np.sqrt(total)
    pa_candidates = _adaptive_candidates(
        pa_score, frame_times, "pa", track.sample_rate, 0.55
    )
    whistle_candidates = _adaptive_candidates(
        whistle_score, frame_times, "whistle", track.sample_rate, 0.55
    )

    for candidate in pa_candidates + whistle_candidates:
        center_index = int(np.argmin(np.abs(frame_times - candidate.time_s)))
        left = max(0, center_index - 6)
        right = min(power.shape[0], center_index + 7)
        mask = pa_mask if candidate.kind == "pa" else whistle_mask
        band_power = np.sum(power[left:right, mask], axis=0)
        if float(np.sum(band_power)) <= 0.0:
            continue
        candidate.frequency_hz = float(
            np.sum(freqs[mask] * band_power) / np.sum(band_power)
        )
        band_total = float(np.sum(band_power)) + 1e-15
        background = float(np.median(np.sum(power[:, mask], axis=1))) + 1e-15
        candidate.extras["band_snr"] = round(float(band_total / (background * 7.0)), 3)
        candidate.extras["start_s"] = round(
            max(track.start_timestamp_s, candidate.time_s - candidate.duration_s / 2.0),
            6,
        )
        candidate.extras["end_s"] = round(
            min(
                track.start_timestamp_s + track.duration_s,
                candidate.time_s + candidate.duration_s / 2.0,
            ),
            6,
        )

    all_candidates = sorted(
        pa_candidates + whistle_candidates, key=lambda item: item.time_s
    )
    filtered: list[DetectedCue] = []
    for candidate in all_candidates:
        if candidate.frequency_hz <= 0.0:
            continue
        if not (0.04 <= candidate.duration_s <= 0.75):
            continue
        if float(candidate.extras.get("band_snr", 0.0)) < minimum_snr:
            continue
        if filtered and candidate.time_s - filtered[-1].time_s < 0.09:
            if candidate.strength > filtered[-1].strength:
                filtered[-1] = candidate
            continue
        filtered.append(candidate)
    for cue in filtered:
        cue.time_s += track.start_timestamp_s
        truncated = (
            cue.time_s - cue.duration_s / 2.0
            <= track.start_timestamp_s + 0.06
            or cue.time_s + cue.duration_s / 2.0
            >= track.start_timestamp_s + track.duration_s - 0.06
        )
        cue.extras["truncated"] = truncated
        cue.extras["time_s"] = round(cue.time_s, 6)
        cue.extras["start_s"] = round(cue.time_s - cue.duration_s / 2.0, 6)
        cue.extras["end_s"] = round(cue.time_s + cue.duration_s / 2.0, 6)
    return filtered


def _resampled_window(
    track: AudioTrack,
    center_s: float,
    half_width_s: float,
    output_rate: int,
) -> np.ndarray | None:
    start = center_s - half_width_s
    end = center_s + half_width_s
    first = max(0, int(np.floor((start - track.start_timestamp_s) * track.sample_rate)))
    last = min(
        track.samples.size,
        int(np.ceil((end - track.start_timestamp_s) * track.sample_rate)) + 1,
    )
    if last - first < 8:
        return None
    local = track.samples[first:last].astype(np.float64)
    source_times = track.start_timestamp_s + (np.arange(first, last)) / track.sample_rate
    output_count = max(8, int(round((end - start) * output_rate)))
    output_times = np.linspace(start, end, output_count, endpoint=False)
    values = np.interp(output_times, source_times, local, left=0.0, right=0.0)
    values -= np.mean(values)
    norm = float(np.linalg.norm(values))
    if norm <= 1e-12:
        return None
    return values / norm


def segment_cross_correlation(
    reference: AudioTrack,
    camera: AudioTrack,
    reference_time_s: float,
    camera_time_s: float,
    *,
    half_width_s: float = 0.22,
    output_rate: int = 2400,
) -> dict[str, float]:
    """Cross-correlate the local segment around two matched cues."""

    reference_window = _resampled_window(
        reference, reference_time_s, half_width_s, output_rate
    )
    camera_window = _resampled_window(
        camera, camera_time_s, half_width_s, output_rate
    )
    if reference_window is None or camera_window is None:
        return {"correlation": 0.0, "lag_s": 0.0, "window_s": half_width_s * 2.0}
    corr = np.correlate(camera_window, reference_window, mode="full")
    peak = int(np.argmax(corr))
    lag_samples = peak - (reference_window.size - 1)
    denominator = float(
        np.linalg.norm(reference_window) * np.linalg.norm(camera_window)
    )
    correlation = float(corr[peak] / denominator) if denominator > 0 else 0.0
    return {
        "correlation": round(float(np.clip(correlation, -1.0, 1.0)), 6),
        "lag_s": round(float(lag_samples / output_rate), 6),
        "window_s": half_width_s * 2.0,
    }


def _frequency_compatible(first: float, second: float) -> bool:
    return abs(first - second) <= max(42.0, 0.065 * max(first, second))


def match_cues(
    reference_cues: list[DetectedCue],
    camera_cues: list[DetectedCue],
    reference_track: AudioTrack,
    camera_track: AudioTrack,
) -> list[dict[str, Any]]:
    """Pair cues using their detected carrier-frequency signature."""

    candidates: list[tuple[float, int, int, float]] = []
    for reference_index, reference_cue in enumerate(reference_cues):
        for camera_index, camera_cue in enumerate(camera_cues):
            if camera_cue.extras.get("truncated"):
                continue
            if reference_cue.kind != camera_cue.kind:
                continue
            if not _frequency_compatible(
                reference_cue.frequency_hz, camera_cue.frequency_hz
            ):
                continue
            frequency_cost = abs(
                reference_cue.frequency_hz - camera_cue.frequency_hz
            ) / max(reference_cue.frequency_hz, 1.0)
            candidates.append(
                (
                    frequency_cost + 0.002 * abs(reference_index - camera_index),
                    reference_index,
                    camera_index,
                    frequency_cost,
                )
            )
    candidates.sort()
    used_reference: set[int] = set()
    used_camera: set[int] = set()
    pairs: list[dict[str, Any]] = []
    for _, reference_index, camera_index, frequency_cost in candidates:
        if reference_index in used_reference or camera_index in used_camera:
            continue
        reference_cue = reference_cues[reference_index]
        camera_cue = camera_cues[camera_index]
        correlation = segment_cross_correlation(
            reference_track,
            camera_track,
            reference_cue.time_s,
            camera_cue.time_s,
        )
        used_reference.add(reference_index)
        used_camera.add(camera_index)
        pairs.append(
            {
                "reference_time_s": reference_cue.time_s,
                "camera_time_s": camera_cue.time_s,
                "kind": reference_cue.kind,
                "reference_frequency_hz": reference_cue.frequency_hz,
                "camera_frequency_hz": camera_cue.frequency_hz,
                "frequency_match_error_hz": abs(
                    reference_cue.frequency_hz - camera_cue.frequency_hz
                ),
                "frequency_cost": frequency_cost,
                **correlation,
            }
        )
    pairs.sort(key=lambda item: item["reference_time_s"])
    return pairs

