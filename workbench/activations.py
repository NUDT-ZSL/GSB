"""Activation kernels with retained intermediates."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


_ERF = np.frompyfunc(math.erf, 1, 1)


@dataclass(slots=True)
class ActivationTrace:
    """Activation output plus the retained element-wise intermediates."""

    output: np.ndarray
    intermediates: dict[str, np.ndarray]

    @property
    def intermediate_write_bytes(self) -> int:
        return int(sum(value.nbytes for value in self.intermediates.values()))


def _erf_array(values: np.ndarray) -> np.ndarray:
    return np.asarray(_ERF(values), dtype=np.float64)


def apply_activation(values: np.ndarray, activation: str) -> ActivationTrace:
    """Apply the configured pointwise activation and retain every intermediate."""

    x = np.asarray(values, dtype=np.float64)
    if activation == "relu":
        positive_mask = x > 0.0
        output = np.where(positive_mask, x, 0.0)
        return ActivationTrace(
            output=np.asarray(output, dtype=np.float64),
            intermediates={"positive_mask": positive_mask},
        )

    if activation == "gelu":
        scaled_input = x / math.sqrt(2.0)
        erf_scaled = _erf_array(scaled_input)
        cdf = 0.5 * (1.0 + erf_scaled)
        output = x * cdf
        return ActivationTrace(
            output=np.asarray(output, dtype=np.float64),
            intermediates={
                "scaled_input": np.asarray(scaled_input, dtype=np.float64),
                "erf_scaled": np.asarray(erf_scaled, dtype=np.float64),
                "cdf": np.asarray(cdf, dtype=np.float64),
            },
        )

    raise ValueError(f"unsupported activation: {activation!r}")


def whole_activation_reference(values: np.ndarray, activation: str) -> np.ndarray:
    """Independent whole-tensor reference implementation.

    The arithmetic is intentionally kept separate from the chunked path so a
    segmentation error cannot silently affect both implementations.
    """

    x = np.asarray(values, dtype=np.float64)
    if activation == "relu":
        reference = np.empty_like(x, dtype=np.float64)
        for index in np.ndindex(x.shape):
            value = x[index]
            reference[index] = value if value > 0.0 else 0.0
        return reference

    if activation == "gelu":
        reference = np.empty_like(x, dtype=np.float64)
        denominator = math.sqrt(2.0)
        for index in np.ndindex(x.shape):
            value = x[index]
            erf_scaled = math.erf(float(value) / denominator)
            cdf = 0.5 * (1.0 + erf_scaled)
            reference[index] = value * cdf
        return reference

    raise ValueError(f"unsupported activation: {activation!r}")


def serializable_intermediates(trace: ActivationTrace) -> dict:
    payload: dict = {}
    for name, values in trace.intermediates.items():
        if values.dtype == np.bool_:
            payload[name] = values.tolist()
        else:
            payload[name] = np.asarray(values, dtype=np.float64).tolist()
    return payload
