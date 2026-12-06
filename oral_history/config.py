"""Configuration loading, validation, merging and stable digests."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import config_error, invalid_detector_threshold, invalid_repair_parameter


DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "audio": {
        "allowed_sample_rates": [16000, 22050, 32000, 44100, 48000],
        "allowed_channels": [1, 2],
    },
    "detector": {
        "short_window_ms": 0.75,
        "energy_ratio_threshold": 7.0,
        "zero_crossing_density_threshold": 0.16,
        "neighborhood_radius_ms": 70.0,
        "median_step_samples": 8,
        "merge_gap_samples": 4,
        "min_interval_samples": 1,
        "min_peak_amplitude": 2500,
        "match_tolerance_samples": 5,
        "degenerate_coverage_ratio": 0.98,
    },
    "repair": {
        "interpolation_context_samples": 20,
        "prediction_order": 8,
        "prediction_context_samples": 64,
        "prediction_guard_samples": 8,
        "ridge": 0.000001,
        "max_repair_samples": 4096,
    },
    "segmentation": {
        "frame_ms": 10.0,
        "hop_ms": 5.0,
        "noise_percentile": 0.10,
        "peak_percentile": 0.90,
        "active_ratio": 0.075,
        "min_active_ms": 25.0,
        "dropout_fill_ms": 20.0,
        "merge_gap_ms": 90.0,
        "boundary_search_ms": 45.0,
        "boundary_tolerance_ms": 30.0,
        "boundary_refine_window_ms": 8.0,
    },
    "quality": {
        "min_snr_improvement_db": 0.8,
        "boundary_tolerance_ms": 30.0,
        "min_detection_hit_rate": 0.85,
        "min_detection_precision": 0.80,
    },
    "batch": {
        "recording_glob": "*.wav",
        "exclude_name_suffixes": ["_clean.wav", "_repaired.wav"],
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise config_error(f"配置文件不存在: {path}", path=str(path))
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise config_error(f"无法读取配置文件: {exc}", path=str(path)) from exc
    if not isinstance(data, dict):
        raise config_error("配置根节点必须是 JSON 对象", path=str(path))
    return validate_config(deep_merge(DEFAULT_CONFIG, data))


def parse_override_value(raw: str) -> Any:
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


def apply_overrides(config: dict[str, Any], overrides: list[str]) -> dict[str, Any]:
    result = copy.deepcopy(config)
    for item in overrides:
        if "=" not in item:
            raise config_error(f"参数覆盖必须为 key=value 形式: {item}", override=item)
        dotted, raw = item.split("=", 1)
        keys = [part for part in dotted.split(".") if part]
        if not keys:
            raise config_error(f"参数覆盖键为空: {item}", override=item)
        cursor = result
        for key in keys[:-1]:
            if key not in cursor or not isinstance(cursor[key], dict):
                raise config_error(f"未知配置节: {dotted}", override=item)
            cursor = cursor[key]
        cursor[keys[-1]] = parse_override_value(raw)
    return validate_config(result)


def _number(config: dict[str, Any], section: str, key: str, *, positive: bool = False) -> float:
    value = config.get(section, {}).get(key)
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise config_error(f"{section}.{key} 必须是数值", key=f"{section}.{key}", value=value)
    if positive and value <= 0:
        raise config_error(f"{section}.{key} 必须大于 0", key=f"{section}.{key}", value=value)
    return float(value)


def _integer(config: dict[str, Any], section: str, key: str, *, minimum: int = 0) -> int:
    value = config.get(section, {}).get(key)
    if not isinstance(value, int) or isinstance(value, bool) or value < minimum:
        raise config_error(
            f"{section}.{key} 必须为 >= {minimum} 的整数",
            key=f"{section}.{key}",
            value=value,
        )
    return value


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise config_error("配置必须是对象")
    if config.get("schema_version") != 1:
        raise config_error("仅支持 schema_version=1", value=config.get("schema_version"))

    audio = config.get("audio")
    if not isinstance(audio, dict):
        raise config_error("audio 配置节缺失")
    rates = audio.get("allowed_sample_rates")
    channels = audio.get("allowed_channels")
    if not isinstance(rates, list) or not rates or not all(isinstance(v, int) and v > 0 for v in rates):
        raise config_error("audio.allowed_sample_rates 必须为非空正整数数组")
    if not isinstance(channels, list) or not channels or not all(isinstance(v, int) and v > 0 for v in channels):
        raise config_error("audio.allowed_channels 必须为非空正整数数组")

    detector = config.get("detector")
    if not isinstance(detector, dict):
        raise config_error("detector 配置节缺失")
    for key in ("short_window_ms", "energy_ratio_threshold", "neighborhood_radius_ms"):
        _number(config, "detector", key, positive=True)
    zcr = _number(config, "detector", "zero_crossing_density_threshold")
    if not 0 <= zcr <= 1:
        raise config_error(
            "detector.zero_crossing_density_threshold 必须在 [0,1] 内",
            value=zcr,
        )
    for key in (
        "median_step_samples",
        "merge_gap_samples",
        "min_interval_samples",
        "min_peak_amplitude",
        "match_tolerance_samples",
    ):
        _integer(config, "detector", key, minimum=1)
    coverage = _number(config, "detector", "degenerate_coverage_ratio")
    if not 0.5 <= coverage <= 1:
        raise config_error("detector.degenerate_coverage_ratio 必须在 [0.5,1] 内", value=coverage)
    threshold = _number(config, "detector", "energy_ratio_threshold")
    if threshold <= 0:
        raise invalid_detector_threshold(
            "检测能量突增比值门限必须大于 0",
            value=threshold,
        )

    repair = config.get("repair")
    if not isinstance(repair, dict):
        raise config_error("repair 配置节缺失")
    _integer(config, "repair", "interpolation_context_samples", minimum=1)
    _integer(config, "repair", "prediction_order", minimum=1)
    _integer(config, "repair", "prediction_context_samples", minimum=1)
    _integer(config, "repair", "prediction_guard_samples", minimum=0)
    _integer(config, "repair", "max_repair_samples", minimum=1)
    ridge = _number(config, "repair", "ridge")
    if ridge < 0:
        raise invalid_repair_parameter("repair.ridge 不得为负数", value=ridge)

    segmentation = config.get("segmentation")
    if not isinstance(segmentation, dict):
        raise config_error("segmentation 配置节缺失")
    for key in (
        "frame_ms",
        "hop_ms",
        "active_ratio",
        "min_active_ms",
        "dropout_fill_ms",
        "merge_gap_ms",
        "boundary_search_ms",
        "boundary_tolerance_ms",
        "boundary_refine_window_ms",
    ):
        _number(config, "segmentation", key, positive=True)
    for key in ("noise_percentile", "peak_percentile"):
        value = _number(config, "segmentation", key)
        if not 0 <= value <= 1:
            raise config_error(f"segmentation.{key} 必须在 [0,1] 内", value=value)

    quality = config.get("quality")
    if not isinstance(quality, dict):
        raise config_error("quality 配置节缺失")
    _number(config, "quality", "min_snr_improvement_db")
    _number(config, "quality", "boundary_tolerance_ms", positive=True)
    for key in ("min_detection_hit_rate", "min_detection_precision"):
        value = _number(config, "quality", key)
        if not 0 <= value <= 1:
            raise config_error(f"quality.{key} 必须在 [0,1] 内", value=value)
    return config


def config_digest(config: dict[str, Any]) -> str:
    canonical = json.dumps(config, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def parameter_group_digest(config: dict[str, Any], group: str) -> str:
    payload = {group: config.get(group, {})}
    canonical = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()
