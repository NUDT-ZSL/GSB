"""Fused normalization + activation forward path."""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

import numpy as np

from .activations import apply_activation
from .config import FusionConfig
from .errors import (
    ERR_AFFINE_MISMATCH,
    ERR_CONFIG_INVALID,
    ERR_INVALID_RANK,
    ERR_SHAPE_MISMATCH,
    BusinessError,
)
from .lowp import as_float32, quantize_for_storage, storage_dtype_name
from .scheduler import ChunkSchedule
from .stats import RowStatistics, compute_row_statistics


@dataclass
class KernelResult:
    output: np.ndarray
    stats: RowStatistics
    config: FusionConfig
    schedule: ChunkSchedule
    clamp_hits: int
    activation_exp_floor_hits: int
    storage_saturation_count: int
    intermediate_write_bytes: int
    intermediate_read_bytes: int
    _input_transfer_elements: int
    _output_transfer_elements: int
    _element_bytes: int

    @property
    def values_fp32(self) -> np.ndarray:
        return as_float32(self.output)

    @property
    def input_read_bytes(self) -> int:
        return int(self._input_transfer_elements * self._element_bytes)

    @property
    def output_write_bytes(self) -> int:
        return int(self._output_transfer_elements * self._element_bytes)

    @property
    def total_transfer_bytes(self) -> int:
        return (
            self.input_read_bytes
            + self.intermediate_write_bytes
            + self.intermediate_read_bytes
            + self.output_write_bytes
        )

    @property
    def nbytes(self) -> int:
        return int(self.output.size * self.config.element_bytes)

    @property
    def storage_dtype(self) -> str:
        return storage_dtype_name(self.config.precision)

    def to_dict(self) -> dict[str, Any]:
        return {
            "clamp_hits": self.clamp_hits,
            "intermediate_read_bytes": self.intermediate_read_bytes,
            "intermediate_write_bytes": self.intermediate_write_bytes,
            "input_read_bytes": self.input_read_bytes,
            "output_dtype": str(self.output.dtype),
            "output_shape": list(self.output.shape),
            "output_write_bytes": self.output_write_bytes,
            "activation_exp_floor_hits": self.activation_exp_floor_hits,
            "storage_dtype": self.storage_dtype,
            "storage_bytes": self.nbytes,
            "storage_saturation_count": self.storage_saturation_count,
            "stats": self.stats.summary(),
            "total_transfer_bytes": self.total_transfer_bytes,
        }


@dataclass
class FusedResult(KernelResult):
    """Fused kernel result.  No normalized global buffer is allocated."""


@dataclass
class UnfusedResult(KernelResult):
    """Two-pass result used as the pre-fusion deployment baseline."""

    normalized_intermediate: np.ndarray | None = None


def _validate_and_prepare(
    x: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    config: FusionConfig,
    schedule: ChunkSchedule | None,
) -> tuple[np.ndarray, np.ndarray, np.ndarray, ChunkSchedule, int]:
    if not isinstance(x, np.ndarray):
        x = np.asarray(x)
    if x.ndim != 3:
        raise BusinessError(
            ERR_INVALID_RANK,
            "input must be rank 3 [batch, frames, channels]",
            {"shape": list(x.shape)},
        )
    axis = config.effective_axis
    channels = int(x.shape[axis])
    if channels <= 0:
        raise BusinessError(
            ERR_SHAPE_MISMATCH,
            "normalization axis must contain at least one channel",
            {"shape": list(x.shape), "axis": axis},
        )

    gamma_arr = np.asarray(gamma, dtype=np.float32)
    beta_arr = np.asarray(beta, dtype=np.float32)
    if gamma_arr.ndim != 1 or beta_arr.ndim != 1:
        raise BusinessError(
            ERR_AFFINE_MISMATCH,
            "gamma and beta must be rank-1",
            {"gamma_shape": list(gamma_arr.shape), "beta_shape": list(beta_arr.shape)},
        )
    if gamma_arr.size != channels or beta_arr.size != channels:
        raise BusinessError(
            ERR_AFFINE_MISMATCH,
            "gamma/beta length must match the normalization axis",
            {
                "channels": channels,
                "gamma_size": int(gamma_arr.size),
                "beta_size": int(beta_arr.size),
            },
        )

    if schedule is None:
        schedule = ChunkSchedule(
            chunk_size=config.chunk_size,
            expected_channels=channels,
            chunk_count=math.ceil(channels / config.chunk_size),
            expected_shape=tuple(int(v) for v in x.shape),
        )
    else:
        if schedule.chunk_size != config.chunk_size:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "schedule.chunk_size and config.chunk_size disagree",
                {
                    "schedule_chunk_size": schedule.chunk_size,
                    "config_chunk_size": config.chunk_size,
                },
            )
        schedule.validate_shape(tuple(int(v) for v in x.shape), axis)

    if schedule.chunk_size > channels:
        raise BusinessError(
            ERR_SHAPE_MISMATCH,
            "chunk_size cannot exceed the normalization axis length",
            {"chunk_size": schedule.chunk_size, "channels": channels},
        )
    schedule.validate_channels(channels)

    work = np.moveaxis(np.asarray(x, dtype=np.float32), axis, -1)
    return work, gamma_arr, beta_arr, schedule, axis


def _clamp_affine(
    affine: np.ndarray, config: FusionConfig
) -> tuple[np.ndarray, int]:
    clamp_min, clamp_max = config.resolved_clamp_bounds()
    hits = int(
        np.count_nonzero(
            (affine < np.float32(clamp_min)) | (affine > np.float32(clamp_max))
        )
    )
    return (
        np.clip(
            affine,
            np.float32(clamp_min),
            np.float32(clamp_max),
            dtype=np.float32,
        ),
        hits,
    )


def _activate(
    affine: np.ndarray, config: FusionConfig
) -> tuple[np.ndarray, int]:
    return apply_activation(
        affine,
        config.activation,
        gelu_mode=config.gelu_mode,
        exp_floor=config.gelu_exp_floor,
    )


def _normalisation_denominators(stats: RowStatistics, config: FusionConfig) -> np.ndarray:
    eps = np.float32(config.eps)
    if config.norm_type == "layernorm":
        denominators = np.sqrt(stats.canonical_variances + eps, dtype=np.float32)
    else:
        denominators = np.sqrt(stats.canonical_mean_squares + eps, dtype=np.float32)
        denominators = np.maximum(
            denominators, np.float32(config.rms_divisor_floor)
        )
    denominators = np.maximum(
        denominators, np.float32(np.finfo(np.float32).tiny)
    )
    return denominators.astype(np.float32, copy=False)


def fused_norm_activation(
    x: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    config: FusionConfig,
    schedule: ChunkSchedule | None = None,
) -> FusedResult:
    """Run one statistics read and one fused normalization/activation epilogue."""

    moved, gamma_arr, beta_arr, schedule, original_axis = _validate_and_prepare(
        x, gamma, beta, config, schedule
    )
    batch_size, frame_count, channels = moved.shape
    stats = compute_row_statistics(
        moved,
        batch_size=batch_size,
        frame_count=frame_count,
        channels=channels,
        chunk_size=schedule.chunk_size,
        anomaly_policy=config.anomaly_policy,
        near_zero_variance=config.near_zero_variance,
    )
    denominators = _normalisation_denominators(stats, config)

    output_dtype = np.float16 if config.precision == "fp16" else np.float32
    output_flat = np.empty(
        (batch_size * frame_count, channels), dtype=output_dtype
    )
    clamp_hits = 0
    exp_floor_hits = 0
    saturation_count = 0
    means = stats.canonical_means[:, None]
    inverse_denominators = np.float32(1.0) / denominators[:, None]
    for start in range(0, channels, schedule.chunk_size):
        stop = min(start + schedule.chunk_size, channels)
        block = stats.working_rows[:, start:stop]
        if config.norm_type == "layernorm":
            normalized = np.float32(block - means) * inverse_denominators
        else:
            normalized = np.float32(block * inverse_denominators)
        affine = np.float32(
            normalized * gamma_arr[None, start:stop]
            + beta_arr[None, start:stop]
        )
        affine, hits = _clamp_affine(affine, config)
        clamp_hits += hits
        activated, floor_hits = _activate(affine, config)
        exp_floor_hits += floor_hits
        stored_chunk, chunk_saturation = quantize_for_storage(
            activated, config.precision
        )
        saturation_count += chunk_saturation
        output_flat[:, start:stop] = stored_chunk

    stored = output_flat.reshape(batch_size, frame_count, channels)
    output = np.moveaxis(stored, -1, original_axis)
    element_bytes = config.element_bytes
    input_elements = int(moved.size)
    return FusedResult(
        output=output,
        stats=stats,
        config=config,
        schedule=schedule,
        clamp_hits=clamp_hits,
        activation_exp_floor_hits=exp_floor_hits,
        storage_saturation_count=saturation_count,
        intermediate_write_bytes=0,
        intermediate_read_bytes=0,
        _input_transfer_elements=input_elements * 2,
        _output_transfer_elements=input_elements,
        _element_bytes=element_bytes,
    )


def unfused_norm_activation(
    x: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    config: FusionConfig,
    schedule: ChunkSchedule | None = None,
) -> UnfusedResult:
    """Two global-memory passes: normalization writes a low-precision buffer,
    then activation reads it and writes the low-precision output.
    """

    moved, gamma_arr, beta_arr, schedule, original_axis = _validate_and_prepare(
        x, gamma, beta, config, schedule
    )
    batch_size, frame_count, channels = moved.shape
    stats = compute_row_statistics(
        moved,
        batch_size=batch_size,
        frame_count=frame_count,
        channels=channels,
        chunk_size=schedule.chunk_size,
        anomaly_policy=config.anomaly_policy,
        near_zero_variance=config.near_zero_variance,
    )
    denominators = _normalisation_denominators(stats, config)
    normalized_flat = np.empty(
        (batch_size * frame_count, channels), dtype=np.float32
    )
    clamp_hits = 0

    means = stats.canonical_means[:, None]
    inverse_denominators = np.float32(1.0) / denominators[:, None]
    for start in range(0, channels, schedule.chunk_size):
        stop = min(start + schedule.chunk_size, channels)
        block = stats.working_rows[:, start:stop]
        if config.norm_type == "layernorm":
            normalized = np.float32(block - means) * inverse_denominators
        else:
            normalized = np.float32(block * inverse_denominators)
        affine = np.float32(
            normalized * gamma_arr[None, start:stop]
            + beta_arr[None, start:stop]
        )
        affine, hits = _clamp_affine(affine, config)
        clamp_hits += hits
        normalized_flat[:, start:stop] = affine

    normalized_lowp, normalized_saturation = quantize_for_storage(
        normalized_flat.reshape(batch_size, frame_count, channels),
        config.precision,
    )
    normalized_fp32 = as_float32(normalized_lowp).reshape(
        batch_size * frame_count, channels
    )
    output_dtype = np.float16 if config.precision == "fp16" else np.float32
    activated_flat = np.empty(
        (batch_size * frame_count, channels), dtype=output_dtype
    )
    exp_floor_hits = 0
    output_saturation = 0
    for start in range(0, channels, schedule.chunk_size):
        stop = min(start + schedule.chunk_size, channels)
        activated, floor_hits = _activate(
            normalized_fp32[:, start:stop], config
        )
        exp_floor_hits += floor_hits
        stored_chunk, chunk_saturation = quantize_for_storage(
            activated, config.precision
        )
        output_saturation += chunk_saturation
        activated_flat[:, start:stop] = stored_chunk

    stored = activated_flat.reshape(batch_size, frame_count, channels)
    output = np.moveaxis(stored, -1, original_axis)
    normalized_intermediate = np.moveaxis(normalized_lowp, -1, original_axis)
    element_bytes = config.element_bytes
    input_elements = int(moved.size)
    return UnfusedResult(
        output=output,
        stats=stats,
        config=config,
        schedule=schedule,
        clamp_hits=clamp_hits,
        activation_exp_floor_hits=exp_floor_hits,
        storage_saturation_count=output_saturation + normalized_saturation,
        intermediate_write_bytes=input_elements * element_bytes,
        intermediate_read_bytes=input_elements * element_bytes,
        normalized_intermediate=normalized_intermediate,
        _input_transfer_elements=input_elements * 2,
        _output_transfer_elements=input_elements,
        _element_bytes=element_bytes,
    )
