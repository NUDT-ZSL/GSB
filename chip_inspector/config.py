"""Configuration defaults and deterministic override merging."""

from __future__ import annotations

import copy
import json
from pathlib import Path
from typing import Any

from .errors import BusinessError, E_INPUT_INVALID

ALGORITHM_VERSION = "cross-section-bench-v1"

DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": 1,
    "algorithm_version": ALGORITHM_VERSION,
    "vignetting": {
        "radial_bins": 18,
        "background_quantile": 30.0,
        "sample_stride": 3,
        "center_search_radius": 12.0,
        "center_search_step": 3.0,
        "max_gain": 2.80,
        "min_gain": 1.0,
        "minimum_background_reduction": 0.30,
        "minimum_ball_reduction": 0.25,
        "maximum_gain_truth_mae": 0.08,
        "minimum_gain_truth_correlation": 0.90,
        "maximum_background_nu_delta_vs_truth": 0.035,
        "maximum_ball_nu_delta_vs_truth": 0.040,
    },
    "denoise": {
        "guided_radius": 3,
        "epsilon_noise_scale": 1.25,
        "max_flat_residual_noise": 0.012,
        "min_gradient_keep_ratio": 0.68,
    },
    "deconvolution": {
        "sigma_min": 0.55,
        "sigma_max": 1.75,
        "sigma_scale": 1.0,
        "sigma_override": None,
        "multiscale_sigma_calibration": 0.35,
        "ball_width_sigma_slope": 1.587,
        "ball_width_sigma_intercept": -0.920,
        "sigma_operational_bias": 0.18,
        "ball_peak_threshold": 0.42,
        "ball_min_center_distance": 26.0,
        "ball_candidate_limit": 8,
        "minimum_ball_edge_objects": 2,
        "edge_consistency_tolerance": 0.48,
        "iteration_base": 9.0,
        "iteration_sigma_gain": 13.0,
        "iterations_extra": 0.0,
        "iterations_override": None,
        "iterations_min": 5,
        "iterations_max": 40,
        "relaxation": 0.95,
        "epsilon": 1e-5,
        "edge_percentile": 94.0,
        "highlight_percentile": 78.0,
        "highlight_dilate": 2,
        "min_highlight_edge_pixels": 80,
        "profile_edge_points": 160,
        "sharpness_gain_floor": 1.02,
        "sharpness_reference_floor": 0.72,
        "sharpness_reference_ceiling": 1.60,
        "ghost_ratio_limit": 1.80,
        "maximum_halo_error_after": 0.075,
        "max_structural_p95_increase_px": 0.35,
        "maximum_sigma_truth_error_px": 0.40,
    },
    "geometry": {
        "radial_k_min": -0.12,
        "radial_k_max": 0.12,
        "radial_k_step": 0.002,
        "marker_smooth_sigma": 1.0,
        "marker_radius": 5.0,
        "marker_min_contrast": 0.07,
        "marker_raw_search_radius": 34.0,
        "marker_residual_search_radius": 9.0,
        "marker_residual_limit_px": 1.0,
        "marker_centroid_shift_limit_px": 0.20,
    },
    "contours": {
        "normal_search_radius_px": 2.5,
        "normal_search_step_px": 0.25,
        "minimum_edge_gradient": 0.008,
        "edge_gradient_percentile_scale": 0.45,
        "point_deviation_limit_px": 1.8,
        "object_p95_deviation_limit_px": 1.4,
        "minimum_contour_coverage": 0.75,
        "wire_endpoint_margin_points": 6,
    },
    "fusion": {
        "display_stretch": True,
        "display_crop_px": 20,
    },
    "quality": {
        "require_all_checks": True,
    },
    "samples": {},
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path: Path | None) -> dict[str, Any]:
    config = copy.deepcopy(DEFAULT_CONFIG)
    if path is None:
        return config
    if not path.exists():
        raise BusinessError(
            E_INPUT_INVALID, "Configuration file does not exist.", {"path": str(path)}
        )
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise BusinessError(
            E_INPUT_INVALID,
            "Configuration file is not valid JSON.",
            {"path": str(path), "error": str(exc)},
        ) from exc
    if not isinstance(payload, dict):
        raise BusinessError(
            E_INPUT_INVALID, "Configuration root must be an object."
        )
    default_payload = payload.pop("default", payload)
    config = deep_merge(config, default_payload)
    if "samples" in payload:
        config["samples"] = deep_merge(
            config.get("samples", {}), payload["samples"]
        )
    return config


def _parse_scalar(text: str) -> Any:
    try:
        return json.loads(text)
    except json.JSONDecodeError:
        if text.lower() in {"true", "false"}:
            return text.lower() == "true"
        if text.lower() in {"none", "null"}:
            return None
        try:
            return float(text)
        except ValueError:
            return text


def apply_cli_sets(config: dict[str, Any], assignments: list[str]) -> dict[str, Any]:
    result = copy.deepcopy(config)
    for assignment in assignments:
        if "=" not in assignment:
            raise BusinessError(
                E_INPUT_INVALID,
                "Override must use dotted.path=value syntax.",
                {"assignment": assignment},
            )
        path, raw_value = assignment.split("=", 1)
        parts = [part for part in path.split(".") if part]
        if len(parts) < 2:
            raise BusinessError(
                E_INPUT_INVALID,
                "Override path is too short.",
                {"assignment": assignment},
            )
        value = _parse_scalar(raw_value)
        if parts[0].startswith("sample_"):
            sample_id = parts[0]
            target = result.setdefault("samples", {}).setdefault(sample_id, {})
            parts = parts[1:]
        else:
            target = result
        for part in parts[:-1]:
            next_value = target.get(part)
            if not isinstance(next_value, dict):
                next_value = {}
                target[part] = next_value
            target = next_value
        target[parts[-1]] = value
    return result


def effective_sample_config(
    config: dict[str, Any], sample_id: str
) -> dict[str, Any]:
    sample_override = config.get("samples", {}).get(sample_id, {})
    effective = deep_merge(
        {key: value for key, value in config.items() if key != "samples"},
        sample_override if isinstance(sample_override, dict) else {},
    )
    effective.pop("samples", None)
    return effective

