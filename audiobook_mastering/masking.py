"""Short-time spectral masking estimation and analytical verification."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np

from .constants import (
    DEFAULT_FRAME_SIZE,
    DEFAULT_HOP_SIZE,
    DEFAULT_MASK_THRESHOLD_DB,
    DEFAULT_SAMPLE_RATE,
    DEFAULT_SPEECH_BAND_HZ,
    db_from_power,
)
from .gating import frame_starts_for_length
from .project import chapter_accompaniment, load_array, synthesize_components


def stft(
    signal: np.ndarray,
    *,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    window: np.ndarray | None = None,
) -> tuple[np.ndarray, np.ndarray]:
    """Deterministic, zero-padded STFT with left-aligned frame starts."""

    samples = np.asarray(signal, dtype=np.float64)
    length = int(samples.size)
    frame_starts = frame_starts_for_length(length, frame_size, hop_size)
    if frame_starts.size == 0:
        return np.zeros((0, frame_size // 2 + 1), dtype=np.complex128), frame_starts
    required = int(frame_starts[-1]) + int(frame_size)
    padded = np.zeros(required, dtype=np.float64)
    padded[:length] = samples
    if window is None:
        window = np.hanning(frame_size + 1)[:-1].astype(np.float64)
    frames = np.empty((frame_starts.size, frame_size), dtype=np.float64)
    for number, start in enumerate(frame_starts):
        frames[number] = padded[start : start + frame_size] * window
    return np.fft.rfft(frames, axis=1), frame_starts


def istft(
    spectrum: np.ndarray,
    *,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    length: int | None = None,
    window: np.ndarray | None = None,
) -> np.ndarray:
    """Weighted overlap-add inverse for :func:`stft`."""

    if spectrum.size == 0:
        return np.zeros(0 if length is None else int(length), dtype=np.float64)
    if window is None:
        window = np.hanning(frame_size + 1)[:-1].astype(np.float64)
    frame_count = spectrum.shape[0]
    output_length = (frame_count - 1) * hop_size + frame_size
    output = np.zeros(output_length, dtype=np.float64)
    normalization = np.zeros(output_length, dtype=np.float64)
    for number in range(frame_count):
        start = number * hop_size
        frame = np.fft.irfft(spectrum[number], n=frame_size)
        output[start : start + frame_size] += frame * window
        normalization[start : start + frame_size] += window**2
    valid = normalization > 1e-12
    output[valid] /= normalization[valid]
    if length is not None:
        output = output[: int(length)]
    return output


def speech_band_bins(sample_rate: int, frame_size: int, band_hz) -> np.ndarray:
    frequencies = np.fft.rfftfreq(frame_size, d=1.0 / sample_rate)
    low, high = float(band_hz[0]), float(band_hz[1])
    return np.flatnonzero((frequencies >= low) & (frequencies <= high))


def _band_power(spectrum: np.ndarray, bins: np.ndarray) -> np.ndarray:
    if spectrum.shape[0] == 0:
        return np.zeros(0, dtype=np.float64)
    return np.sum(np.abs(spectrum[:, bins]) ** 2, axis=1)


def _intervals_from_mask(
    mask: np.ndarray,
    frame_starts: np.ndarray,
    hop_size: int,
    sample_rate: int,
) -> list[dict[str, Any]]:
    intervals: list[dict[str, Any]] = []
    indices = np.flatnonzero(mask)
    if indices.size == 0:
        return intervals
    start = int(indices[0])
    previous = int(indices[0])
    for raw in indices[1:]:
        index = int(raw)
        if index != previous + 1:
            intervals.append(
                {
                    "start_frame": start,
                    "end_frame": previous,
                    "start_s": float(frame_starts[start] / sample_rate),
                    "end_s": float((frame_starts[previous] + hop_size) / sample_rate),
                }
            )
            start = index
        previous = index
    intervals.append(
        {
            "start_frame": start,
            "end_frame": previous,
            "start_s": float(frame_starts[start] / sample_rate),
            "end_s": float((frame_starts[previous] + hop_size) / sample_rate),
        }
    )
    return intervals


def estimate_masking(
    root: str | Path,
    chapter: dict[str, Any],
    dialogue: np.ndarray,
    gates: dict[str, Any],
    *,
    sample_rate: int = DEFAULT_SAMPLE_RATE,
    frame_size: int = DEFAULT_FRAME_SIZE,
    hop_size: int = DEFAULT_HOP_SIZE,
    speech_band_hz=DEFAULT_SPEECH_BAND_HZ,
    mask_threshold_db: float = DEFAULT_MASK_THRESHOLD_DB,
    dense_masked_ratio: float = 0.18,
    accompaniment: np.ndarray | None = None,
    verify_analytic: bool = True,
) -> dict[str, Any]:
    root = Path(root)
    if accompaniment is None:
        accompaniment = chapter_accompaniment(root, chapter)
    dialogue_spectrum, frame_starts = stft(
        np.asarray(dialogue, dtype=np.float64),
        frame_size=frame_size,
        hop_size=hop_size,
    )
    accompaniment_spectrum, _ = stft(
        accompaniment, frame_size=frame_size, hop_size=hop_size
    )
    bins = speech_band_bins(sample_rate, frame_size, speech_band_hz)
    dialogue_power = _band_power(dialogue_spectrum, bins)
    accompaniment_power = _band_power(accompaniment_spectrum, bins)
    dialogue_db = db_from_power(dialogue_power)
    accompaniment_db = db_from_power(accompaniment_power)

    active = np.asarray(gates["speech_active"], dtype=bool)[: frame_starts.size]
    if active.size < frame_starts.size:
        active = np.pad(active, (0, frame_starts.size - active.size), constant_values=False)
    excess_db = np.maximum(0.0, accompaniment_db - dialogue_db)
    masked = active & (excess_db >= float(mask_threshold_db))
    active_count = int(np.count_nonzero(active))
    masked_ratio = (
        float(np.count_nonzero(masked)) / active_count if active_count else 0.0
    )
    mean_excess = float(np.mean(excess_db[active])) if active_count else 0.0
    is_dense = bool(
        masked_ratio >= float(dense_masked_ratio)
        or (masked_ratio >= 0.10 and mean_excess >= 5.0)
    )
    branch = "dense" if is_dense else "light"

    if verify_analytic:
        analytic_total = np.zeros(int(chapter["duration_samples"]), dtype=np.float64)
        max_waveform_error = 0.0
        for track in list(chapter.get("music_tracks", [])) + list(
            chapter.get("ambience_tracks", [])
        ):
            stored = load_array(root, str(track["path"]))
            analytic = synthesize_components(
                track.get("components", []),
                int(chapter["duration_samples"]),
                sample_rate,
            )
            track_error = float(
                np.max(np.abs(stored - analytic)) if stored.size else 0.0
            )
            max_waveform_error = max(max_waveform_error, track_error)
            analytic_total += analytic
        analytic_spectrum, _ = stft(
            analytic_total, frame_size=frame_size, hop_size=hop_size
        )
        analytic_power = _band_power(analytic_spectrum, bins)
        analytic_db = db_from_power(analytic_power)
        analytic_excess = np.maximum(0.0, analytic_db - dialogue_db)
        analytic_masked = active & (analytic_excess >= float(mask_threshold_db))
        analytic_mask_error = float(
            np.max(np.abs(analytic_excess - excess_db)) if excess_db.size else 0.0
        )
        analytic_passed = bool(
            max_waveform_error <= 1e-12
            and analytic_mask_error <= 1e-5
            and np.array_equal(analytic_masked, masked)
        )
        analytic = {
            "passed": analytic_passed,
            "max_waveform_abs_error": max_waveform_error,
            "max_masking_abs_error_db": analytic_mask_error,
            "component_count": sum(
                len(track.get("components", []))
                for track in list(chapter.get("music_tracks", []))
                + list(chapter.get("ambience_tracks", []))
            ),
        }
    else:
        analytic = {
            "passed": True,
            "max_waveform_abs_error": 0.0,
            "max_masking_abs_error_db": 0.0,
            "component_count": 0,
            "skipped_for_processed_signal": True,
        }

    return {
        "frame_starts": frame_starts,
        "frame_size": int(frame_size),
        "hop_size": int(hop_size),
        "sample_rate": int(sample_rate),
        "speech_band_hz": [float(speech_band_hz[0]), float(speech_band_hz[1])],
        "speech_band_bins": bins,
        "dialogue_band_power": dialogue_power,
        "accompaniment_band_power": accompaniment_power,
        "dialogue_band_db": dialogue_db,
        "accompaniment_band_db": accompaniment_db,
        "masking_excess_db": excess_db,
        "masking_db": excess_db,
        "active": active,
        "masked": masked,
        "masked_ratio": masked_ratio,
        "mean_excess_db": mean_excess,
        "threshold_db": float(mask_threshold_db),
        "branch": branch,
        "masked_intervals": _intervals_from_mask(
            masked, frame_starts, hop_size, sample_rate
        ),
        "analytic": analytic,
        "accompaniment": accompaniment,
    }


def masking_snr_db(masking: dict[str, Any], active: np.ndarray | None = None) -> float:
    use_active = np.asarray(masking["active"], dtype=bool) if active is None else active
    if not np.any(use_active):
        return 0.0
    snr = masking["dialogue_band_db"] - masking["accompaniment_band_db"]
    return float(np.mean(snr[use_active]))
