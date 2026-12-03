from __future__ import annotations

import json
import math
from copy import deepcopy
from pathlib import Path
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "frame_ms": 25.0,
    "hop_ms": 10.0,
    "noise_quantile": 0.20,
    "energy_margin_db": 6.0,
    "flatness_threshold": 0.30,
    "min_silence_ms": 250.0,
    "silence_policy": "adaptive",
    "retain_silence_ms": 220.0,
    "preserve_upto_ms": 320.0,
    "long_silence_action": "compress",
    "target_window_seconds": None,
    "scale_min": 0.80,
    "scale_max": 1.30,
    "expected_sample_rate": None,
    "alignment_band_ms": 180.0,
    "alignment_max_step_frames": 4,
    "output_audio_name": "retimed.wav",
}

POLICY_ALIASES = {
    "preserve": "preserve",
    "keep": "preserve",
    "preserve_all": "preserve",
    "保留": "preserve",
    "compress": "compress",
    "shrink": "compress",
    "compress_all": "compress",
    "压缩": "compress",
    "delete": "delete",
    "remove": "delete",
    "drop": "delete",
    "删除": "delete",
    "adaptive": "adaptive",
    "auto": "adaptive",
    "auto_compress": "adaptive",
    "compress_long": "adaptive",
    "delete_long": "delete_long",
    "adaptive_delete": "delete_long",
    "custom": "custom",
    "rules": "custom",
}

ALIASES = {
    "frame_ms": ("frame_ms", "frame_length_ms", "frame_duration_ms"),
    "hop_ms": ("hop_ms", "frame_hop_ms", "frame_shift_ms", "hop_length_ms"),
    "noise_quantile": ("noise_quantile", "noise_percentile", "low_quantile"),
    "energy_margin_db": ("energy_margin_db", "noise_margin_db"),
    "flatness_threshold": (
        "flatness_threshold",
        "spectral_flatness_threshold",
        "silence_flatness_threshold",
    ),
    "min_silence_ms": (
        "min_silence_ms",
        "min_silence_duration_ms",
        "minimum_silence_ms",
    ),
    "silence_policy": ("silence_policy", "silence_retention_policy"),
    "retain_silence_ms": (
        "retain_silence_ms",
        "silence_retain_ms",
        "retain_ms",
        "keep_silence_ms",
        "silence_keep_ms",
        "target_silence_ms",
        "silence_retention_ms",
        "compressed_silence_ms",
    ),
    "preserve_upto_ms": (
        "preserve_upto_ms",
        "preserve_silence_upto_ms",
        "short_silence_preserve_ms",
    ),
    "long_silence_action": ("long_silence_action", "long_action"),
    "target_window_seconds": (
        "target_window_seconds",
        "window_seconds",
        "window",
        "target_window",
        "broadcast_window_seconds",
    ),
    "scale_min": (
        "scale_min",
        "time_scale_min",
        "min_scale",
        "scale_lower",
    ),
    "scale_max": (
        "scale_max",
        "time_scale_max",
        "max_scale",
        "scale_upper",
    ),
    "expected_sample_rate": (
        "expected_sample_rate",
        "sample_rate",
        "input_sample_rate",
    ),
    "alignment_band_ms": ("alignment_band_ms", "align_band_ms"),
    "alignment_max_step_frames": (
        "alignment_max_step_frames",
        "align_max_step_frames",
    ),
    "output_audio_name": (
        "output_audio_name",
        "audio_output_name",
        "output_name",
    ),
}

SECTION_KEYS = {
    "detection": {
        "frame_ms",
        "hop_ms",
        "noise_quantile",
        "energy_margin_db",
        "flatness_threshold",
        "min_silence_ms",
    },
    "silence": {
        "silence_policy",
        "retain_silence_ms",
        "preserve_upto_ms",
        "long_silence_action",
    },
    "retiming": {
        "target_window_seconds",
        "scale_min",
        "scale_max",
        "alignment_band_ms",
        "alignment_max_step_frames",
    },
    "output": {"expected_sample_rate", "output_audio_name"},
    "audio": {"expected_sample_rate"},
    "alignment": {"alignment_band_ms", "alignment_max_step_frames"},
}


class ConfigError(ValueError):
    def __init__(self, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.details = details or {}


def _canonical_keys(source: dict[str, Any]) -> dict[str, Any]:
    result: dict[str, Any] = {}
    for canonical, aliases in ALIASES.items():
        for key in aliases:
            if key in source and source[key] is not None:
                value = source[key]
                if canonical == "noise_quantile" and key in {
                    "noise_percentile",
                    "low_quantile",
                }:
                    number = _as_float(value, key)
                    if number > 1.0:
                        number /= 100.0
                    value = number
                result[canonical] = value
                break
    return result


def _flatten_config(raw: dict[str, Any]) -> dict[str, Any]:
    flat = _canonical_keys(raw)
    for section, keys in SECTION_KEYS.items():
        payload = raw.get(section)
        if not isinstance(payload, dict):
            continue
        for key, value in _canonical_keys(payload).items():
            if key in keys or key in DEFAULT_CONFIG:
                flat.setdefault(key, value)
    return flat


def load_config(path: str | Path | None) -> tuple[dict[str, Any], dict[str, Any]]:
    if not path:
        return deepcopy(DEFAULT_CONFIG), {}
    config_path = Path(path)
    try:
        with config_path.open("r", encoding="utf-8") as handle:
            raw = json.load(handle)
    except (OSError, json.JSONDecodeError) as exc:
        raise ConfigError(f"无法读取配置文件: {exc}", {"path": str(config_path)}) from exc
    if not isinstance(raw, dict):
        raise ConfigError("配置文件顶层必须是 JSON 对象", {"path": str(config_path)})
    merged = deepcopy(DEFAULT_CONFIG)
    merged.update(_flatten_config(raw))
    return merged, raw


def apply_overrides(config: dict[str, Any], overrides: dict[str, Any]) -> dict[str, Any]:
    result = deepcopy(config)
    for key, value in overrides.items():
        if value is not None:
            result[key] = value
    return result


def parse_silence_policy(value: Any, config: dict[str, Any]) -> dict[str, Any]:
    if isinstance(value, str):
        stripped = value.strip()
        if (
            stripped.startswith("{")
            or stripped.lower().endswith(".json")
            or Path(stripped).is_file()
        ):
            if stripped.startswith("{"):
                try:
                    parsed = json.loads(stripped)
                except json.JSONDecodeError as exc:
                    raise ConfigError(f"静音策略 JSON 无效: {exc}") from exc
            else:
                try:
                    with Path(stripped).open("r", encoding="utf-8") as handle:
                        parsed = json.load(handle)
                except (OSError, json.JSONDecodeError) as exc:
                    raise ConfigError(f"无法读取静音策略文件: {exc}") from exc
            value = parsed
        else:
            mode = POLICY_ALIASES.get(stripped.lower())
            if mode is None:
                raise ConfigError(
                    "未知静音保留策略",
                    {"policy": value, "allowed": sorted(POLICY_ALIASES)},
                )
            value = {"mode": mode}
    if isinstance(value, dict):
        mode_raw = value.get("mode", value.get("policy", "adaptive"))
        if not isinstance(mode_raw, str):
            raise ConfigError("静音策略 mode 必须是字符串")
        mode = POLICY_ALIASES.get(mode_raw.strip().lower())
        if mode is None:
            raise ConfigError(
                "未知静音保留策略模式",
                {"policy": mode_raw, "allowed": sorted(POLICY_ALIASES)},
            )
        result = {
            "mode": mode,
            "retain_ms": _first_number(
                value,
                ("retain_ms", "retained_ms", "compressed_ms", "silence_retain_ms"),
                config.get("retain_silence_ms", 220.0),
            ),
            "preserve_upto_ms": _first_number(
                value,
                ("preserve_upto_ms", "preserve_threshold_ms", "short_silence_ms"),
                config.get("preserve_upto_ms", 320.0),
            ),
            "long_action": value.get(
                "long_action", config.get("long_silence_action", "compress")
            ),
            "rules": value.get("rules"),
        }
        long_action = str(result["long_action"]).strip().lower()
        if long_action in {"compress", "压缩"}:
            result["long_action"] = "compress"
        elif long_action in {"delete", "remove", "删除"}:
            result["long_action"] = "delete"
        elif long_action in {"preserve", "keep", "保留"}:
            result["long_action"] = "preserve"
        else:
            raise ConfigError(
                "未知长静音处理动作",
                {
                    "long_action": result["long_action"],
                    "allowed": ["preserve", "compress", "delete"],
                },
            )
        if result["rules"] is not None and not isinstance(result["rules"], list):
            raise ConfigError("静音策略 rules 必须是数组")
        return result
    raise ConfigError("静音保留策略必须是字符串或 JSON 对象")


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    errors: list[dict[str, Any]] = []
    numeric_bounds = {
        "frame_ms": (1.0, 2000.0),
        "hop_ms": (0.1, 2000.0),
        "noise_quantile": (0.0001, 0.9999),
        "energy_margin_db": (0.0, 80.0),
        "flatness_threshold": (0.0, 1.0),
        "min_silence_ms": (0.0, 60000.0),
        "retain_silence_ms": (0.0, 60000.0),
        "preserve_upto_ms": (0.0, 60000.0),
        "scale_min": (0.0001, 100.0),
        "scale_max": (0.0001, 100.0),
        "alignment_band_ms": (0.0, 60000.0),
        "alignment_max_step_frames": (1.0, 1000.0),
    }
    for key, (lower, upper) in numeric_bounds.items():
        value = _as_float(config.get(key), key)
        if not math.isfinite(value):
            errors.append(_bound_error(key, value, lower, upper))
        elif value < lower or value > upper:
            errors.append(_bound_error(key, value, lower, upper))
        config[key] = value
    if config["hop_ms"] > config["frame_ms"]:
        errors.append(
            {
                "field": "hop_ms",
                "value": config["hop_ms"],
                "constraint": f"must be <= frame_ms ({config['frame_ms']})",
            }
        )
    if config["scale_min"] > config["scale_max"]:
        errors.append(
            {
                "field": "scale_min",
                "value": config["scale_min"],
                "constraint": f"must be <= scale_max ({config['scale_max']})",
            }
        )
    window = config.get("target_window_seconds")
    if window is not None:
        window_value = _as_float(window, "target_window_seconds")
        if not math.isfinite(window_value) or window_value <= 0:
            errors.append(
                {
                    "field": "target_window_seconds",
                    "value": window_value,
                    "constraint": "must be a finite positive number",
                }
            )
        config["target_window_seconds"] = window_value
    expected_sr = config.get("expected_sample_rate")
    if expected_sr is not None:
        expected_value = _as_float(expected_sr, "expected_sample_rate")
        if not math.isfinite(expected_value) or expected_value <= 0:
            errors.append(
                {
                    "field": "expected_sample_rate",
                    "value": expected_value,
                    "constraint": "must be a finite positive number",
                }
            )
        else:
            expected_value = int(round(expected_value))
            if expected_value <= 0:
                errors.append(
                    {
                        "field": "expected_sample_rate",
                        "value": expected_value,
                        "constraint": "must be a positive integer",
                    }
                )
            config["expected_sample_rate"] = expected_value
    try:
        config["silence_policy"] = parse_silence_policy(
            config.get("silence_policy"), config
        )
        policy = config["silence_policy"]
        for key in ("retain_ms", "preserve_upto_ms"):
            policy_value = _as_float(policy.get(key), f"silence_policy.{key}")
            if not math.isfinite(policy_value) or policy_value < 0.0:
                errors.append(
                    {
                        "field": f"silence_policy.{key}",
                        "value": policy_value,
                        "constraint": "must be a finite non-negative number",
                    }
                )
            policy[key] = policy_value
        for index, rule in enumerate(policy.get("rules") or []):
            if not isinstance(rule, dict):
                errors.append(
                    {
                        "field": f"silence_policy.rules[{index}]",
                        "value": rule,
                        "constraint": "must be an object",
                    }
                )
                continue
            action = str(rule.get("action", "preserve")).strip().lower()
            if action not in {
                "preserve",
                "keep",
                "保留",
                "compress",
                "压缩",
                "delete",
                "remove",
                "drop",
                "删除",
            }:
                errors.append(
                    {
                        "field": f"silence_policy.rules[{index}].action",
                        "value": action,
                        "constraint": "unknown action",
                    }
                )
            retain_value = rule.get("retain_ms", rule.get("retained_ms", policy["retain_ms"]))
            try:
                retain_number = float(retain_value)
            except (TypeError, ValueError):
                errors.append(
                    {
                        "field": f"silence_policy.rules[{index}].retain_ms",
                        "value": retain_value,
                        "constraint": "must be numeric",
                    }
                )
                continue
            if not math.isfinite(retain_number) or retain_number < 0.0:
                errors.append(
                    {
                        "field": f"silence_policy.rules[{index}].retain_ms",
                        "value": retain_number,
                        "constraint": "must be a finite non-negative number",
                    }
                )
    except ConfigError as exc:
        errors.append({"field": "silence_policy", "message": str(exc), **exc.details})
    if errors:
        raise ConfigError("配置越界", {"violations": errors})
    return config


def _first_number(source: dict[str, Any], keys: tuple[str, ...], default: Any) -> Any:
    for key in keys:
        if key in source and source[key] is not None:
            return source[key]
    return default


def _as_float(value: Any, field: str) -> float:
    try:
        return float(value)
    except (TypeError, ValueError) as exc:
        raise ConfigError(
            "配置项必须是数值", {"field": field, "value": value}
        ) from exc


def _bound_error(field: str, value: float, lower: float, upper: float) -> dict[str, Any]:
    return {
        "field": field,
        "value": value,
        "constraint": f"must be within [{lower}, {upper}]",
    }


def public_config(config: dict[str, Any]) -> dict[str, Any]:
    return json.loads(json.dumps(config, ensure_ascii=False))
