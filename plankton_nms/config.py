"""Configuration parsing and validation.

All public entry points use the same validation path so that a missing or
invalid configuration item is reported as E_CONFIG before any output file or
SQLite transaction is touched.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

DEFAULT_SEED = 20261204


class ConfigError(ValueError):
    """A readable, machine-checkable configuration failure."""

    code = "E_CONFIG"

    def __init__(self, config_key: str, message: str, value: Any = None):
        self.config_key = config_key
        self.message = message
        self.value = value
        super().__init__(message)

    def as_dict(self) -> dict[str, Any]:
        result: dict[str, Any] = {
            "code": self.code,
            "config_key": self.config_key,
            "message": self.message,
        }
        if self.value is not None:
            result["value"] = self.value
        return result


@dataclass(frozen=True)
class RunConfig:
    seed: int
    iou_threshold: float
    confidence_min: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "iou_threshold": self.iou_threshold,
            "confidence_min": self.confidence_min,
        }


def _coerce_float(value: Any, key: str) -> float:
    if value is None:
        raise ConfigError(key, f'Required configuration item "{key}" is missing.')
    if isinstance(value, bool):
        raise ConfigError(key, f'Configuration item "{key}" must be numeric.', value)
    try:
        converted = float(value)
    except (TypeError, ValueError):
        raise ConfigError(
            key,
            f'Configuration item "{key}" must be numeric; got {value!r}.',
            value,
        ) from None
    if not math.isfinite(converted):
        raise ConfigError(
            key,
            f'Configuration item "{key}" must be finite; got {converted!r}.',
            value,
        )
    return converted


def _coerce_seed(value: Any) -> int:
    if value is None:
        return DEFAULT_SEED
    if isinstance(value, bool):
        raise ConfigError("seed", 'Configuration item "seed" must be an integer.')
    try:
        converted = int(value)
    except (TypeError, ValueError):
        raise ConfigError(
            "seed",
            f'Configuration item "seed" must be an integer; got {value!r}.',
            value,
        ) from None
    if converted < 0:
        raise ConfigError("seed", "Configuration item \"seed\" must be >= 0.", value)
    return converted


def build_run_config(
    seed: Any = DEFAULT_SEED,
    iou_threshold: Any = None,
    confidence_min: Any = None,
) -> RunConfig:
    """Validate and normalize the three run parameters.

    The IoU threshold and confidence lower bound are deliberately required.
    Omitting either one is a configuration error rather than an implicit
    default.
    """

    normalized_seed = _coerce_seed(seed)
    threshold = _coerce_float(iou_threshold, "iou_threshold")
    confidence_min_value = _coerce_float(confidence_min, "confidence_min")

    if not 0.0 <= threshold <= 1.0:
        raise ConfigError(
            "iou_threshold",
            f'Configuration item "iou_threshold" must be in [0, 1]; got {threshold!r}.',
            iou_threshold,
        )
    if not 0.0 <= confidence_min_value <= 1.0:
        raise ConfigError(
            "confidence_min",
            'Configuration item "confidence_min" must be in [0, 1]; '
            f"got {confidence_min_value!r}.",
            confidence_min,
        )

    return RunConfig(
        seed=normalized_seed,
        iou_threshold=threshold,
        confidence_min=confidence_min_value,
    )
