from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from .config import FeatureConfig


@dataclass
class FrameInfo:
    energy_db: np.ndarray
    zcr: np.ndarray
    active_mask: np.ndarray
    frame_edges: np.ndarray
    effective_seconds: float


def frame_signal(samples: np.ndarray, sample_rate: int, config: FeatureConfig) -> np.ndarray:
    frame_length = max(1, int(round(sample_rate * config.frame_length_ms / 1000.0)))
    frame_shift = max(1, int(round(sample_rate * config.frame_shift_ms / 1000.0)))
    if samples.size < frame_length:
        padded = np.pad(samples, (0, frame_length - samples.size))
        return padded[np.newaxis, :]
    frame_count = 1 + (samples.size - frame_length) // frame_shift
    shape = (frame_count, frame_length)
    strides = (samples.strides[0] * frame_shift, samples.strides[0])
    return np.lib.stride_tricks.as_strided(samples, shape=shape, strides=strides).copy()


def voice_activity_detection(
    samples: np.ndarray,
    sample_rate: int,
    config: FeatureConfig,
) -> FrameInfo:
    frames = frame_signal(samples, sample_rate, config)
    if frames.size == 0:
        empty = np.zeros(0, dtype=bool)
        return FrameInfo(
            energy_db=np.zeros(0),
            zcr=np.zeros(0),
            active_mask=empty,
            frame_edges=np.zeros(0),
            effective_seconds=0.0,
        )

    frame_energy = np.mean(np.square(frames), axis=1)
    energy_db = 10.0 * np.log10(frame_energy + 1e-12)
    signs = np.signbit(frames)
    zcr = np.mean(signs[:, 1:] != signs[:, :-1], axis=1)

    noise_floor = float(np.percentile(energy_db, 20))
    speech_peak = float(np.percentile(energy_db, 95))
    energy_threshold = max(
        config.vad_energy_floor_db,
        noise_floor + config.vad_energy_margin_db,
        speech_peak - config.vad_dynamic_range_db,
    )
    zcr_median = float(np.median(zcr))
    zcr_mad = float(np.median(np.abs(zcr - zcr_median))) + 1e-9
    zcr_limit = min(
        config.vad_zcr_cap,
        max(config.vad_zcr_floor, zcr_median + config.vad_zcr_mad_scale * zcr_mad),
    )

    active = (energy_db >= energy_threshold) & (zcr <= zcr_limit)
    if active.size >= 3:
        kernel = np.ones(3, dtype=np.int8)
        neighbors = np.convolve(active.astype(np.int8), kernel, mode="same")
        active = (active & (neighbors >= 2)) | (neighbors == 3)
    if not np.any(active) and energy_db.size:
        # A very short, quiet recording may have only one energetic frame. Keep it
        # only when it is clearly above the noise floor so the 2-second gate,
        # rather than an absolute level, decides quality.
        candidate = int(np.argmax(energy_db))
        if energy_db[candidate] >= energy_threshold + 3.0:
            active[candidate] = True

    frame_length = frames.shape[1]
    frame_shift = max(1, int(round(sample_rate * config.frame_shift_ms / 1000.0)))
    active_indices = np.flatnonzero(active)
    effective_seconds = 0.0
    if active_indices.size:
        # Merge adjacent active frames and count actual frame coverage instead of
        # multiplying the frame count, which avoids over-counting one frame.
        splits = np.flatnonzero(np.diff(active_indices) > 1) + 1
        for run in np.split(active_indices, splits):
            if run.size:
                effective_seconds += (
                    (run[-1] - run[0]) * frame_shift + frame_length
                ) / float(sample_rate)

    edges = np.column_stack(
        (
            active_indices * frame_shift / float(sample_rate),
            (active_indices * frame_shift + frame_length) / float(sample_rate),
        )
    )
    return FrameInfo(
        energy_db=energy_db,
        zcr=zcr,
        active_mask=active,
        frame_edges=edges,
        effective_seconds=float(min(effective_seconds, samples.size / sample_rate)),
    )
