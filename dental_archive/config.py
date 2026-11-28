"""JSON 参数配置加载与默认值合并。"""

from __future__ import annotations

import json

from .errors import ERR_CONFIG, require


DEFAULT_CONFIG = {
    "seed": 20261129,
    "sample": {
        "photo_rows": 256,
        "photo_cols": 320,
        "design_rows": 224,
        "design_cols": 256,
        "tooth_count": 6,
        "edge_thickness": 1,
        "noise_sigma": 3.0,
    },
    "outlier": {"count": 2, "magnitude_px": 12.0, "seed": 777},
    "encoding": [
        {"format": "jpeg", "quality": 95},
        {"format": "jpeg", "quality": 80},
        {"format": "jpeg", "quality": 60},
        {"format": "jpeg", "quality": 40},
        {"format": "png", "compress_level": 6},
        {"format": "webp", "quality": 90},
        {"format": "webp", "quality": 70},
        {"format": "webp", "quality": 50},
    ],
    "thresholds": {
        "max_edge_normal_dev_px": 1.0,
        "min_edge_ssim": 0.90,
        "min_gum_ssim": 0.92,
        "min_flat_ssim": 0.95,
    },
    "incremental": {
        "format": "jpeg",
        "quality": 80,
        "rect_xywh": [96, 88, 40, 32],
    },
    "output_dir": "artifacts/run",
}


def _deep_merge(base: dict, override: dict) -> dict:
    merged = dict(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = value
    return merged


def load_config(path: str | None, overrides: dict | None = None) -> dict:
    if path is None:
        config = json.loads(json.dumps(DEFAULT_CONFIG))
    else:
        try:
            with open(path, "r", encoding="utf-8") as handle:
                user = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            require(False, ERR_CONFIG, f"配置文件读取/解析失败: {exc}")
        config = _deep_merge(DEFAULT_CONFIG, user)
    if overrides:
        config = _deep_merge(config, overrides)
    require(isinstance(config.get("seed"), int), ERR_CONFIG, "seed 必须为整数")
    require(isinstance(config.get("encoding"), list) and config["encoding"],
            ERR_CONFIG, "encoding 必须是非空列表")
    return config
