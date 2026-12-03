"""Independent scalar reference implementation of the masking model.

The main implementation vectorises frame/band operations.  This module instead
uses explicit Python loops over bins, frames, masker bands, and temporal
neighbours.  It shares the same documented model parameters but not the main
masking execution path.
"""

from __future__ import annotations

import numpy as np

from .bands import CriticalBand
from .masking import MaskingModelConfig


def _local_bark(frequency_hz: float) -> float:
    return 6.0 * np.arcsinh(max(frequency_hz, 1.0) / 600.0)


def _local_absolute_threshold_db(
    frequency_hz: float, model: MaskingModelConfig
) -> float:
    log_f = np.log10(max(frequency_hz, 1.0))
    table_log_hz = np.log10(np.asarray(model.abs_threshold_hz, dtype=np.float64))
    table_db = np.asarray(model.abs_threshold_db_spl, dtype=np.float64)
    return float(np.interp(log_f, table_log_hz, table_db))


def _local_spread_factor(
    masker: CriticalBand,
    target: CriticalBand,
    model: MaskingModelConfig,
) -> float:
    if masker.index == target.index:
        attenuation_db = model.spread_self_db
    else:
        delta = _local_bark(target.center_hz) - _local_bark(masker.center_hz)
        if abs(delta) > model.spread_max_bark:
            return 0.0
        if delta >= 0.0:
            attenuation_db = model.spread_up_db_per_bark * abs(delta)
        else:
            attenuation_db = model.spread_down_db_per_bark * abs(delta)
    return float(10.0 ** (-attenuation_db / 10.0))


def reference_masking(
    bin_power: np.ndarray,
    bin_frequencies_hz: np.ndarray,
    bands: list[CriticalBand],
    model: MaskingModelConfig,
) -> dict[str, np.ndarray]:
    """Compute thresholds and over-threshold marks using scalar loops."""

    power = np.asarray(bin_power, dtype=np.float64)
    frame_count, bin_count = power.shape
    band_count = len(bands)
    spl_scale = float(10.0 ** (model.full_scale_spl_db / 10.0))
    band_energy = np.zeros((frame_count, band_count), dtype=np.float64)
    absolute = np.zeros(band_count, dtype=np.float64)
    for band in bands:
        absolute[band.index] = 10.0 ** (
            _local_absolute_threshold_db(band.center_hz, model) / 10.0
        )
        for index in band.bin_indices:
            band_energy[:, band.index] += power[:, index]
    band_energy_spl = band_energy * spl_scale

    temporal_energy_spl = np.zeros_like(band_energy_spl)
    for target_frame in range(frame_count):
        for offset in range(-model.pre_masking_frames, model.post_masking_frames + 1):
            if offset == 0:
                continue
            source_frame = target_frame + offset
            if source_frame < 0 or source_frame >= frame_count:
                continue
            if offset < 0:
                decay_db = model.pre_masking_decay_db_per_frame * abs(offset)
            else:
                decay_db = model.post_masking_decay_db_per_frame * offset
            weight = 10.0 ** (-decay_db / 10.0)
            for band in range(band_count):
                temporal_energy_spl[target_frame, band] += (
                    weight * band_energy_spl[source_frame, band]
                )

    simultaneous = np.zeros_like(band_energy_spl)
    temporal_mask = np.zeros_like(band_energy_spl)
    for frame in range(frame_count):
        for target in bands:
            simultaneous_sum = 0.0
            temporal_sum = 0.0
            for masker in bands:
                factor = _local_spread_factor(masker, target, model)
                simultaneous_sum += (
                    band_energy_spl[frame, masker.index] * factor
                )
                temporal_sum += (
                    temporal_energy_spl[frame, masker.index] * factor
                )
            simultaneous[frame, target.index] = simultaneous_sum
            temporal_mask[frame, target.index] = temporal_sum

    total = (
        absolute[None, :]
        + simultaneous
        + temporal_mask
    )
    return {
        "band_energy_linear": band_energy,
        "band_energy_spl_linear": band_energy_spl,
        "absolute_threshold_linear": np.broadcast_to(
            absolute[None, :], total.shape
        ).copy(),
        "simultaneous_mask_linear": simultaneous,
        "temporal_mask_linear": temporal_mask,
        "total_threshold_linear": total,
        "total_threshold_db_spl": 10.0
        * np.log10(np.maximum(total, 1e-300)),
        "absolute_threshold_db_spl": np.broadcast_to(
            10.0 * np.log10(np.maximum(absolute, 1e-300)), total.shape
        ).copy(),
    }


def compare_masking(
    main: dict[str, np.ndarray],
    reference: dict[str, np.ndarray],
    noise_linear_spl: np.ndarray,
    tolerance_db: float,
) -> dict:
    """Compare thresholds and audible-band flags item by item."""

    main_db = np.asarray(main["total_threshold_db_spl"], dtype=np.float64)
    reference_db = np.asarray(reference["total_threshold_db_spl"], dtype=np.float64)
    if main_db.shape != reference_db.shape:
        raise ValueError("main and reference threshold shapes differ")
    absolute_error = np.abs(main_db - reference_db)
    main_above = noise_linear_spl > np.asarray(
        main["total_threshold_linear"], dtype=np.float64
    ) * (1.0 + 1e-12)
    reference_above = noise_linear_spl > np.asarray(
        reference["total_threshold_linear"], dtype=np.float64
    ) * (1.0 + 1e-12)
    mismatch = main_above != reference_above

    frame_max = absolute_error.max(axis=1) if absolute_error.size else np.zeros(0)
    frame_mean = absolute_error.mean(axis=1) if absolute_error.size else np.zeros(0)
    exceeding_frames = [
        {
            "frame": int(frame),
            "max_abs_error_db": float(frame_max[frame]),
            "mean_abs_error_db": float(frame_mean[frame]),
        }
        for frame in np.flatnonzero(frame_max > tolerance_db)
    ]
    mismatched_bands = [
        {
            "frame": int(frame),
            "band": int(band),
            "main_over_threshold": bool(main_above[frame, band]),
            "reference_over_threshold": bool(reference_above[frame, band]),
            "main_threshold_db_spl": float(main_db[frame, band]),
            "reference_threshold_db_spl": float(reference_db[frame, band]),
        }
        for frame, band in zip(*np.nonzero(mismatch), strict=False)
    ]
    return {
        "tolerance_db": float(tolerance_db),
        "max_abs_error_db": float(absolute_error.max()) if absolute_error.size else 0.0,
        "mean_abs_error_db": float(absolute_error.mean()) if absolute_error.size else 0.0,
        "frames_exceeding_tolerance_count": len(exceeding_frames),
        "frames_exceeding_tolerance": exceeding_frames,
        "threshold_mismatch_band_count": len(mismatched_bands),
        "threshold_mismatch_bands": mismatched_bands,
        "passed": not exceeding_frames and not mismatched_bands,
        "frame_max_abs_error_db": frame_max,
        "frame_mean_abs_error_db": frame_mean,
        "main_over_threshold": main_above,
        "reference_over_threshold": reference_above,
        "threshold_mismatch": mismatch,
    }

