"""Segmented RoPE configuration and frequency-band scaling.

The frequency of a channel pair is represented by its inverse-frequency
``base ** (-2 * pair_index / head_dim)``.  The pair groups in the leading
channels are protected: they always use the original base.  The remaining
groups use a scaled base.

For the default ``dynamic_ntk`` strategy the scaled base is

    base * (scaling_factor * target_context_length / original_train_length)
         ** (head_dim / (head_dim - 2))

which is the standard NTK-aware long-context scaling rule.  The formula is
also written into every emitted configuration so an independent calculator
can reproduce the angles exactly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
import math
from typing import Any, Mapping

import numpy as np

from .errors import RopeConfigError


SCALING_STRATEGIES = ("dynamic_ntk", "scale_only", "linear_context")


def _positive_int(value: Any) -> bool:
    return isinstance(value, (int, np.integer)) and not isinstance(value, bool) and int(value) > 0


@dataclass(frozen=True)
class RopeConfig:
    """Configuration for segmented frequency-band RoPE extrapolation."""

    original_train_length: int = 128
    target_context_length: int = 512
    scaling_factor: float = 2.0
    head_dim: int = 16
    channel_group_size: int = 2
    protected_group_count: int = 4
    base: float = 10000.0
    scaling_strategy: str = "dynamic_ntk"

    def __post_init__(self) -> None:
        validate_rope_config(self)

    @classmethod
    def from_dict(cls, values: Mapping[str, Any]) -> "RopeConfig":
        allowed = set(cls.__dataclass_fields__)
        unknown = sorted(set(values) - allowed)
        if unknown:
            raise RopeConfigError(unknown[0], "unknown configuration field")
        return cls(**dict(values))

    def as_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data.update(
            {
                "scaled_base": scaled_base(self),
                "num_channel_groups": self.num_channel_groups,
                "grouping_unit": "channel_pair",
                "formula": formula_string(self),
            }
        )
        return data

    @property
    def num_channel_groups(self) -> int:
        return int(self.head_dim) // int(self.channel_group_size)

    @property
    def scaled_group_count(self) -> int:
        return self.num_channel_groups - int(self.protected_group_count)


def validate_rope_config(config: RopeConfig) -> None:
    """Validate a configuration, raising ``E_ROPE_CFG`` on the bad field."""

    if not _positive_int(config.original_train_length):
        raise RopeConfigError(
            "original_train_length", "must be a positive integer"
        )
    if not _positive_int(config.target_context_length):
        raise RopeConfigError(
            "target_context_length", "must be a positive integer"
        )
    if int(config.target_context_length) < int(config.original_train_length):
        raise RopeConfigError(
            "target_context_length",
            "must be greater than or equal to original_train_length",
        )

    factor = config.scaling_factor
    if isinstance(factor, bool) or not isinstance(factor, (int, float, np.floating, np.integer)):
        raise RopeConfigError("scaling_factor", "must be a positive finite number")
    factor = float(factor)
    if not math.isfinite(factor) or factor <= 0.0:
        raise RopeConfigError("scaling_factor", "must be a positive finite number")

    if not _positive_int(config.head_dim):
        raise RopeConfigError("head_dim", "must be a positive integer")
    head_dim = int(config.head_dim)
    if head_dim % 2 != 0:
        raise RopeConfigError("head_dim", "must be even so channels form rotation pairs")

    if not _positive_int(config.channel_group_size):
        raise RopeConfigError("channel_group_size", "must be a positive integer")
    group_size = int(config.channel_group_size)
    if group_size > head_dim:
        raise RopeConfigError(
            "channel_group_size", "must not exceed head_dim"
        )
    if head_dim % group_size != 0:
        raise RopeConfigError(
            "channel_group_size", "must divide head_dim exactly"
        )

    n_groups = head_dim // group_size
    protected = config.protected_group_count
    if isinstance(protected, bool) or not isinstance(protected, (int, np.integer)):
        raise RopeConfigError(
            "protected_group_count", "must be an integer"
        )
    if int(protected) < 0 or int(protected) > n_groups:
        raise RopeConfigError(
            "protected_group_count",
            f"must be between 0 and {n_groups}",
        )

    base = config.base
    if isinstance(base, bool) or not isinstance(base, (int, float, np.floating, np.integer)):
        raise RopeConfigError("base", "must be a positive finite number")
    if not math.isfinite(float(base)) or float(base) <= 0.0:
        raise RopeConfigError("base", "must be a positive finite number")

    if config.scaling_strategy not in SCALING_STRATEGIES:
        raise RopeConfigError(
            "scaling_strategy",
            f"must be one of {', '.join(SCALING_STRATEGIES)}",
        )


def check_rope_config(values: Mapping[str, Any] | RopeConfig) -> dict[str, Any]:
    """Non-raising validation helper suitable for CLI/API callers."""

    try:
        config = values if isinstance(values, RopeConfig) else RopeConfig.from_dict(values)
        validate_rope_config(config)
    except RopeConfigError as exc:
        return exc.as_dict()
    return {"ok": True, "config": config.as_dict()}


def build_rope_config(
    values: Mapping[str, Any] | None = None, **overrides: Any
) -> RopeConfig:
    """Build and validate a config from a mapping and/or keyword overrides."""

    data = dict(values or {})
    data.update(overrides)
    return RopeConfig.from_dict(data)


def scaled_base(config: RopeConfig) -> float:
    """Return the base used by the extrapolation channel groups."""

    d = int(config.head_dim)
    ratio = float(config.target_context_length) / float(config.original_train_length)
    factor = float(config.scaling_factor)
    if config.scaling_strategy == "dynamic_ntk":
        exponent = d / (d - 2) if d > 2 else 1.0
        return float(config.base) * float((factor * ratio) ** exponent)
    if config.scaling_strategy == "scale_only":
        return float(config.base) * factor
    if config.scaling_strategy == "linear_context":
        return float(config.base) * factor * ratio
    raise RopeConfigError("scaling_strategy", "unknown scaling strategy")


def formula_string(config: RopeConfig) -> str:
    if config.scaling_strategy == "dynamic_ntk":
        exponent = "head_dim / (head_dim - 2)"
        right = (
            "(scaling_factor * target_context_length / original_train_length)"
            f" ** ({exponent})"
        )
        right = right.replace("head_dim", str(config.head_dim))
        return f"base * {right}"
    if config.scaling_strategy == "scale_only":
        return "base * scaling_factor"
    if config.scaling_strategy == "linear_context":
        right = "scaling_factor * target_context_length / original_train_length"
        return f"base * ({right})"
    return "unknown"


def pair_group_indices(config: RopeConfig) -> np.ndarray:
    """Map every rotation channel pair to its configured channel group."""

    pair_channels = np.arange(int(config.head_dim) // 2, dtype=np.int64) * 2
    return pair_channels // int(config.channel_group_size)


def pair_is_protected(config: RopeConfig) -> np.ndarray:
    return pair_group_indices(config) < int(config.protected_group_count)


def pair_frequency_bases(config: RopeConfig) -> np.ndarray:
    """Base per rotation pair, with protected groups kept at the original base."""

    bases = np.full(int(config.head_dim) // 2, float(config.base), dtype=np.float64)
    bases[~pair_is_protected(config)] = scaled_base(config)
    return bases


def pair_inverse_frequencies(config: RopeConfig) -> np.ndarray:
    pair_index = np.arange(int(config.head_dim) // 2, dtype=np.float64)
    bases = pair_frequency_bases(config)
    return np.power(bases, -2.0 * pair_index / float(config.head_dim))


def original_inverse_frequencies(config: RopeConfig) -> np.ndarray:
    pair_index = np.arange(int(config.head_dim) // 2, dtype=np.float64)
    return np.power(float(config.base), -2.0 * pair_index / float(config.head_dim))


def frequency_base_records(
    config: RopeConfig, layer_count: int, head_count: int
) -> list[dict[str, Any]]:
    """Per-layer/head/pair frequency bases for the evidence CSV."""

    records: list[dict[str, Any]] = []
    bases = pair_frequency_bases(config)
    groups = pair_group_indices(config)
    protected = pair_is_protected(config)
    inverse = np.power(bases, -2.0 * np.arange(len(bases)) / float(config.head_dim))
    for layer in range(int(layer_count)):
        for head in range(int(head_count)):
            for pair, value in enumerate(bases):
                records.append(
                    {
                        "layer": layer,
                        "head": head,
                        "channel_pair": pair,
                        "channel_even": pair * 2,
                        "channel_odd": pair * 2 + 1,
                        "frequency_group": int(groups[pair]),
                        "segment": "short_protected" if protected[pair] else "long_extrapolation",
                        "base": float(value),
                        "inverse_frequency": float(inverse[pair]),
                    }
                )
    return records
