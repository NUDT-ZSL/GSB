from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "sample_rate": 16000,
    "frame_length": 1024,
    "hop_length": 256,
    "n_mels": 48,
    "fmin_hz": 60.0,
    "fmax_hz": 7800.0,
    "detection": {
        "energy_above_noise_db": 2.5,
        "flatness_threshold": 0.18,
        "mask_threshold": 0.68,
        "min_duration_s": 0.30,
        "max_gap_s": 0.22,
        "baseline_quantile": 0.2,
    },
    "nmf": {
        "feed_components": 3,
        "equipment_components_per_device": 2,
        "iterations": 90,
        "update_floor": 1e-10,
    },
    "consistency": {
        "min_channels": 2,
        "boundary_tolerance_s": 0.55,
        "overlap_tolerance_s": 0.25,
        "intensity_relative_tolerance": 0.55,
    },
    "feeding": {"pre_window_s": 2.0, "post_window_s": 8.0},
    "intensity": {
        "interference_start_ratio": 0.35,
        "interference_penalty": 0.5,
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = _deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    if path is None:
        return config
    config_path = Path(path).expanduser().resolve()
    with config_path.open("r", encoding="utf-8") as handle:
        override = json.load(handle)
    if not isinstance(override, dict):
        raise ValueError("配置文件顶层必须是 JSON 对象")
    return _deep_merge(config, override)


def resolve_frame_config(
    config: dict[str, Any],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Return a validated effective config and recoverable business warnings."""
    effective = copy.deepcopy(config)
    warnings: list[dict[str, Any]] = []

    sr = int(effective.get("sample_rate", 16000))
    frame_length = int(effective.get("frame_length", 1024))
    hop_length = int(effective.get("hop_length", 256))
    n_mels = int(effective.get("n_mels", 48))
    fmin = float(effective.get("fmin_hz", 60.0))
    fmax = float(effective.get("fmax_hz", sr / 2.0))

    if sr <= 0:
        sr = 16000
        warnings.append(
            _warning(
                "AQ-D003",
                "INVALID_FRAME_CONFIG",
                "采样率非法，已回退到 16000 Hz。",
            )
        )
    if frame_length <= 1 or frame_length > 65536:
        frame_length = 1024
        warnings.append(
            _warning(
                "AQ-D003",
                "INVALID_FRAME_CONFIG",
                "帧长非法，已回退到 1024 点。",
            )
        )
    if hop_length <= 0:
        hop_length = max(1, frame_length // 4)
        warnings.append(
            _warning(
                "AQ-D003",
                "INVALID_FRAME_CONFIG",
                f"帧移非法，已回退到 {hop_length} 点。",
            )
        )
    if frame_length % hop_length != 0:
        fallback_hop = max(1, frame_length // 4)
        warnings.append(
            _warning(
                "AQ-D003",
                "FRAME_INDIVISIBLE",
                (
                    f"帧长 {frame_length} 不能被帧移 {hop_length} 整除；"
                    f"已将帧移回退为 {fallback_hop} 点。"
                ),
            )
        )
        hop_length = fallback_hop
    if n_mels < 4 or n_mels > 256:
        n_mels = 48
        warnings.append(
            _warning(
                "AQ-D003",
                "INVALID_FRAME_CONFIG",
                "梅尔滤波器数量非法，已回退到 48。",
            )
        )
    if not (0.0 <= fmin < fmax <= sr / 2.0):
        fmin, fmax = 60.0, sr / 2.0
        warnings.append(
            _warning(
                "AQ-D003",
                "INVALID_FRAME_CONFIG",
                "梅尔频率范围非法，已回退到 60 Hz 至奈奎斯特频率。",
            )
        )

    effective.update(
        {
            "sample_rate": sr,
            "frame_length": frame_length,
            "hop_length": hop_length,
            "n_mels": n_mels,
            "fmin_hz": fmin,
            "fmax_hz": fmax,
        }
    )
    return effective, warnings


def _warning(code: str, kind: str, message: str, **details: Any) -> dict[str, Any]:
    return {
        "code": code,
        "type": kind,
        "message": message,
        "recoverable": True,
        "details": details,
    }
