"""Deterministic synthetic gray-scale fabric roll generator."""

from __future__ import annotations

import copy
import math
from pathlib import Path
from typing import Any

import numpy as np

from .errors import ConfigError, ParameterError
from .io_utils import read_json, save_npy, write_json, write_png


CATEGORY_ID = {"broken_end": 1, "hole": 2, "oil": 3}
CATEGORY_NAME = {value: key for key, value in CATEGORY_ID.items()}


DEFAULT_GENERATOR_CONFIG: dict[str, Any] = {
    "seed": 20261204,
    "width": 480,
    "height": 720,
    "pixels_per_meter": 75.0,
    "lighting": {
        "center_brightness": 1.0,
        "edge_brightness": 0.52,
        "noise_sigma": 2.6,
        "base_reflectance": 176.0,
    },
    "texture": {
        "period_x_px": 12.0,
        "period_y_px": 12.0,
        "amplitude_x": 7.0,
        "amplitude_y": 5.5,
        "diagonal_amplitude": 3.0,
    },
    "rolls": [],
}


def _require(obj: dict[str, Any], path: str) -> Any:
    node: Any = obj
    for part in path.split("."):
        if not isinstance(node, dict) or part not in node:
            raise ConfigError(path, "缺少必需配置字段")
        node = node[part]
    return node


def _int(obj: dict[str, Any], path: str, minimum: int, maximum: int) -> int:
    value = _require(obj, path)
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(path, "字段类型必须为整数")
    if value < minimum or value > maximum:
        raise ParameterError(path, f"数值必须在 [{minimum}, {maximum}] 内")
    return value


def _float(obj: dict[str, Any], path: str, minimum: float, maximum: float) -> float:
    value = _require(obj, path)
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(path, "字段类型必须为数值")
    value = float(value)
    if not math.isfinite(value) or value < minimum or value > maximum:
        raise ParameterError(path, f"数值必须在 [{minimum}, {maximum}] 内")
    return value


def validate_generator_config(config: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(config, dict):
        raise ConfigError("config", "生成器配置顶层必须是 JSON 对象")
    normalized = copy.deepcopy(config)
    normalized["seed"] = _int(config, "seed", 0, 2**63 - 1)
    normalized["width"] = _int(config, "width", 128, 8192)
    normalized["height"] = _int(config, "height", 128, 16384)
    normalized["pixels_per_meter"] = _float(
        config, "pixels_per_meter", 1.0, 10000.0
    )
    normalized["lighting"]["center_brightness"] = _float(
        config, "lighting.center_brightness", 0.2, 2.0
    )
    normalized["lighting"]["edge_brightness"] = _float(
        config, "lighting.edge_brightness", 0.05, 2.0
    )
    normalized["lighting"]["noise_sigma"] = _float(
        config, "lighting.noise_sigma", 0.0, 50.0
    )
    normalized["lighting"]["base_reflectance"] = _float(
        config, "lighting.base_reflectance", 20.0, 250.0
    )
    normalized["texture"]["period_x_px"] = _float(
        config, "texture.period_x_px", 2.0, 256.0
    )
    normalized["texture"]["period_y_px"] = _float(
        config, "texture.period_y_px", 2.0, 256.0
    )
    normalized["texture"]["amplitude_x"] = _float(
        config, "texture.amplitude_x", 0.0, 40.0
    )
    normalized["texture"]["amplitude_y"] = _float(
        config, "texture.amplitude_y", 0.0, 40.0
    )
    normalized["texture"]["diagonal_amplitude"] = _float(
        config, "texture.diagonal_amplitude", 0.0, 40.0
    )
    rolls = _require(config, "rolls")
    if not isinstance(rolls, list) or not rolls:
        raise ConfigError("rolls", "必须为非空数组")
    seen_ids: set[str] = set()
    for idx, roll in enumerate(rolls):
        prefix = f"rolls[{idx}]"
        if not isinstance(roll, dict):
            raise ConfigError(prefix, "卷配置必须为 JSON 对象")
        roll_id = _require(roll, "roll_id")
        if not isinstance(roll_id, str) or not roll_id:
            raise ConfigError(f"{prefix}.roll_id", "卷号必须为非空字符串")
        if roll_id in seen_ids:
            raise ParameterError(f"{prefix}.roll_id", "卷号重复")
        seen_ids.add(roll_id)
        _int(roll, "seed", 0, 2**63 - 1)
        _float(roll, "start_meter", 0.0, 1e6)
        defects = _require(roll, "defects")
        if not isinstance(defects, list) or not defects:
            raise ConfigError(f"{prefix}.defects", "必须为非空数组")
        seen_defects: set[str] = set()
        for d_idx, defect in enumerate(defects):
            d_prefix = f"{prefix}.defects[{d_idx}]"
            if not isinstance(defect, dict):
                raise ConfigError(d_prefix, "疵点配置必须为 JSON 对象")
            defect_id = _require(defect, "id")
            kind = _require(defect, "kind")
            if not isinstance(defect_id, str) or not defect_id:
                raise ConfigError(f"{d_prefix}.id", "疵点编号必须为非空字符串")
            if defect_id in seen_defects:
                raise ParameterError(f"{d_prefix}.id", "疵点编号重复")
            seen_defects.add(defect_id)
            if kind not in CATEGORY_ID:
                raise ParameterError(
                    f"{d_prefix}.kind",
                    "疵点类别必须为 broken_end、hole 或 oil",
                )
            _float(defect, "x_frac", 0.02, 0.98)
            _float(defect, "y_frac", 0.02, 0.98)
            _float(defect, "contrast", 1.0, 160.0)
            if kind == "broken_end":
                _float(defect, "length_frac", 0.01, 0.95)
                _float(defect, "width_px", 1.0, 128.0)
            elif kind == "hole":
                _float(defect, "radius_px", 2.0, 256.0)
            else:
                _float(defect, "width_px", 2.0, 512.0)
                _float(defect, "height_px", 2.0, 512.0)
                _float(defect, "angle_deg", -180.0, 180.0)
    return normalized


def load_generator_config(path: str | Path) -> dict[str, Any]:
    return validate_generator_config(read_json(path, field="generator_config"))


def _texture_field(
    width: int, height: int, texture: dict[str, Any]
) -> np.ndarray:
    yy, xx = np.mgrid[0:height, 0:width]
    px = float(texture["period_x_px"])
    py = float(texture["period_y_px"])
    ax = float(texture["amplitude_x"])
    ay = float(texture["amplitude_y"])
    ad = float(texture["diagonal_amplitude"])
    field = (
        ax * np.sin(2.0 * np.pi * xx / px + 0.61)
        + ay * np.cos(2.0 * np.pi * yy / py - 0.18)
        + ad * np.sin(2.0 * np.pi * (xx / px + yy / py) + 0.94)
        + 0.55 * ad * np.cos(2.0 * np.pi * (xx / px - yy / py) - 0.37)
    )
    return field


def _add_broken_end(
    layer: np.ndarray, defect: dict[str, Any], height: int, width: int
) -> np.ndarray:
    cx = float(defect["x_frac"]) * width
    cy = float(defect["y_frac"]) * height
    length = float(defect["length_frac"]) * height
    line_width = float(defect["width_px"])
    y0 = max(0, int(round(cy - length / 2.0)))
    y1 = min(height, int(round(cy + length / 2.0)))
    sigma = max(0.7, line_width / 2.5)
    xx = np.arange(width, dtype=np.float64)[None, :]
    profile = np.exp(-0.5 * ((xx - cx) / sigma) ** 2)
    yy = np.arange(height, dtype=np.float64)[:, None]
    taper = np.clip(
        np.minimum(yy - y0 + 1.0, y1 - yy) / max(4.0, line_width), 0.0, 1.0
    )
    layer[y0:y1, :] -= float(defect["contrast"]) * (
        profile * taper[y0:y1, :]
    )
    mask = np.zeros((height, width), dtype=np.uint8)
    half = max(1, int(round(line_width / 2.0)))
    left = max(0, int(round(cx - half)))
    right = min(width, int(round(cx + half)))
    mask[y0:y1, left:right] = CATEGORY_ID["broken_end"]
    return mask


def _add_hole(
    layer: np.ndarray, defect: dict[str, Any], height: int, width: int
) -> np.ndarray:
    cx = float(defect["x_frac"]) * width
    cy = float(defect["y_frac"]) * height
    radius = float(defect["radius_px"])
    yy, xx = np.mgrid[0:height, 0:width]
    radius_sq = (xx - cx) ** 2 + (yy - cy) ** 2
    sigma = max(1.0, radius / 1.65)
    core = np.exp(-0.5 * radius_sq / (sigma * sigma))
    rim = 0.22 * np.exp(-0.5 * ((np.sqrt(radius_sq) - radius) / (radius * 0.35)) ** 2)
    layer -= float(defect["contrast"]) * core
    layer += 0.35 * float(defect["contrast"]) * rim
    mask = np.zeros((height, width), dtype=np.uint8)
    mask[radius_sq <= radius * radius] = CATEGORY_ID["hole"]
    return mask


def _add_oil(
    layer: np.ndarray, defect: dict[str, Any], height: int, width: int
) -> np.ndarray:
    cx = float(defect["x_frac"]) * width
    cy = float(defect["y_frac"]) * height
    w = float(defect["width_px"])
    h = float(defect["height_px"])
    angle = math.radians(float(defect["angle_deg"]))
    yy, xx = np.mgrid[0:height, 0:width]
    dx = xx - cx
    dy = yy - cy
    u = math.cos(angle) * dx + math.sin(angle) * dy
    v = -math.sin(angle) * dx + math.cos(angle) * dy
    q = (u / max(1.0, w / 2.0)) ** 2 + (v / max(1.0, h / 2.0)) ** 2
    blob = np.exp(-1.55 * q**1.35)
    mottling = 1.0 + 0.16 * np.sin(0.21 * xx + 0.17 * yy) + 0.09 * np.cos(
        0.34 * xx - 0.12 * yy
    )
    layer -= float(defect["contrast"]) * blob * mottling
    mask = np.zeros((height, width), dtype=np.uint8)
    mask[q <= 1.0] = CATEGORY_ID["oil"]
    return mask


def _pixel_bbox(mask: np.ndarray) -> list[int]:
    ys, xs = np.nonzero(mask)
    return [int(xs.min()), int(ys.min()), int(xs.max() + 1), int(ys.max() + 1)]


def generate_roll(
    roll: dict[str, Any],
    base_config: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, dict[str, Any], dict[str, Any], dict[str, Any]]:
    width = int(base_config["width"])
    height = int(base_config["height"])
    ppm = float(base_config["pixels_per_meter"])
    rng = np.random.Generator(np.random.PCG64(int(roll["seed"])))
    yy, xx = np.mgrid[0:height, 0:width]
    u = (2.0 * xx / max(1, width - 1) - 1.0)
    v = (2.0 * yy / max(1, height - 1) - 1.0)
    center = float(base_config["lighting"]["center_brightness"])
    edge = float(base_config["lighting"]["edge_brightness"])
    illumination = center - (center - edge) * (0.88 * u * u + 0.12 * v * v)
    illumination = np.clip(illumination, 0.05, 2.0)

    texture = _texture_field(width, height, base_config["texture"])
    reflectance = float(base_config["lighting"]["base_reflectance"]) + texture

    truth = np.zeros((height, width), dtype=np.uint8)
    defects_meta: list[dict[str, Any]] = []
    for defect in roll["defects"]:
        mask = np.zeros((height, width), dtype=np.uint8)
        kind = defect["kind"]
        if kind == "broken_end":
            mask = _add_broken_end(reflectance, defect, height, width)
        elif kind == "hole":
            mask = _add_hole(reflectance, defect, height, width)
        else:
            mask = _add_oil(reflectance, defect, height, width)
        truth[mask != 0] = mask[mask != 0]
        x0, y0, x1, y1 = _pixel_bbox(mask)
        start_meter = float(roll["start_meter"]) + y0 / ppm
        end_meter = float(roll["start_meter"]) + y1 / ppm
        defects_meta.append(
            {
                "id": defect["id"],
                "kind": kind,
                "kind_id": CATEGORY_ID[kind],
                "pixel_bbox_xyxy": [x0, y0, x1, y1],
                "pixel_size_wh": [x1 - x0, y1 - y0],
                "meter_start": round(start_meter, 6),
                "meter_end": round(end_meter, 6),
                "area_px": int(np.count_nonzero(mask)),
            }
        )

    noise = rng.normal(0.0, float(base_config["lighting"]["noise_sigma"]), (height, width))
    image = np.clip(reflectance * illumination + noise, 0.0, 255.0).astype(np.uint8)

    total_length_m = height / ppm
    tick_interval = 1.0
    ticks = []
    tick = 0.0
    while float(roll["start_meter"]) + tick <= float(roll["start_meter"]) + total_length_m:
        ticks.append(
            {
                "meter": round(float(roll["start_meter"]) + tick, 6),
                "y_px": int(round(tick * ppm)),
            }
        )
        tick += tick_interval
    meters = {
        "roll_id": roll["roll_id"],
        "start_meter": float(roll["start_meter"]),
        "end_meter": round(float(roll["start_meter"]) + total_length_m, 6),
        "pixels_per_meter": ppm,
        "length_px": height,
        "width_px": width,
        "tick_interval_m": tick_interval,
        "ticks": ticks,
    }
    truth_meta = {
        "roll_id": roll["roll_id"],
        "seed": int(roll["seed"]),
        "image_shape_hw": [height, width],
        "pixels_per_meter": ppm,
        "start_meter": float(roll["start_meter"]),
        "defects": defects_meta,
    }
    return image, truth, truth_meta, meters, {"illumination": illumination}


def generate_dataset(config: dict[str, Any], output_dir: str | Path) -> list[dict[str, Any]]:
    config = validate_generator_config(config)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    records: list[dict[str, Any]] = []
    for roll in config["rolls"]:
        roll_id = roll["roll_id"]
        roll_dir = output_dir / roll_id
        roll_dir.mkdir(parents=True, exist_ok=True)
        image, truth, truth_meta, meters, _diagnostics = generate_roll(roll, config)

        image_name = "fabric.npy"
        truth_name = "truth_mask.npy"
        save_npy(roll_dir / image_name, image)
        save_npy(roll_dir / truth_name, truth)
        write_png(roll_dir / "fabric.png", image)
        truth_preview = np.where(
            truth == 0,
            0,
            np.where(truth == 1, 96, np.where(truth == 2, 176, 255)),
        ).astype(np.uint8)
        write_png(roll_dir / "truth_mask.png", truth_preview)
        write_json(roll_dir / "meters.json", meters)
        write_json(roll_dir / "truth_metadata.json", truth_meta)
        roll_record = {
            "schema_version": "1.0",
            "roll_id": roll_id,
            "seed": int(roll["seed"]),
            "image_file": image_name,
            "image_preview_file": "fabric.png",
            "meters_file": "meters.json",
            "truth_mask_file": truth_name,
            "truth_metadata_file": "truth_metadata.json",
        }
        write_json(roll_dir / "roll.json", roll_record)
        records.append(
            {
                "roll_id": roll_id,
                "roll_dir": str(roll_dir),
                "defect_count": len(truth_meta["defects"]),
                "image_shape_hw": truth_meta["image_shape_hw"],
            }
        )
    write_json(output_dir / "dataset_index.json", {"rolls": records})
    return records
