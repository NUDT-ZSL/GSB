"""Configuration defaults and merging."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .errors import TaaError


PIPELINE_VERSION = "taa-lab-pipeline-v1"
SNAPSHOT_VERSION = 1


def _camera_path() -> list[dict[str, list[float]]]:
    return [
        {"eye": [0.00, 0.05, 4.60], "target": [0.00, 0.00, -0.20]},
        {"eye": [0.02, 0.06, 4.55], "target": [-0.02, 0.00, -0.20]},
        {"eye": [0.08, 0.08, 4.45], "target": [0.05, 0.00, -0.20]},
        {"eye": [0.14, 0.10, 3.85], "target": [0.10, -0.02, -0.20]},
        {"eye": [0.18, 0.10, 3.25], "target": [0.14, -0.03, -0.20]},
        {"eye": [0.10, 0.05, 3.80], "target": [0.00, 0.00, -0.20]},
        {"eye": [0.00, 0.00, 4.30], "target": [-0.10, 0.00, -0.20]},
        {"eye": [-0.06, 0.00, 4.15], "target": [-0.06, 0.00, -0.20]},
        {"eye": [-0.12, 0.04, 4.25], "target": [-0.12, 0.00, -0.20]},
        {"eye": [-0.18, 0.08, 3.65], "target": [-0.18, 0.00, -0.20]},
        {"eye": [-0.22, 0.10, 3.00], "target": [-0.20, -0.03, -0.20]},
        {"eye": [-0.16, 0.06, 3.70], "target": [-0.10, 0.00, -0.20]},
        {"eye": [-0.05, 0.02, 4.20], "target": [0.00, 0.00, -0.20]},
        {"eye": [0.00, 0.04, 4.50], "target": [0.00, 0.00, -0.20]},
    ]


def default_config() -> dict[str, Any]:
    return {
        "seed": 42,
        "width": 128,
        "height": 88,
        "frame_count": 14,
        "supersample": 4,
        "camera": {
            "fov_y_deg": 48.0,
            "near": 0.05,
            "far": 50.0,
            "path": _camera_path(),
        },
        "showcase": {
            "open": [0.05, 0.10, 0.15, 0.25, 0.50, 0.80, 1.00, 1.00, 1.00, 0.70, 0.35, 0.15, 0.05, 0.00],
            "slide_x": [-0.04, -0.03, -0.02, 0.00, 0.02, 0.04, 0.05, 0.05, 0.04, 0.02, 0.00, -0.02, -0.03, -0.04],
        },
        "lighting": [1.00, 0.98, 1.02, 1.08, 0.92, 0.88, 0.95, 1.05, 1.12, 0.90, 0.98, 1.03, 1.00, 0.99],
        "taa": {
            "base_history_length": 8.0,
            "min_history_length": 1.0,
            "motion_reference_px": 4.0,
            "history_reset_span": 8,
            "fast_motion_threshold_px": 2.5,
            "severe_motion_threshold_px": 8.0,
            "color_threshold": 0.085,
            "depth_relative_threshold": 0.025,
            "normal_angle_deg": 18.0,
            "clamp_margin": 0.035,
            "clamp_insufficient_threshold": 0.06,
            "spatial_edge_threshold": 0.035,
            "spatial_strength": 0.55,
            "motion_confidence_max_px": 256.0,
        },
        "quality": {
            "min_sharpness_ratio_vs_spatial": 0.85,
            "min_sharpness_ratio_vs_reference": 0.55,
            "max_temporal_ratio_vs_raw": 1.00,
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


def merge_config_override(
    base: dict[str, Any],
    override: dict[str, Any],
    path: str | Path | None = None,
) -> dict[str, Any]:
    """Deep-merge a partial patched configuration over an existing scene config."""

    config = _deep_merge(base, override)
    validate_config(config, path)
    return config


def canonical_json(data: Any) -> str:
    return json.dumps(data, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    config = default_config()
    if path is None:
        return config
    config_path = Path(path)
    try:
        override = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise TaaError("E_CONFIG", "configuration file does not exist", path=str(config_path)) from exc
    except json.JSONDecodeError as exc:
        raise TaaError(
            "E_CONFIG",
            f"configuration JSON is invalid: {exc.msg}",
            path=str(config_path),
            details={"line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(override, dict):
        raise TaaError("E_CONFIG", "configuration root must be an object", path=str(config_path))
    config = _deep_merge(config, override)
    validate_config(config, config_path)
    return config


def validate_config(config: dict[str, Any], path: str | Path | None = None) -> None:
    location = str(path) if path is not None else None

    def fail(message: str, **details: Any) -> None:
        raise TaaError("E_CONFIG", message, path=location, details=details)

    width = config.get("width")
    height = config.get("height")
    count = config.get("frame_count")
    if not isinstance(width, int) or not isinstance(height, int) or width < 2 or height < 2:
        fail("width and height must be integers >= 2", width=width, height=height)
    if not isinstance(count, int) or count < 2:
        fail("frame_count must be an integer >= 2", frame_count=count)
    if not isinstance(config.get("supersample"), int) or config["supersample"] < 1:
        fail("supersample must be a positive integer")

    path_rows = config.get("camera", {}).get("path")
    if not isinstance(path_rows, list) or len(path_rows) < count:
        fail("camera.path must contain at least frame_count entries")
    for index, row in enumerate(path_rows[:count]):
        if not isinstance(row, dict) or "eye" not in row or "target" not in row:
            fail("camera path entries need eye and target", frame=index)
        if len(row["eye"]) != 3 or len(row["target"]) != 3:
            fail("camera eye/target must each have three components", frame=index)

    showcase = config.get("showcase")
    if not isinstance(showcase, dict):
        fail("showcase must be an object")
    for key in ("open", "slide_x"):
        values = showcase.get(key)
        if not isinstance(values, list) or len(values) < count:
            fail(f"showcase.{key} must contain at least frame_count entries", key=key)
        if not all(isinstance(value, (int, float)) for value in values[:count]):
            fail(f"showcase.{key} values must be numeric", key=key)
    lighting = config.get("lighting")
    if not isinstance(lighting, list) or len(lighting) < count:
        fail("lighting must contain at least frame_count entries")
