"""配置加载与默认值。

配置为 JSON（仅依赖标准库）。用户配置可以只覆盖部分字段，
加载时与 ``DEFAULT_CONFIG`` 深度合并。
"""

from __future__ import annotations

import copy
import json
import os

from .errors import ConfigError


DEFAULT_CONFIG: dict = {
    "schema": "tunnel-unmix-config/v1",
    "mode": "single",  # "single" | "ladder"
    "seed": 20261203,
    "output_dir": "outputs/default",
    "sample": {
        "shape": [256, 384],  # [H, W]
        "bit_depth": 12,
        "channels": [
            {"id": "CH0_B450", "wavelength_nm": 450, "gain": 1.00, "dark": 140,
             "spec_albedo": 0.80, "noise_sigma": 7.0,
             "water_depth": 0.30, "crack_depth": 620},
            {"id": "CH1_B532", "wavelength_nm": 532, "gain": 1.13, "dark": 180,
             "spec_albedo": 0.92, "noise_sigma": 9.0,
             "water_depth": 0.42, "crack_depth": 760},
            {"id": "CH2_B635", "wavelength_nm": 635, "gain": 0.92, "dark": 120,
             "spec_albedo": 1.00, "noise_sigma": 6.0,
             "water_depth": 0.55, "crack_depth": 880},
            {"id": "CH3_B850", "wavelength_nm": 850, "gain": 1.06, "dark": 210,
             "spec_albedo": 0.88, "noise_sigma": 11.0,
             "water_depth": 0.78, "crack_depth": 700},
        ],
        "concrete_level": 1500.0,
        "card_patch_count": 24,
        "card_layout": [6, 4],  # rows, cols
        "card_white_level": 2800.0,
        "card_noise_sigma": 3.0,
        "align_offset_px": [1, -1],  # [dy, dx] 色卡相对扫描网格的整数平移
        "align_tolerance_px": 2.0,
        "align_search_px": 6,
        "align_consistency_px": 1.0,
        "leak_strength": 0.25,  # 每行串扰矩阵的非对角泄漏总预算
        "leak_distance_power": 1.4,
        "crack_segments": 6,
        "crack_core_radius_px": 1.6,
        "edge_band_radius_px": 9.0,
        "water_amplitude": 1150.0,
    },
    "validation": {
        "check_report_ranges": True,
    },
    "estimation": {
        "condition_limit": 25.0,
        "nnls_max_iter": 3000,
        "nnls_tol": 1e-12,
    },
    "unmix": {
        "regularization_strength": 0.04,
        "tradeoff_strengths": [0.0, 0.01, 0.02, 0.04, 0.08, 0.15],
        "clip_to_bit_depth": True,
    },
    "statistics": {
        "highpass_sigma": 2.0,
        "correlation_min_pixels": 64,
    },
    "edge": {
        "contrast_drop_limit": 0.15,
        "gradient_drop_warn": 0.20,
        "detail_preservation_min": 0.85,
    },
    "grading": {
        "leak_L1": 0.025,
        "leak_L2": 0.060,
        "leak_L3": 0.120,
        "noise_L1": 1.15,
        "noise_L2": 1.35,
        "noise_L3": 1.70,
        "edge_L1": 0.15,
        "edge_L2": 0.22,
        "edge_L3": 0.35,
    },
    "reproducibility": {
        "double_run": True,
    },
    "fault_inject": {},
    "ladder": [
        {"label": "LADDER_L1_MILD", "leak_strength": 0.16},
        {"label": "LADDER_L2_MODERATE", "leak_strength": 0.30},
        {"label": "LADDER_L3_SEVERE", "leak_strength": 0.46},
    ],
}


def deep_merge(base: dict, override: dict) -> dict:
    """递归合并：override 中的标量/列表直接覆盖，字典继续递归。"""
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def default_config() -> dict:
    return copy.deepcopy(DEFAULT_CONFIG)


def config_from_dict(data: dict) -> dict:
    cfg = deep_merge(DEFAULT_CONFIG, data or {})
    validate_config(cfg)
    return cfg


def load_config(path: str | os.PathLike) -> dict:
    path = os.fspath(path)
    if not os.path.isfile(path):
        raise ConfigError(f"配置文件不存在: {path}", field="config_path",
                          details={"path": path})
    try:
        with open(path, "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except json.JSONDecodeError as exc:
        raise ConfigError(
            f"配置 JSON 解析失败: {path} 第 {exc.lineno} 行第 {exc.colno} 列: {exc.msg}",
            field="config", details={"path": path}) from exc
    except OSError as exc:
        raise ConfigError(f"配置文件无法读取: {path}: {exc}", field="config_path") from exc
    if not isinstance(data, dict):
        raise ConfigError("配置根节点必须是 JSON 对象", field="config")
    cfg = config_from_dict(data)
    cfg["_config_path"] = os.path.abspath(path)
    return cfg


def validate_config(cfg: dict) -> None:
    """对关键配置做基本范围校验，尽早给出 E_CONFIG。"""
    sample = cfg.get("sample", {})
    channels = sample.get("channels", [])
    if not isinstance(channels, list) or len(channels) < 4:
        raise ConfigError("sample.channels 至少需要 4 个谱段通道",
                          field="sample.channels")
    ids = [ch.get("id") for ch in channels]
    if any(not isinstance(cid, str) or not cid.strip() for cid in ids):
        raise ConfigError("每个通道都必须有非空字符串 id", field="sample.channels[*].id")
    if len(set(ids)) != len(ids):
        raise ConfigError(f"通道 id 重复: {sorted({i for i in ids if ids.count(i) > 1})}",
                          field="sample.channels[*].id")
    bd = sample.get("bit_depth")
    if bd not in (8, 10, 12, 16):
        raise ConfigError(f"不支持的位深声明: {bd!r}（支持 8/10/12/16）",
                          field="sample.bit_depth")
    shape = sample.get("shape")
    if not (isinstance(shape, list) and len(shape) == 2
            and all(isinstance(v, int) and 16 <= v <= 4096 for v in shape)):
        raise ConfigError("sample.shape 必须是 [H, W] 且取值在 16..4096",
                          field="sample.shape")
    if not (0.0 <= float(sample.get("leak_strength", 0)) < 1.0):
        raise ConfigError("sample.leak_strength 必须在 [0, 1) 区间",
                          field="sample.leak_strength")
    reg = cfg.get("unmix", {}).get("regularization_strength", 0.0)
    if not (0.0 <= float(reg) <= 1.0):
        raise ConfigError("unmix.regularization_strength 必须在 [0, 1] 区间",
                          field="unmix.regularization_strength")
    lim = cfg.get("estimation", {}).get("condition_limit", 0)
    if float(lim) <= 0:
        raise ConfigError("estimation.condition_limit 必须为正数",
                          field="estimation.condition_limit")
