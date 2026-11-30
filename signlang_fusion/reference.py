"""Independent FP32 reference normalization + activation."""

from __future__ import annotations

import math

import numpy as np

from .config import FusionConfig
from .errors import (
    ERR_AFFINE_MISMATCH,
    ERR_INPUT_DEGENERATE,
    ERR_INPUT_NONFINITE,
    ERR_INVALID_RANK,
    BusinessError,
)


def _reference_gelu(values: np.ndarray, mode: str) -> np.ndarray:
    if mode == "exact":
        erf = np.vectorize(math.erf, otypes=[np.float32])
        return (
            np.float32(0.5)
            * values
            * (np.float32(1.0) + erf(values / np.float32(math.sqrt(2.0))))
        ).astype(np.float32, copy=False)

    bounded = np.clip(values, np.float32(-10.0), np.float32(10.0))
    inner = np.float32(0.7978845608028654) * (
        bounded
        + np.float32(0.044715) * np.float32(bounded * bounded * bounded)
    )
    approximate = (
        np.float32(0.5)
        * bounded
        * (np.float32(1.0) + np.tanh(inner).astype(np.float32, copy=False))
    )
    return np.where(
        values > np.float32(10.0),
        values,
        np.where(values < np.float32(-10.0), np.float32(0.0), approximate),
    ).astype(np.float32, copy=False)


def _reference_sigmoid(values: np.ndarray) -> np.ndarray:
    absolute = np.abs(values)
    exponent = np.exp(-absolute, dtype=np.float32)
    positive = np.float32(1.0) / (np.float32(1.0) + exponent)
    negative = exponent / (np.float32(1.0) + exponent)
    return np.where(values >= np.float32(0.0), positive, negative).astype(
        np.float32, copy=False
    )


def reference_norm_activation(
    x: np.ndarray,
    gamma: np.ndarray,
    beta: np.ndarray,
    config: FusionConfig,
) -> np.ndarray:
    """Elementwise FP32 reference with no low-precision storage round."""

    arr = np.asarray(x, dtype=np.float32)
    if arr.ndim != 3:
        raise BusinessError(
            ERR_INVALID_RANK,
            "reference input must be rank 3",
            {"shape": list(arr.shape)},
        )
    axis = config.effective_axis
    channels = int(arr.shape[axis])
    gamma_arr = np.asarray(gamma, dtype=np.float32)
    beta_arr = np.asarray(beta, dtype=np.float32)
    if gamma_arr.shape != (channels,) or beta_arr.shape != (channels,):
        raise BusinessError(
            ERR_AFFINE_MISMATCH,
            "reference gamma/beta must match the normalization axis",
            {
                "channels": channels,
                "gamma_shape": list(gamma_arr.shape),
                "beta_shape": list(beta_arr.shape),
            },
        )

    nonfinite = ~np.isfinite(arr)
    if np.any(nonfinite):
        if config.anomaly_policy == "strict":
            raise BusinessError(
                ERR_INPUT_NONFINITE,
                "reference input contains NaN or Inf under strict policy",
                {"nonfinite_value_count": int(np.count_nonzero(nonfinite))},
            )
        arr = arr.copy()
        arr[nonfinite] = np.float32(0.0)

    if config.norm_type == "layernorm":
        mean = np.mean(arr, axis=axis, keepdims=True, dtype=np.float32)
        centered = np.float32(arr - mean)
        variance = np.mean(
            centered * centered, axis=axis, keepdims=True, dtype=np.float32
        )
        if config.anomaly_policy == "strict":
            zero_rows = np.all(np.abs(arr) == 0.0, axis=axis)
            if np.any(zero_rows):
                first = np.argwhere(zero_rows)[0].tolist()
                raise BusinessError(
                    ERR_INPUT_DEGENERATE,
                    "reference found an all-zero row under strict policy",
                    {"first_row_index": first},
                )
        denominator = np.sqrt(
            variance + np.float32(config.eps), dtype=np.float32
        )
        denominator = np.maximum(
            denominator, np.float32(np.finfo(np.float32).tiny)
        )
        normalized = centered / denominator
    else:
        mean = np.mean(arr, axis=axis, keepdims=True, dtype=np.float32)
        centered = np.float32(arr - mean)
        variance = np.mean(
            centered * centered, axis=axis, keepdims=True, dtype=np.float32
        )
        mean_square = np.mean(
            np.float32(arr * arr), axis=axis, keepdims=True, dtype=np.float32
        )
        if config.anomaly_policy == "strict":
            near_zero = variance <= np.float32(config.near_zero_variance)
            if np.any(near_zero):
                first = np.argwhere(near_zero)[0].tolist()
                raise BusinessError(
                    ERR_INPUT_DEGENERATE,
                    "reference found a near-zero-variance row under strict policy",
                    {"first_row_index": first},
                )
        denominator = np.sqrt(
            mean_square + np.float32(config.eps), dtype=np.float32
        )
        denominator = np.maximum(
            denominator, np.float32(config.rms_divisor_floor)
        )
        denominator = np.maximum(
            denominator, np.float32(np.finfo(np.float32).tiny)
        )
        normalized = arr / denominator

    affine = np.float32(normalized * gamma_arr + beta_arr)
    clamp_min, clamp_max = config.resolved_clamp_bounds()
    affine = np.clip(
        affine,
        np.float32(clamp_min),
        np.float32(clamp_max),
        dtype=np.float32,
    )
    if config.activation == "gelu":
        return _reference_gelu(affine, config.gelu_mode)
    return _reference_sigmoid(affine)
