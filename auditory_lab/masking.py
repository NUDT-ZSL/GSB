"""Absolute, simultaneous, and temporal masking calculations."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

import numpy as np

from .bands import CriticalBand, band_assignment_matrix, bark


DEFAULT_ABSOLUTE_THRESHOLD_HZ: tuple[float, ...] = (
    20.0,
    50.0,
    100.0,
    200.0,
    400.0,
    800.0,
    1000.0,
    2000.0,
    4000.0,
    6000.0,
    8000.0,
    10000.0,
    12000.0,
    16000.0,
    20000.0,
    24000.0,
)
DEFAULT_ABSOLUTE_THRESHOLD_DB_SPL: tuple[float, ...] = (
    73.0,
    42.0,
    24.0,
    14.0,
    7.0,
    3.0,
    2.0,
    0.0,
    1.0,
    3.0,
    10.0,
    18.0,
    25.0,
    40.0,
    55.0,
    62.0,
)


@dataclass(frozen=True)
class MaskingModelConfig:
    """Serialisable parameters of the perceptual masking model."""

    version: str = "masking-v1"
    pre_masking_frames: int = 3
    post_masking_frames: int = 8
    pre_masking_decay_db_per_frame: float = 10.0
    post_masking_decay_db_per_frame: float = 6.0
    spread_self_db: float = 3.0
    spread_up_db_per_bark: float = 11.0
    spread_down_db_per_bark: float = 27.0
    spread_max_bark: float = 12.0
    full_scale_spl_db: float = 100.0
    reference_tolerance_db: float = 1e-8
    temporal_decay_tolerance_db: float = 0.1
    active_band_min_excess_db: float = 3.0
    abs_threshold_hz: tuple[float, ...] = DEFAULT_ABSOLUTE_THRESHOLD_HZ
    abs_threshold_db_spl: tuple[float, ...] = DEFAULT_ABSOLUTE_THRESHOLD_DB_SPL

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "MaskingModelConfig":
        if not isinstance(value, dict):
            raise ValueError("model parameters must be a JSON object")
        allowed = set(cls.__dataclass_fields__)
        unknown = sorted(set(value) - allowed)
        if unknown:
            raise ValueError(f"unknown masking model parameters: {unknown}")
        kwargs = dict(value)
        for name in ("abs_threshold_hz", "abs_threshold_db_spl"):
            if name in kwargs:
                kwargs[name] = tuple(float(item) for item in kwargs[name])
        config = cls(**kwargs)
        config.validate()
        return config

    def validate(self) -> None:
        if self.pre_masking_frames < 0 or self.post_masking_frames < 0:
            raise ValueError("temporal masking frame counts must be non-negative")
        if self.pre_masking_decay_db_per_frame <= 0:
            raise ValueError("pre-masking decay must be positive")
        if self.post_masking_decay_db_per_frame <= 0:
            raise ValueError("post-masking decay must be positive")
        if self.spread_up_db_per_bark <= 0 or self.spread_down_db_per_bark <= 0:
            raise ValueError("spread slopes must be positive")
        if self.spread_max_bark <= 0:
            raise ValueError("spread_max_bark must be positive")
        if len(self.abs_threshold_hz) != len(self.abs_threshold_db_spl):
            raise ValueError("absolute threshold table lengths must match")
        if len(self.abs_threshold_hz) < 2:
            raise ValueError("absolute threshold table needs at least two points")
        frequencies = np.asarray(self.abs_threshold_hz, dtype=np.float64)
        if np.any(np.diff(frequencies) <= 0):
            raise ValueError("absolute threshold frequencies must increase")

    def as_dict(self) -> dict[str, Any]:
        result = asdict(self)
        result["abs_threshold_hz"] = list(self.abs_threshold_hz)
        result["abs_threshold_db_spl"] = list(self.abs_threshold_db_spl)
        return result


def db_to_linear(value_db: np.ndarray | float) -> np.ndarray:
    return np.power(10.0, np.asarray(value_db, dtype=np.float64) / 10.0)


def linear_to_db(value: np.ndarray | float, floor_db: float = -300.0) -> np.ndarray:
    floor = 10.0 ** (floor_db / 10.0)
    return 10.0 * np.log10(np.maximum(np.asarray(value, dtype=np.float64), floor))


def absolute_threshold_db_spl(
    frequencies_hz: np.ndarray | float, model: MaskingModelConfig
) -> np.ndarray:
    """Interpolate the deterministic threshold-in-quiet table in log frequency."""

    frequencies = np.maximum(np.asarray(frequencies_hz, dtype=np.float64), 1.0)
    table_hz = np.asarray(model.abs_threshold_hz, dtype=np.float64)
    table_db = np.asarray(model.abs_threshold_db_spl, dtype=np.float64)
    return np.interp(
        np.log10(frequencies), np.log10(table_hz), table_db, left=table_db[0], right=table_db[-1]
    )


def spread_matrix(
    bands: list[CriticalBand], model: MaskingModelConfig
) -> np.ndarray:
    """Linear power spread matrix indexed ``[masker, target]``."""

    centers = np.asarray([band.center_hz for band in bands], dtype=np.float64)
    bark_positions = bark(centers)
    deltas = bark_positions[None, :] - bark_positions[:, None]
    attenuation_db = np.empty_like(deltas)
    self_mask = np.eye(len(bands), dtype=bool)
    attenuation_db[self_mask] = model.spread_self_db
    upward = (~self_mask) & (deltas >= 0.0)
    downward = (~self_mask) & (deltas < 0.0)
    attenuation_db[upward] = (
        model.spread_up_db_per_bark * np.abs(deltas[upward])
    )
    attenuation_db[downward] = (
        model.spread_down_db_per_bark * np.abs(deltas[downward])
    )
    attenuation_db = np.where(
        np.abs(deltas) > model.spread_max_bark,
        300.0,
        attenuation_db,
    )
    return np.power(10.0, -attenuation_db / 10.0)


def compute_masking(
    bin_power: np.ndarray,
    bin_frequencies_hz: np.ndarray,
    bands: list[CriticalBand],
    model: MaskingModelConfig,
) -> dict[str, np.ndarray | list[float]]:
    """Compute all masking components for every frame and critical band.

    Power dictionaries use full-scale-normalised units; ``*_db_spl`` arrays
    use the configured full-scale SPL calibration.
    """

    power = np.asarray(bin_power, dtype=np.float64)
    if power.ndim != 2 or power.shape[1] != len(bin_frequencies_hz):
        raise ValueError("bin_power must have shape (frames, transform bins)")
    assignment = band_assignment_matrix(bin_frequencies_hz, bands)
    band_energy = power @ assignment
    spl_scale = float(10.0 ** (model.full_scale_spl_db / 10.0))
    band_energy_spl = band_energy * spl_scale

    centers = np.asarray([band.center_hz for band in bands], dtype=np.float64)
    absolute_linear = db_to_linear(absolute_threshold_db_spl(centers, model))
    spread = spread_matrix(bands, model)

    simultaneous_linear = band_energy_spl @ spread

    temporal_source = np.zeros_like(band_energy_spl)
    frame_count = band_energy_spl.shape[0]
    destinations = np.arange(frame_count, dtype=np.int64)
    for offset in range(-model.pre_masking_frames, model.post_masking_frames + 1):
        if offset == 0:
            continue
        if offset < 0:
            decay_db = model.pre_masking_decay_db_per_frame * abs(offset)
            valid_destinations = destinations[destinations + offset >= 0]
            valid_sources = valid_destinations + offset
        else:
            decay_db = model.post_masking_decay_db_per_frame * offset
            valid_destinations = destinations[destinations + offset < frame_count]
            valid_sources = valid_destinations + offset
        if valid_destinations.size == 0:
            continue
        weight = float(10.0 ** (-decay_db / 10.0))
        temporal_source[valid_destinations] += weight * band_energy_spl[valid_sources]
    temporal_linear = temporal_source @ spread

    total_linear = (
        np.broadcast_to(absolute_linear, simultaneous_linear.shape)
        + simultaneous_linear
        + temporal_linear
    )

    return {
        "bin_frequencies_hz": np.asarray(bin_frequencies_hz, dtype=np.float64),
        "band_assignment": assignment,
        "band_energy_linear": band_energy,
        "band_energy_spl_linear": band_energy_spl,
        "band_energy_db_spl": linear_to_db(band_energy_spl),
        "absolute_threshold_linear": np.broadcast_to(
            absolute_linear, total_linear.shape
        ).copy(),
        "absolute_threshold_db_spl": np.broadcast_to(
            linear_to_db(absolute_linear), total_linear.shape
        ).copy(),
        "simultaneous_mask_linear": simultaneous_linear,
        "simultaneous_mask_db_spl": linear_to_db(simultaneous_linear),
        "temporal_mask_linear": temporal_linear,
        "temporal_mask_db_spl": linear_to_db(temporal_linear),
        "total_threshold_linear": total_linear,
        "total_threshold_db_spl": linear_to_db(total_linear),
        "spread_matrix_linear": spread,
    }

