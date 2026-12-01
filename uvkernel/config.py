"""Parameter dictionary, defaults, merging and business validation."""

from __future__ import annotations

import copy
import json
import os
from typing import Any

from .errors import PipelineError, err_camera_missing, err_frame_size_mismatch

SCHEMA_VERSION = "uvkernel-config/v1"


def default_params() -> dict[str, Any]:
    """Return the canonical parameter dictionary (all stages)."""
    return {
        "schema": SCHEMA_VERSION,
        "seed": 20261202,
        "width": 256,
        "height": 192,
        "num_frames": 64,
        # Pinhole camera used to project the 3D skeleton to pixel truth.
        "camera": {"fx": 320.0, "fy": 320.0, "cx": 128.0, "cy": 96.0},
        "scene": {
            "particle_count": 170,
            "front_particle_ratio": 0.45,
            "occlusion_burst": True,
            "water_texture_amp": 1.0,
        },
        "flow": {
            "block_radius": 4,        # matching window is (2r+1) x (2r+1)
            "search_radius": 8,       # integer offset search range
            "conf_match_tau": 12.0,   # RMSE -> match quality scale
            "conf_texture_tau": 14.0, # local std -> texture reliability scale
        },
        "layers": {
            # structural semantic segmentation (tuned on the fixed seed)
            "particle_lum": 132.0,
            "particle_blue": -12.0,
            "particle_edge": 8.0,
            "particle_std": 8.0,
            "particle_min_area": 2,
            "particle_max_area": 75,
            "diver_dark_lum": 118.0,
            "diver_blue_excess": 42.0,
            "diver_min_component": 200,
            "close_radius": 1,
            "hole_max_area": 2000,
            # seed rules for the flow/texture K-means evidence stage
            "min_diver_area": 120,
            "max_particle_area": 64,
            "particle_bright": 150.0,
            "particle_edge": 16.0,
            "diver_seed_lum": 105.0,
            "diver_seed_blue_excess": 58.0,
        },
        "tracking": {
            "skin_r_min": 150,
            "skin_g_min": 118,
            "skin_b_min": 82,
            "skin_rb_max": 128,
            "skin_gb_min": 22,
            "skin_area_min": 24,
            "skin_area_max": 420,
            "hand_gate_px": 16.0,
            "alpha_position": 0.72,
            "beta_velocity": 0.22,
            "direction_speed_eps": 0.25,
        },
        "gesture": {
            "turn_threshold_deg": 34.0,
            "min_turn_score_deg": 28.0,
            "min_switch_separation": 8,
            "min_phase_frames": 6,
            "hold_speed_px": 0.8,
            "switch_tolerance": 2,
        },
        "thresholds": {
            "aepe_max": 1.6,
            "layer_agreement_min": 0.92,
        },
        "output": {
            "dir": os.path.join("results", "uv_run"),
            "write_png_frames": True,
            "write_overlays": True,
        },
        # Optional external frame sequence: path to a .npy/.npz file or a
        # directory of PNG/PPM frames. When set, generation is skipped and
        # the loaded size must match width/height or E_FRAME_SIZE_MISMATCH.
        "input_frames": None,
    }


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``."""
    merged = copy.deepcopy(base)
    for key, value in (override or {}).items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_params_file(path: str) -> dict[str, Any]:
    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise PipelineError("E_CONFIG_INVALID", f"参数文件 {path} 顶层必须是 JSON 对象")
    return data


def resolve_params(overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    return deep_merge(default_params(), overrides or {})


def _is_real_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool) and value == value


def validate_params(params: dict[str, Any],
                    actual_frame_hw: tuple[int, int] | None = None,
                    frame_source: str = "input frames") -> None:
    """Validate resolved parameters; raise :class:`PipelineError` on breach."""
    for key in ("width", "height", "num_frames", "seed"):
        value = params.get(key)
        if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
            raise PipelineError("E_CONFIG_INVALID",
                                f"参数 {key} 必须是正整数，实际为 {value!r}")
    if params["width"] > 1024 or params["height"] > 1024:
        raise PipelineError("E_CONFIG_INVALID", "帧尺寸过大（单边 <= 1024）")
    if params["num_frames"] < 8:
        raise PipelineError("E_CONFIG_INVALID", "num_frames 至少为 8")

    camera = params.get("camera")
    if not isinstance(camera, dict):
        raise err_camera_missing("camera 不是对象")
    missing = [k for k in ("fx", "fy", "cx", "cy")
               if not _is_real_number(camera.get(k))]
    if missing:
        raise err_camera_missing(f"缺少/非法字段 {missing}")
    if camera["fx"] <= 0 or camera["fy"] <= 0:
        raise err_camera_missing("fx/fy 必须为正数")
    if not (0 < camera["cx"] < params["width"] and 0 < camera["cy"] < params["height"]):
        raise err_camera_missing("cx/cy 应落在画幅内")

    flow = params.get("flow", {})
    if not isinstance(flow, dict):
        raise PipelineError("E_CONFIG_INVALID", "flow 必须是对象")
    block_radius = flow.get("block_radius", 4)
    search_radius = flow.get("search_radius", 8)
    if not isinstance(block_radius, int) or isinstance(block_radius, bool) \
            or block_radius < 1:
        raise PipelineError("E_CONFIG_INVALID", "flow.block_radius 必须是 >=1 的整数")
    if not isinstance(search_radius, int) or isinstance(search_radius, bool) \
            or search_radius < 1:
        raise PipelineError("E_CONFIG_INVALID", "flow.search_radius 必须是 >=1 的整数")

    thr = params.get("thresholds", {})
    for key in ("aepe_max", "layer_agreement_min"):
        if not _is_real_number(thr.get(key)) or thr[key] < 0:
            raise PipelineError("E_CONFIG_INVALID", f"thresholds.{key} 必须是非负数字")
    if not (0.0 <= float(thr["layer_agreement_min"]) <= 1.0):
        raise PipelineError("E_CONFIG_INVALID", "thresholds.layer_agreement_min 必须在 [0,1]")

    if actual_frame_hw is not None:
        actual_h, actual_w = actual_frame_hw
        if (actual_h, actual_w) != (params["height"], params["width"]):
            raise err_frame_size_mismatch(
                (params["height"], params["width"]),
                (actual_h, actual_w),
                frame_source,
            )


def deterministic_json_dumps(obj: Any) -> str:
    return json.dumps(obj, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def write_json(path: str, obj: Any) -> None:
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as handle:
        handle.write(deterministic_json_dumps(obj))
