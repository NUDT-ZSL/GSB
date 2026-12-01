"""Configuration loading and validation.

The configuration is the single source of truth for the seed, candidate
feature subsets, candidate cluster counts, fold counts and review thresholds.
Everything downstream is derived deterministically from these values.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

CANONICAL_FEATURES = ("sand", "clay", "organic_matter", "ph", "moisture")
SUPPORTED_SCALES = ("standard", "permille")


class ConfigError(ValueError):
    """Raised when the local configuration is inconsistent."""


def _require_int(value: Any, name: str, minimum: int = 0) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise ConfigError(f"{name} must be an integer, got {value!r}")
    if value < minimum:
        raise ConfigError(f"{name} must be >= {minimum}, got {value}")
    return value


def _require_float(value: Any, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ConfigError(f"{name} must be a number, got {value!r}")
    return float(value)


def load_config(path: str | Path) -> dict:
    """Load and validate a JSON configuration file."""
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    return validate_config(config)


def validate_config(config: dict) -> dict:
    required = (
        "seed",
        "n_points",
        "n_groups",
        "candidate_feature_sets",
        "k_range",
        "outer_folds",
        "inner_folds",
        "max_selected_features",
        "penalty_score",
        "dispersion_threshold",
        "tie_tolerance",
        "output_dir",
    )
    missing = [key for key in required if key not in config]
    if missing:
        raise ConfigError(f"missing config keys: {', '.join(missing)}")

    seed = _require_int(config["seed"], "seed")
    n_points = _require_int(config["n_points"], "n_points", minimum=2)
    n_groups = _require_int(config["n_groups"], "n_groups", minimum=2)
    if n_groups > n_points:
        raise ConfigError("n_groups cannot exceed n_points")

    n_horizons = _require_int(config.get("n_horizons", 3), "n_horizons", minimum=1)

    scale = config.get("data_scale", "standard")
    if scale not in SUPPORTED_SCALES:
        raise ConfigError(f"data_scale must be one of {SUPPORTED_SCALES}")

    feature_sets = config["candidate_feature_sets"]
    if not isinstance(feature_sets, list) or not feature_sets:
        raise ConfigError("candidate_feature_sets must be a non-empty list")
    normalized_sets: list[list[str]] = []
    for feature_set in feature_sets:
        if not isinstance(feature_set, list) or not feature_set:
            raise ConfigError("each feature set must be a non-empty list")
        unknown = [feature for feature in feature_set if feature not in CANONICAL_FEATURES]
        if unknown:
            raise ConfigError(f"unknown features: {', '.join(unknown)}")
        if len(set(feature_set)) != len(feature_set):
            raise ConfigError(f"duplicate feature in subset: {feature_set}")
        normalized = [feature for feature in CANONICAL_FEATURES if feature in feature_set]
        if normalized not in normalized_sets:
            normalized_sets.append(normalized)

    k_range = config["k_range"]
    if not isinstance(k_range, list) or len(k_range) != 2:
        raise ConfigError("k_range must be a [min_k, max_k] list")
    min_k, max_k = (_require_int(value, "k_range value", minimum=2) for value in k_range)
    if min_k > max_k:
        raise ConfigError("k_range min cannot exceed max")
    candidate_ks = list(range(min_k, max_k + 1))

    outer_folds = _require_int(config["outer_folds"], "outer_folds", minimum=2)
    inner_folds = _require_int(config["inner_folds"], "inner_folds", minimum=2)
    if outer_folds > n_points:
        raise ConfigError("outer_folds cannot exceed n_points")

    max_selected = _require_int(
        config["max_selected_features"], "max_selected_features", minimum=1
    )
    penalty_score = _require_float(config["penalty_score"], "penalty_score")
    if penalty_score >= 0:
        raise ConfigError("penalty_score must be negative so penalized combos rank last")
    dispersion_threshold = _require_float(
        config["dispersion_threshold"], "dispersion_threshold"
    )
    if dispersion_threshold <= 0:
        raise ConfigError("dispersion_threshold must be positive")
    tie_tolerance = _require_float(config["tie_tolerance"], "tie_tolerance")
    if tie_tolerance < 0:
        raise ConfigError("tie_tolerance must be non-negative")

    if not isinstance(config["output_dir"], str) or not config["output_dir"]:
        raise ConfigError("output_dir must be a non-empty string")

    validated = dict(config)
    validated.update(
        {
            "seed": seed,
            "n_points": n_points,
            "n_groups": n_groups,
            "n_horizons": n_horizons,
            "data_scale": scale,
            "candidate_feature_sets": normalized_sets,
            "k_range": [min_k, max_k],
            "candidate_ks": candidate_ks,
            "outer_folds": outer_folds,
            "inner_folds": inner_folds,
            "max_selected_features": max_selected,
            "penalty_score": penalty_score,
            "dispersion_threshold": dispersion_threshold,
            "tie_tolerance": tie_tolerance,
        }
    )
    return validated
