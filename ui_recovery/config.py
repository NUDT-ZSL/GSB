"""Configuration loading and validation."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .errors import BusinessError, E_CONFIG


DEFAULT_CONFIG: dict[str, Any] = {
    "normalization": {
        "base_width": 1280.0,
        "base_height": 800.0,
        "report_pixels": True,
        "report_relative": True,
    },
    "limits": {
        "max_width": 10000,
        "max_height": 10000,
        "max_pixels": 60000000,
    },
    "thresholds": {
        "edge_percentile": 79.0,
        "edge_floor": 10.0,
        "contrast_floor": 13.0,
        "min_relative_width": 0.013,
        "min_relative_height": 0.015,
        "max_candidate_area_fraction": 0.22,
        "border_band_ratio": 0.045,
        "border_coverage_min": 0.22,
        "candidate_iou_merge": 0.62,
        "adhesion_min_line_ratio": 0.62,
        "adhesion_area_coverage": 0.86,
        "row_center_tolerance": 0.58,
        "version_match_iou": 0.42,
    },
    "theme": {
        "light": {
            "background": [246, 247, 249],
            "accent": [31, 111, 235],
            "disabled_contrast_ratio": 0.48,
            "focus_min_band_px": 2.0,
            "overlay_colors": [[255, 255, 255], [170, 180, 195]],
        },
        "dark": {
            "background": [26, 29, 34],
            "accent": [89, 166, 255],
            "disabled_contrast_ratio": 0.42,
            "focus_min_band_px": 2.0,
            "overlay_colors": [[255, 255, 255], [95, 105, 120]],
        },
    },
    "classification": {
        "checkbox_max_aspect": 1.45,
        "checkbox_min_aspect": 0.66,
        "input_min_aspect": 1.7,
        "dropdown_min_aspect": 1.45,
        "button_min_aspect": 1.15,
        "chevron_right_fraction": 0.21,
        "flat_fill_tolerance": 24.0,
    },
    "states": {
        "disabled_min_score": 0.55,
        "focus_min_score": 0.28,
        "selected_min_score": 0.48,
        "contrast_normalization_floor": 0.18,
    },
    "review": {
        "confidence_threshold": 0.64,
        "max_items": 200,
        "write_thumbnails": False,
        "thumbnail_size": [160, 96],
    },
    "output": {
        "schema_version": "1.0",
    },
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = _deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def load_json(path: str | Path, *, kind: str = "configuration") -> Any:
    source = Path(path)
    if not source.is_file():
        raise BusinessError(E_CONFIG, f"{kind} file not found: {source}", {"path": str(source)})
    try:
        with source.open("r", encoding="utf-8") as handle:
            return json.load(handle)
    except (OSError, UnicodeError, json.JSONDecodeError) as exc:
        raise BusinessError(
            E_CONFIG,
            f"cannot read {kind} JSON: {source}",
            {"path": str(source), "reason": str(exc)},
        ) from exc


def load_config(path: str | Path | None) -> dict[str, Any]:
    if path is None:
        return copy.deepcopy(DEFAULT_CONFIG)
    raw = load_json(path, kind="configuration")
    if not isinstance(raw, dict):
        raise BusinessError(E_CONFIG, "configuration root must be a JSON object", {"path": str(path)})
    merged = _deep_merge(DEFAULT_CONFIG, raw)
    validate_config(merged)
    return merged


def _as_positive_number(value: Any, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or value <= 0:
        raise BusinessError(E_CONFIG, f"{label} must be a positive number", {"value": value})
    return float(value)


def validate_config(config: dict[str, Any]) -> None:
    limits = config["limits"]
    _as_positive_number(limits.get("max_width"), "limits.max_width")
    _as_positive_number(limits.get("max_height"), "limits.max_height")
    _as_positive_number(limits.get("max_pixels"), "limits.max_pixels")
    norm = config["normalization"]
    _as_positive_number(norm.get("base_width"), "normalization.base_width")
    _as_positive_number(norm.get("base_height"), "normalization.base_height")
    review = config["review"]
    threshold = review.get("confidence_threshold")
    if not isinstance(threshold, (int, float)) or not 0.0 <= float(threshold) <= 1.0:
        raise BusinessError(
            E_CONFIG,
            "review.confidence_threshold must be in [0, 1]",
            {"value": threshold},
        )
    iou = config["thresholds"].get("version_match_iou")
    if not isinstance(iou, (int, float)) or not 0.0 < float(iou) <= 1.0:
        raise BusinessError(
            E_CONFIG,
            "thresholds.version_match_iou must be in (0, 1]",
            {"value": iou},
        )
