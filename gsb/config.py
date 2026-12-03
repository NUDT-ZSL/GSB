"""Configuration loading, strict schema validation and parameter errors."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any, Callable

from .errors import ConfigError, ParameterError
from .io_utils import read_json


DEFAULT_CONFIG: dict[str, Any] = {
    "block": {"height": 24, "width": 24},
    "lighting": {
        "poly_degree": 2,
        "residual_threshold": 12.0,
        "edge_band_fraction": 0.15,
        "robust_iterations": 2,
    },
    "dictionary": {
        "blocks": 96,
        "rank": 12,
        "trim_mad_k": 3.0,
        "iterations": 3,
    },
    "detection": {
        "residual_threshold": 1.05,
        "min_region_area_px": 240,
        "max_region_area_fraction": 0.30,
        "min_region_residual_factor": 0.95,
        "thin_aspect_ratio": 4.0,
        "thin_max_width_px": 48,
        "thin_residual_factor": 1.05,
        "max_region_aspect_ratio": 18.0,
        "pixel_residual_threshold": 1.0,
        "thin_pixel_mad_k": 1.0,
        "pixel_dilation_px": 1,
        "merge_along_gap_blocks": 1,
        "merge_perp_gap_blocks": 0,
        "confidence_confirm": 0.72,
        "confidence_suspect": 0.30,
        "confidence_reference_strength": 2.2,
    },
}


_REQUIRED_LEAVES = (
    "block.height",
    "block.width",
    "lighting.poly_degree",
    "lighting.residual_threshold",
    "lighting.edge_band_fraction",
    "lighting.robust_iterations",
    "dictionary.blocks",
    "dictionary.rank",
    "dictionary.trim_mad_k",
    "dictionary.iterations",
    "detection.residual_threshold",
    "detection.min_region_area_px",
    "detection.max_region_area_fraction",
    "detection.min_region_residual_factor",
    "detection.thin_aspect_ratio",
    "detection.thin_max_width_px",
    "detection.thin_residual_factor",
    "detection.max_region_aspect_ratio",
    "detection.pixel_residual_threshold",
    "detection.thin_pixel_mad_k",
    "detection.pixel_dilation_px",
    "detection.merge_along_gap_blocks",
    "detection.merge_perp_gap_blocks",
    "detection.confidence_confirm",
    "detection.confidence_suspect",
    "detection.confidence_reference_strength",
)


def _lookup(obj: Any, dotted: str) -> Any:
    node = obj
    for part in dotted.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(dotted, "缺少必需配置字段")
        node = node[part]
    return node


def _typed(obj: Any, dotted: str, kind: type, minimum=None, maximum=None):
    value = _lookup(obj, dotted)
    if kind is int:
        if isinstance(value, bool) or not isinstance(value, int):
            raise ConfigError(dotted, "字段类型必须为整数")
    elif kind is float:
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ConfigError(dotted, "字段类型必须为数值")
        value = float(value)
    elif kind is str:
        if not isinstance(value, str):
            raise ConfigError(dotted, "字段类型必须为字符串")
    else:
        raise AssertionError(kind)
    if minimum is not None and value < minimum:
        raise ParameterError(dotted, f"数值 {value} 小于下限 {minimum}")
    if maximum is not None and value > maximum:
        raise ParameterError(dotted, f"数值 {value} 大于上限 {maximum}")
    return value


def validate_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ConfigError("config", "配置文件顶层必须是 JSON 对象")
    for dotted in _REQUIRED_LEAVES:
        _lookup(config, dotted)

    normalized = copy.deepcopy(config)
    normalized["block"]["height"] = _typed(config, "block.height", int, 8, 512)
    normalized["block"]["width"] = _typed(config, "block.width", int, 8, 512)
    normalized["lighting"]["poly_degree"] = _typed(
        config, "lighting.poly_degree", int, 1, 6
    )
    normalized["lighting"]["residual_threshold"] = _typed(
        config, "lighting.residual_threshold", float, 0.01
    )
    normalized["lighting"]["edge_band_fraction"] = _typed(
        config, "lighting.edge_band_fraction", float, 0.0, 0.49
    )
    normalized["lighting"]["robust_iterations"] = _typed(
        config, "lighting.robust_iterations", int, 0, 8
    )

    dict_blocks = _typed(config, "dictionary.blocks", int, 2)
    dict_rank = _typed(config, "dictionary.rank", int, 1)
    normalized["dictionary"]["blocks"] = dict_blocks
    normalized["dictionary"]["rank"] = dict_rank
    normalized["dictionary"]["trim_mad_k"] = _typed(
        config, "dictionary.trim_mad_k", float, 0.1, 30.0
    )
    normalized["dictionary"]["iterations"] = _typed(
        config, "dictionary.iterations", int, 1, 10
    )

    detection = normalized["detection"]
    detection["residual_threshold"] = _typed(
        config, "detection.residual_threshold", float, 0.01
    )
    detection["min_region_area_px"] = _typed(
        config, "detection.min_region_area_px", int, 1
    )
    detection["max_region_area_fraction"] = _typed(
        config, "detection.max_region_area_fraction", float, 0.001, 1.0
    )
    detection["min_region_residual_factor"] = _typed(
        config, "detection.min_region_residual_factor", float, 0.0
    )
    detection["thin_aspect_ratio"] = _typed(
        config, "detection.thin_aspect_ratio", float, 1.0
    )
    detection["thin_max_width_px"] = _typed(
        config, "detection.thin_max_width_px", float, 1.0
    )
    detection["thin_residual_factor"] = _typed(
        config, "detection.thin_residual_factor", float, 0.0
    )
    detection["max_region_aspect_ratio"] = _typed(
        config, "detection.max_region_aspect_ratio", float, 1.0
    )
    detection["pixel_residual_threshold"] = _typed(
        config, "detection.pixel_residual_threshold", float, 0.01
    )
    detection["thin_pixel_mad_k"] = _typed(
        config, "detection.thin_pixel_mad_k", float, 0.0, 10.0
    )
    detection["pixel_dilation_px"] = _typed(
        config, "detection.pixel_dilation_px", int, 0, 5
    )
    detection["merge_along_gap_blocks"] = _typed(
        config, "detection.merge_along_gap_blocks", int, 0, 10
    )
    detection["merge_perp_gap_blocks"] = _typed(
        config, "detection.merge_perp_gap_blocks", int, 0, 10
    )
    det_confirm = _typed(config, "detection.confidence_confirm", float, 0.0, 1.0)
    det_suspect = _typed(config, "detection.confidence_suspect", float, 0.0, 1.0)
    if det_suspect > det_confirm:
        raise ParameterError(
            "detection.confidence_suspect",
            "可疑阈值必须不大于确认阈值",
        )
    detection["confidence_confirm"] = det_confirm
    detection["confidence_suspect"] = det_suspect
    detection["confidence_reference_strength"] = _typed(
        config, "detection.confidence_reference_strength", float, 1.001
    )
    return normalized


def load_config(path: str | Path) -> dict[str, Any]:
    raw = read_json(path, field="config")
    return validate_config(raw)


def validate_roll_geometry(config: dict[str, Any], height: int, width: int) -> None:
    bh = int(config["block"]["height"])
    bw = int(config["block"]["width"])
    if bh > height or bw > width:
        field = "block.height" if bh > height else "block.width"
        raise ParameterError(field, "分块尺寸不得大于图像尺寸")
    grid_h = (height + bh - 1) // bh
    grid_w = (width + bw - 1) // bw
    if grid_h * grid_w <= int(config["dictionary"]["blocks"]):
        raise ParameterError(
            "dictionary.blocks",
            f"图像仅产生 {grid_h * grid_w} 个块，少于字典块数",
        )
    if int(config["dictionary"]["rank"]) > int(config["dictionary"]["blocks"]):
        raise ParameterError("dictionary.rank", "字典秩不得大于字典块数")
    if int(config["dictionary"]["rank"]) > bh * bw:
        raise ParameterError("dictionary.rank", "字典秩不得大于单块像素数")
