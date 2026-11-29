"""Analysis defaults, configuration merging, and tolerance definitions."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "analysis": {
        "version": 1,
        "onset_window_ms": 5.0,
        "onset_hop_ms": 1.0,
        "onset_floor_db": -40.0,
        "onset_slope_low_db": -25.0,
        "onset_slope_high_db": -3.0,
        "envelope_window_ms": 20.0,
        "envelope_hop_ms": 5.0,
        "decay_drop_db": 0.75,
        "decay_confirm_frames": 2,
        "stable_guard_ms": 35.0,
        "max_harmonics": 24,
        "harmonic_search_ratio": 0.018,
        "harmonic_bandwidth_ratio": 0.035,
        "harmonic_min_bandwidth_hz": 8.0,
        "harmonic_snr_db": 5.0,
        "stft_window_ms": 80.0,
        "stft_hop_ms": 5.0,
        "decay_demod_window_ms": 8.0,
        "decay_fit_skip_ms": 60.0,
        "reflection_window_ms": 80.0,
        "decay_min_fit_ms": 100.0,
        "decay_snr_ratio": 0.015,
        "source_amplitude_tilt": 0.8,
        "min_note_ms": 120.0,
        "max_analysis_harmonics_decay": 24,
    },
    "tolerances": {
        "onset_slope_db_per_s": 25.0,
        "onset_centroid_ms": 6.0,
        "harmonic_energy_db": 1.5,
        "decay_relative": 0.12,
        "decay_absolute_s": 0.015,
        "resonance_peak_hz": 30.0,
        "body_energy_db": 1.2,
        "bow_noise_ratio_db": 1.5,
        "fit_residual_db": 3.0,
        "minimum_decay_confidence": 0.35,
    },
    "instrument_bands": {
        "erhu": {
            "body_resonance_hz": [180.0, 1800.0],
            "bow_noise_hz": [3000.0, 10000.0],
        },
        "pipa": {
            "body_resonance_hz": [160.0, 1500.0],
            "bow_noise_hz": [4000.0, 12000.0],
        },
        "sheng": {
            "body_resonance_hz": [220.0, 2200.0],
            "bow_noise_hz": [2500.0, 12000.0],
        },
        "default": {
            "body_resonance_hz": [180.0, 2000.0],
            "bow_noise_hz": [3000.0, 12000.0],
        },
    },
}


class ConfigError(ValueError):
    """Raised when a batch or explicit configuration is structurally invalid."""


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Return a recursive merge without mutating either input."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if (
            key in result
            and isinstance(result[key], dict)
            and isinstance(value, dict)
        ):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(
    explicit_path: str | Path | None = None,
    manifest_config: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Load defaults, a batch manifest override, and an optional CLI config."""
    config = copy.deepcopy(DEFAULT_CONFIG)
    if manifest_config:
        if not isinstance(manifest_config, dict):
            raise ConfigError("manifest.config 必须是 JSON 对象")
        config = deep_merge(config, manifest_config)
    if explicit_path:
        path = Path(explicit_path)
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except FileNotFoundError as exc:
            raise ConfigError(f"配置文件不存在: {path}") from exc
        except json.JSONDecodeError as exc:
            raise ConfigError(f"配置文件 JSON 无效: {path}: {exc}") from exc
        if not isinstance(payload, dict):
            raise ConfigError("配置文件根节点必须是 JSON 对象")
        config = deep_merge(config, payload)
    validate_config(config)
    return config


def validate_config(config: dict[str, Any]) -> None:
    analysis = config.get("analysis")
    tolerances = config.get("tolerances")
    bands = config.get("instrument_bands")
    if not isinstance(analysis, dict) or not isinstance(tolerances, dict):
        raise ConfigError("配置必须包含 analysis 与 tolerances 对象")
    if not isinstance(bands, dict):
        raise ConfigError("配置必须包含 instrument_bands 对象")

    positive = (
        "onset_window_ms",
        "onset_hop_ms",
        "envelope_window_ms",
        "envelope_hop_ms",
        "stable_guard_ms",
        "max_harmonics",
        "harmonic_search_ratio",
        "harmonic_bandwidth_ratio",
        "harmonic_min_bandwidth_hz",
        "stft_window_ms",
        "stft_hop_ms",
        "decay_demod_window_ms",
        "decay_fit_skip_ms",
        "reflection_window_ms",
        "decay_min_fit_ms",
        "min_note_ms",
        "max_analysis_harmonics_decay",
    )
    for key in positive:
        value = analysis.get(key)
        if not isinstance(value, (int, float)) or value <= 0:
            raise ConfigError(f"analysis.{key} 必须为正数")

    positive_tolerances = (
        "onset_slope_db_per_s",
        "onset_centroid_ms",
        "harmonic_energy_db",
        "decay_relative",
        "decay_absolute_s",
        "resonance_peak_hz",
        "body_energy_db",
        "bow_noise_ratio_db",
        "fit_residual_db",
        "minimum_decay_confidence",
    )
    for key in positive_tolerances:
        value = tolerances.get(key)
        if not isinstance(value, (int, float)) or value < 0:
            raise ConfigError(f"tolerances.{key} 必须为非负数")

    for name, band in bands.items():
        if not isinstance(band, dict):
            raise ConfigError(f"instrument_bands.{name} 必须是对象")
        for key in ("body_resonance_hz", "bow_noise_hz"):
            value = band.get(key)
            if (
                not isinstance(value, (list, tuple))
                or len(value) != 2
                or not all(isinstance(item, (int, float)) for item in value)
                or value[0] <= 0
                or value[1] <= value[0]
            ):
                raise ConfigError(
                    f"instrument_bands.{name}.{key} 必须是递增的正数频率区间"
                )


def split_config(config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    """Separate feature-dependent settings from comparison-only tolerances."""
    analysis = {
        "analysis": config["analysis"],
        "instrument_bands": config["instrument_bands"],
    }
    comparison = {
        "tolerances": config["tolerances"],
        "instrument_bands": config["instrument_bands"],
    }
    return analysis, comparison


def instrument_band_config(config: dict[str, Any], instrument: str) -> dict[str, Any]:
    bands = config["instrument_bands"]
    key = str(instrument).strip().casefold()
    key = {
        "二胡": "erhu",
        "胡琴": "erhu",
        "琵琶": "pipa",
        "笙": "sheng",
        "芦笙": "sheng",
    }.get(key, key)
    selected = bands.get(key, bands.get("default"))
    if selected is None:
        raise ConfigError("instrument_bands 缺少 default 配置")
    return selected
