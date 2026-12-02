"""参数配置加载与校验。

校验失败抛出 ParamError，CLI 层将其渲染为 `E_PARA <field>` 写到 stderr。
"""

from __future__ import annotations

import json
import os


class ParamError(Exception):
    """参数越界或缺失。field 为出问题的字段名。"""

    def __init__(self, field: str, message: str):
        self.field = field
        super().__init__(f"E_PARA field={field}: {message}")


DEFAULTS = {
    "seed": 42,
    "resolution": [256, 256],
    "bit_depth": 8,
    "block_size": 32,
    "symbol_count": 0,  # 0 表示不校验符号数量
    "sigma": 1.0,               # 高斯平滑尺度
    "low_threshold": 15.0,      # 滞后双阈值（梯度幅值，0-255 灰度域）
    "high_threshold": 40.0,
    "residual_threshold": 0.35,  # 基元拟合残差阈值（像素）
    "min_support": 8,            # 基元最少支持点数
    "split_angle_deg": 28.0,     # 链切分的曲率突变角
    "tolerance": 0.5,            # 法向偏差超差阈值（像素）
    "upper_quantile": 0.9,       # 偏差统计上分位数
    "dot_spacing": 4,            # 触觉点阵凸点间距（像素）
    "dot_diameter": 2.0,         # 凸点直径（像素）
}

# 字段 -> (下界, 上界)，闭区间
RANGES = {
    "sigma": (0.1, 5.0),
    "low_threshold": (0.0, 254.0),
    "high_threshold": (0.0, 255.0),
    "residual_threshold": (0.01, 5.0),
    "min_support": (3, 100000),
    "split_angle_deg": (5.0, 90.0),
    "tolerance": (0.01, 20.0),
    "upper_quantile": (0.5, 1.0),
    "dot_spacing": (2, 64),
    "dot_diameter": (0.5, 32.0),
    "block_size": (8, 1024),
    "seed": (0, 2**31 - 1),
    "symbol_count": (0, 100000),
}


def _check_range(cfg: dict, field: str) -> None:
    lo, hi = RANGES[field]
    val = cfg[field]
    if not (lo <= val <= hi):
        raise ParamError(field, f"value {val!r} out of range [{lo}, {hi}]")


def validate_config(cfg: dict) -> dict:
    for field in RANGES:
        if field not in cfg:
            raise ParamError(field, "missing required field")
        _check_range(cfg, field)

    res = cfg.get("resolution")
    if (
        not isinstance(res, list)
        or len(res) != 2
        or not all(isinstance(v, int) for v in res)
        or not all(16 <= v <= 8192 for v in res)
    ):
        raise ParamError("resolution", f"expect [W,H] ints in [16,8192], got {res!r}")

    if cfg.get("bit_depth") not in (8, 16):
        raise ParamError("bit_depth", f"expect 8 or 16, got {cfg.get('bit_depth')!r}")

    if cfg["low_threshold"] >= cfg["high_threshold"]:
        raise ParamError(
            "low_threshold",
            f"low_threshold {cfg['low_threshold']} must be < high_threshold {cfg['high_threshold']}",
        )
    if cfg["dot_diameter"] > cfg["dot_spacing"]:
        raise ParamError("dot_diameter", "dot_diameter must be <= dot_spacing")
    return cfg


def load_config(path: str) -> dict:
    if not os.path.isfile(path):
        raise ParamError("config", f"config file not found: {path}")
    try:
        with open(path, "r", encoding="utf-8") as fh:
            raw = json.load(fh)
    except (json.JSONDecodeError, OSError) as exc:
        raise ParamError("config", f"cannot parse {path}: {exc}")
    cfg = dict(DEFAULTS)
    cfg.update(raw)
    return validate_config(cfg)


def param_hash(cfg: dict) -> str:
    """定位相关参数的指纹，用于增量缓存失效判断。"""
    import hashlib

    keys = (
        "sigma",
        "low_threshold",
        "high_threshold",
        "residual_threshold",
        "min_support",
        "split_angle_deg",
    )
    blob = json.dumps({k: cfg[k] for k in keys}, sort_keys=True).encode()
    return hashlib.sha1(blob).hexdigest()
