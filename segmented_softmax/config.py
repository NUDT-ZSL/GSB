"""Configuration loading and validation."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping


DEFAULT_CONFIG_PATH = Path("configs/default.json")


class ConfigError(ValueError):
    """Raised when a kernel configuration is invalid."""


def _require_int(value: Any, field: str, minimum: int = 1) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{field} must be an integer")
    if value < minimum:
        raise ConfigError(f"{field} must be >= {minimum}")
    return value


def _require_number(value: Any, field: str, minimum: float | None = None) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{field} must be a number")
    number = float(value)
    if not math.isfinite(number):
        raise ConfigError(f"{field} must be finite")
    if minimum is not None and number < minimum:
        raise ConfigError(f"{field} must be >= {minimum}")
    return number


def load_config(path: str | Path = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    """Read a JSON config and return a validated deep copy."""

    config_path = Path(path)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            config = json.load(handle)
    except FileNotFoundError as exc:
        raise ConfigError(f"configuration file not found: {config_path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"invalid JSON in {config_path}: {exc}") from exc
    validate_config(config)
    return config


def validate_config(config: Mapping[str, Any]) -> None:
    """Validate all fields that affect reproducibility or kernel safety."""

    if not isinstance(config, Mapping):
        raise ConfigError("configuration root must be an object")
    if config.get("schema_version") != "1.0":
        raise ConfigError("schema_version must be '1.0'")

    _require_int(config.get("random_seed"), "random_seed", minimum=0)

    shape = config.get("feature_shape")
    if not isinstance(shape, Mapping):
        raise ConfigError("feature_shape must be an object")
    rows = _require_int(shape.get("rows"), "feature_shape.rows")
    columns = _require_int(shape.get("columns"), "feature_shape.columns")

    segment_lengths = config.get("segment_lengths")
    if not isinstance(segment_lengths, list) or not segment_lengths:
        raise ConfigError("segment_lengths must be a non-empty array")
    parsed_lengths: list[int] = []
    for index, length in enumerate(segment_lengths):
        parsed = _require_int(length, f"segment_lengths[{index}]")
        if parsed > columns:
            raise ConfigError(
                f"segment_lengths[{index}]={parsed} does not cover the "
                f"{columns}-column row width"
            )
        parsed_lengths.append(parsed)
    if len(set(parsed_lengths)) != len(parsed_lengths):
        raise ConfigError("segment_lengths must not contain duplicates")

    primary = _require_int(
        config.get("primary_segment_length"), "primary_segment_length"
    )
    if primary > columns:
        raise ConfigError(
            f"primary_segment_length={primary} exceeds row width {columns}"
        )
    if primary not in parsed_lengths:
        raise ConfigError("primary_segment_length must be in segment_lengths")

    overflow = config.get("overflow_policy")
    if not isinstance(overflow, Mapping):
        raise ConfigError("overflow_policy must be an object")
    if overflow.get("format") not in {"float16", "custom"}:
        raise ConfigError("overflow_policy.format must be 'float16' or 'custom'")
    if overflow.get("mode") != "saturate":
        raise ConfigError("overflow_policy.mode must be 'saturate'")
    max_finite = _require_number(
        overflow.get("max_finite"), "overflow_policy.max_finite", minimum=1.0
    )
    min_subnormal = _require_number(
        overflow.get("min_subnormal"),
        "overflow_policy.min_subnormal",
        minimum=0.0,
    )
    if min_subnormal <= 0.0:
        raise ConfigError("overflow_policy.min_subnormal must be > 0")
    if min_subnormal >= max_finite:
        raise ConfigError(
            "overflow_policy.min_subnormal must be less than max_finite"
        )
    for field in ("audit_raw_exponents", "apply_to_shifted_exponents"):
        if not isinstance(overflow.get(field), bool):
            raise ConfigError(f"overflow_policy.{field} must be boolean")

    nan_policy = config.get("nan_policy")
    if not isinstance(nan_policy, Mapping):
        raise ConfigError("nan_policy must be an object")
    if nan_policy.get("mode") != "mask_and_renormalize":
        raise ConfigError("nan_policy.mode must be 'mask_and_renormalize'")
    if not isinstance(nan_policy.get("uniform_fallback_for_all_invalid_row"), bool):
        raise ConfigError(
            "nan_policy.uniform_fallback_for_all_invalid_row must be boolean"
        )

    tolerance = config.get("tolerance")
    if not isinstance(tolerance, Mapping):
        raise ConfigError("tolerance must be an object")
    _require_number(
        tolerance.get("absolute"), "tolerance.absolute", minimum=0.0
    )
    _require_number(
        tolerance.get("relative"), "tolerance.relative", minimum=0.0
    )

    sample = config.get("sample")
    if not isinstance(sample, Mapping):
        raise ConfigError("sample must be an object")
    _require_number(
        sample.get("noise_scale"), "sample.noise_scale", minimum=0.0
    )
    _require_number(
        sample.get("station_drift_scale"),
        "sample.station_drift_scale",
        minimum=0.0,
    )

    injections = sample.get("injections")
    if not isinstance(injections, list):
        raise ConfigError("sample.injections must be an array")
    for index, injection in enumerate(injections):
        if not isinstance(injection, Mapping):
            raise ConfigError(f"sample.injections[{index}] must be an object")
        kind = injection.get("kind")
        if kind not in {"all_max_positive", "all_min_negative", "nan"}:
            raise ConfigError(
                f"sample.injections[{index}].kind must be an all/extreme or nan kind"
            )
        row = _require_int(
            injection.get("row"), f"sample.injections[{index}].row", minimum=0
        )
        if row >= rows:
            raise ConfigError(
                f"sample.injections[{index}].row={row} is outside {rows} rows"
            )
        if kind in {"all_max_positive", "all_min_negative"}:
            _require_number(
                injection.get("value"),
                f"sample.injections[{index}].value",
            )
        if kind == "nan":
            positions = injection.get("positions")
            if not isinstance(positions, list) or not positions:
                raise ConfigError(
                    f"sample.injections[{index}].positions must be non-empty"
                )
            for pos_index, position in enumerate(positions):
                parsed = _require_int(
                    position,
                    f"sample.injections[{index}].positions[{pos_index}]",
                    minimum=0,
                )
                if parsed >= columns:
                    raise ConfigError(
                        f"sample.injections[{index}].positions[{pos_index}]={parsed} "
                        f"is outside {columns} columns"
                    )
            if "fill_value" in injection:
                _require_number(
                    injection.get("fill_value"),
                    f"sample.injections[{index}].fill_value",
                )


def save_config(config: Mapping[str, Any], path: str | Path) -> None:
    """Validate and atomically write a configuration."""

    validate_config(config)
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2, ensure_ascii=False, allow_nan=False)
        handle.write("\n")
    temporary.replace(target)
