"""Validated configuration for the fused kernel."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import Any

import numpy as np

from .errors import ERR_CONFIG_INVALID, BusinessError


NORM_ALIASES = {
    "layernorm": "layernorm",
    "layer_norm": "layernorm",
    "ln": "layernorm",
    "rmsnorm": "rmsnorm",
    "rms_norm": "rmsnorm",
    "rms": "rmsnorm",
}

ACTIVATION_ALIASES = {
    "gelu": "gelu",
    "sigmoid": "sigmoid",
}

PRECISION_ALIASES = {
    "fp16": "fp16",
    "float16": "fp16",
    "half": "fp16",
    "bf16": "bf16",
    "bfloat16": "bf16",
}

DEFAULT_SAFE_BOUNDS = {
    "fp16": (-60000.0, 60000.0),
    "bf16": (-1.0e30, 1.0e30),
}


def _normalise_choice(value: str, aliases: dict[str, str], field: str) -> str:
    if not isinstance(value, str):
        raise BusinessError(
            ERR_CONFIG_INVALID,
            f"{field} must be a string",
            {"field": field, "value": repr(value)},
        )
    key = value.strip().lower()
    if key not in aliases:
        raise BusinessError(
            ERR_CONFIG_INVALID,
            f"unsupported {field}: {value!r}",
            {"field": field, "value": value, "allowed": sorted(set(aliases.values()))},
        )
    return aliases[key]


@dataclass(frozen=True)
class FusionConfig:
    """Numerical and scheduling policy for one normalization/activation layer.

    ``clamp_min``/``clamp_max`` apply to the affine result before activation.
    When omitted, a conservative dtype-specific finite working range is used.
    """

    norm_type: str = "layernorm"
    activation: str = "gelu"
    precision: str = "fp16"
    axis: int = -1
    chunk_size: int = 8
    eps: float = 1.0e-6
    rms_divisor_floor: float = 1.0e-4
    gelu_exp_floor: float = 1.0e-30
    clamp_min: float | None = None
    clamp_max: float | None = None
    anomaly_policy: str = "lenient"
    near_zero_variance: float = 1.0e-8
    gelu_mode: str = "tanh"

    def __post_init__(self) -> None:
        object.__setattr__(
            self, "norm_type", _normalise_choice(self.norm_type, NORM_ALIASES, "norm_type")
        )
        object.__setattr__(
            self,
            "activation",
            _normalise_choice(self.activation, ACTIVATION_ALIASES, "activation"),
        )
        object.__setattr__(
            self,
            "precision",
            _normalise_choice(self.precision, PRECISION_ALIASES, "precision"),
        )

        policy = str(self.anomaly_policy).strip().lower()
        if policy not in {"strict", "lenient"}:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "anomaly_policy must be 'strict' or 'lenient'",
                {"field": "anomaly_policy", "value": self.anomaly_policy},
            )
        object.__setattr__(self, "anomaly_policy", policy)

        gelu_mode = str(self.gelu_mode).strip().lower()
        if gelu_mode not in {"tanh", "exact"}:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "gelu_mode must be 'tanh' or 'exact'",
                {"field": "gelu_mode", "value": self.gelu_mode},
            )
        object.__setattr__(self, "gelu_mode", gelu_mode)

        if not -3 <= int(self.axis) <= 2:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "axis must address one dimension of a rank-3 tensor",
                {"field": "axis", "value": self.axis},
            )
        object.__setattr__(self, "axis", int(self.axis))

        if isinstance(self.chunk_size, bool) or int(self.chunk_size) <= 0:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "chunk_size must be a positive integer",
                {"field": "chunk_size", "value": self.chunk_size},
            )
        object.__setattr__(self, "chunk_size", int(self.chunk_size))

        for field in ("eps", "rms_divisor_floor", "gelu_exp_floor", "near_zero_variance"):
            value = float(getattr(self, field))
            if not np.isfinite(value) or value < 0.0:
                raise BusinessError(
                    ERR_CONFIG_INVALID,
                    f"{field} must be finite and non-negative",
                    {"field": field, "value": getattr(self, field)},
                )
            object.__setattr__(self, field, value)

        if self.gelu_exp_floor <= 0.0:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "gelu_exp_floor must be greater than zero",
                {"field": "gelu_exp_floor", "value": self.gelu_exp_floor},
            )

        lo, hi = self.resolved_clamp_bounds()
        if not np.isfinite(lo) or not np.isfinite(hi) or not lo < hi:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "clamp bounds must be finite and clamp_min < clamp_max",
                {"clamp_min": lo, "clamp_max": hi},
            )

        storage_max = float(np.finfo(np.float16).max) if self.precision == "fp16" else 3.3895313892515355e38
        if lo < -storage_max or hi > storage_max:
            raise BusinessError(
                ERR_CONFIG_INVALID,
                "clamp bounds must lie inside the selected precision's finite range",
                {
                    "precision": self.precision,
                    "clamp_min": lo,
                    "clamp_max": hi,
                    "storage_max": storage_max,
                },
            )

    @property
    def element_bytes(self) -> int:
        return 2

    @property
    def effective_axis(self) -> int:
        return self.axis % 3

    def resolved_clamp_bounds(self) -> tuple[float, float]:
        default_lo, default_hi = DEFAULT_SAFE_BOUNDS[self.precision]
        lo = default_lo if self.clamp_min is None else float(self.clamp_min)
        hi = default_hi if self.clamp_max is None else float(self.clamp_max)
        return lo, hi

    def with_precision(self, precision: str) -> "FusionConfig":
        return replace(self, precision=precision)

    def to_dict(self) -> dict[str, Any]:
        lo, hi = self.resolved_clamp_bounds()
        return {
            "activation": self.activation,
            "anomaly_policy": self.anomaly_policy,
            "axis": self.axis,
            "chunk_size": self.chunk_size,
            "clamp_max": hi,
            "clamp_min": lo,
            "eps": self.eps,
            "gelu_exp_floor": self.gelu_exp_floor,
            "gelu_mode": self.gelu_mode,
            "near_zero_variance": self.near_zero_variance,
            "norm_type": self.norm_type,
            "precision": self.precision,
            "rms_divisor_floor": self.rms_divisor_floor,
        }
