"""Constants and configuration handling."""

from __future__ import annotations

import json
import os
from copy import deepcopy
from typing import Any

from .errors import ConfigError

EDGE_TYPES = ("job_skill", "skill_skill", "resume_skill")
NODE_TYPES = ("job", "skill", "resume")

# Aggregation channels in concatenation order.  Channel position is also the
# feature block index inside every node's fixed-dimension feature vector.
DEFAULT_CHANNELS = ["job_skill", "skill_skill", "resume_skill"]

DEFAULT_CONFIG: dict[str, Any] = {
    "seed": 20261202,
    "sampling": {
        # Fixed neighbour budget K per target job.
        "budget": 12,
        # Down-weight strength lambda for hot degree buckets:
        # item_weight = edge_weight / (1 + lambda * bucket_index).
        "downweight": 1.0,
        # Ordered edge-type channels; block index == position.
        "channels": list(DEFAULT_CHANNELS),
        # Deterministic quota allocation strategy.
        "quota_strategy": "bucket_weighted_largest_remainder",
    },
    "ranking": {
        # Preference/candidate norms below this are treated as degenerate.
        "norm_eps": 1e-12,
        # Relative tolerance for contribution-sum == candidate-score.
        "contrib_tol": 1e-8,
        # Stable secondary sort key for exact score ties.
        "tie_key": "candidate_id",
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    """Recursively merge ``override`` into a copy of ``base``."""
    merged = deepcopy(base)
    for key, value in (override or {}).items():
        if key in merged and isinstance(merged[key], dict) and isinstance(value, dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = deepcopy(value)
    return merged


def normalize_config(config: dict[str, Any] | str | None) -> dict[str, Any]:
    """Accept a config dict, a path to a JSON config, or ``None`` (defaults)."""
    if config is None:
        return deepcopy(DEFAULT_CONFIG)
    if isinstance(config, str):
        path = config
        if not os.path.exists(path):
            raise ConfigError(f"config file not found: {path}")
        try:
            with open(path, "r", encoding="utf-8") as handle:
                loaded = json.load(handle)
        except json.JSONDecodeError as exc:
            raise ConfigError(f"invalid JSON config {path}: {exc}") from exc
        config = loaded
    if not isinstance(config, dict):
        raise ConfigError("config must be a JSON object")
    cfg = deep_merge(DEFAULT_CONFIG, config)
    sampling = cfg["sampling"]
    ranking = cfg["ranking"]
    if not isinstance(sampling.get("budget"), int) or isinstance(sampling["budget"], bool) or sampling["budget"] < 1:
        raise ConfigError("sampling.budget must be a positive integer")
    if not isinstance(sampling.get("downweight"), (int, float)) or sampling["downweight"] < 0:
        raise ConfigError("sampling.downweight must be a non-negative number")
    channels = sampling.get("channels")
    if not isinstance(channels, list) or not channels or any(c not in EDGE_TYPES for c in channels):
        raise ConfigError(f"sampling.channels must be a non-empty subset/order of {EDGE_TYPES}")
    if len(set(channels)) != len(channels):
        raise ConfigError("sampling.channels must not contain duplicates")
    if not isinstance(ranking.get("norm_eps"), (int, float)) or ranking["norm_eps"] <= 0:
        raise ConfigError("ranking.norm_eps must be a positive number")
    if not isinstance(ranking.get("contrib_tol"), (int, float)) or ranking["contrib_tol"] <= 0:
        raise ConfigError("ranking.contrib_tol must be a positive number")
    return cfg
