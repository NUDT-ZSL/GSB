"""Numerically protected activation kernels."""

from __future__ import annotations

import math

import numpy as np


_GELU_TANH_COEFF = np.float32(0.7978845608028654)
_GELU_CUBIC_COEFF = np.float32(0.044715)


def _stable_tanh_from_exp(values: np.ndarray, exp_floor: float) -> tuple[np.ndarray, int]:
    """tanh implemented through exp(-2|x|), with a positive lower bound."""

    absolute = np.abs(values)
    with np.errstate(under="ignore", over="ignore", invalid="ignore"):
        exp_term = np.exp(np.float32(-2.0) * absolute, dtype=np.float32)
    floored = np.maximum(exp_term, np.float32(exp_floor))
    floor_hits = int(np.count_nonzero(exp_term < np.float32(exp_floor)))
    magnitude = (np.float32(1.0) - floored) / (np.float32(1.0) + floored)
    signed = np.copysign(magnitude, values).astype(np.float32, copy=False)
    return signed, floor_hits


def gelu_tanh(values: np.ndarray, exp_floor: float) -> tuple[np.ndarray, int]:
    """Stable tanh-approximation GELU.

    Values outside [-10, 10] are already in the saturated GELU tail and are
    evaluated analytically to avoid a cubic overflow in FP32.
    """

    arr = np.asarray(values, dtype=np.float32)
    bounded = np.clip(arr, np.float32(-10.0), np.float32(10.0))
    inner = _GELU_TANH_COEFF * (
        bounded + _GELU_CUBIC_COEFF * np.float32(bounded * bounded * bounded)
    )
    tanh_inner, floor_hits = _stable_tanh_from_exp(inner, exp_floor)
    approximate = np.float32(0.5) * bounded * (np.float32(1.0) + tanh_inner)
    output = np.where(
        arr > np.float32(10.0),
        arr,
        np.where(arr < np.float32(-10.0), np.float32(0.0), approximate),
    )
    return output.astype(np.float32, copy=False), floor_hits


def gelu_exact(values: np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float32)
    erf = np.vectorize(math.erf, otypes=[np.float32])
    return (
        np.float32(0.5)
        * arr
        * (np.float32(1.0) + erf(arr / np.float32(math.sqrt(2.0))))
    ).astype(np.float32, copy=False)


def sigmoid(values: np.ndarray, exp_floor: float) -> tuple[np.ndarray, int]:
    arr = np.asarray(values, dtype=np.float32)
    absolute = np.abs(arr)
    with np.errstate(under="ignore", over="ignore", invalid="ignore"):
        exp_term = np.exp(-absolute, dtype=np.float32)
    floored = np.maximum(exp_term, np.float32(exp_floor))
    floor_hits = int(np.count_nonzero(exp_term < np.float32(exp_floor)))
    positive = np.float32(1.0) / (np.float32(1.0) + floored)
    negative = floored / (np.float32(1.0) + floored)
    output = np.where(arr >= np.float32(0.0), positive, negative)
    return output.astype(np.float32, copy=False), floor_hits


def apply_activation(
    values: np.ndarray,
    activation: str,
    *,
    gelu_mode: str = "tanh",
    exp_floor: float = 1.0e-30,
) -> tuple[np.ndarray, int]:
    if activation == "gelu":
        if gelu_mode == "exact":
            return gelu_exact(values), 0
        return gelu_tanh(values, exp_floor)
    if activation == "sigmoid":
        return sigmoid(values, exp_floor)
    raise AssertionError(f"unreachable activation: {activation}")


def softmax(values: np.ndarray) -> np.ndarray:
    arr = np.asarray(values, dtype=np.float32)
    shifted = arr - np.max(arr, axis=-1, keepdims=True, initial=np.float32(0.0))
    exponent = np.exp(shifted, dtype=np.float32)
    return (exponent / np.sum(exponent, axis=-1, keepdims=True)).astype(
        np.float32, copy=False
    )
