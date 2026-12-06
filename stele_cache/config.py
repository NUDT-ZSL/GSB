from __future__ import annotations

import copy
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "schema_version": "1.0",
    "node_id": "edge-node-local",
    "cache_capacity_bytes": 67_108_864,
    "window_ms": 90_000,
    "window_boundary": "exclude_start",
    "scoring": {
        "heat_weight": 0.60,
        "cost_weight": 0.40,
        "heat_saturation_requests": 8,
        "cost_saturation_latency_ms": 1_000.0,
        "tiers": [
            {"name": "P3_HIGH_PRIORITY", "min_score": 0.70, "tier_rank": 3},
            {"name": "P2_MEDIUM_PRIORITY", "min_score": 0.40, "tier_rank": 2},
            {"name": "P1_LOW_PRIORITY", "min_score": 0.0, "tier_rank": 1},
        ],
    },
    "prefetch": {
        "enabled": True,
        "lookahead_requests": 1,
        "same_stele_only": True,
        "max_shards_per_request": 1,
    },
    "eviction": {"policy": "priority_lru"},
    "accounting": {
        "default_hit_rate_threshold": 0.60,
        "hit_rate_threshold_by_category": {
            "main_detail": 0.70,
            "margin": 0.55,
            "title": 0.50,
            "colophon": 0.50,
            "restricted_seal": 0.40,
        },
        "top_source_shards": 5,
    },
}


def deep_merge(base: dict[str, Any], override: dict[str, Any] | None) -> dict[str, Any]:
    merged = copy.deepcopy(base)
    if not override:
        return merged
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(merged.get(key), dict):
            merged[key] = deep_merge(merged[key], value)
        else:
            merged[key] = copy.deepcopy(value)
    return merged


def normalize_config(raw: dict[str, Any] | None) -> dict[str, Any]:
    config = deep_merge(DEFAULT_CONFIG, raw or {})
    capacity = int(config["cache_capacity_bytes"])
    if capacity <= 0:
        raise ValueError("cache_capacity_bytes must be positive")
    window_ms = int(config["window_ms"])
    if window_ms <= 0:
        raise ValueError("window_ms must be positive")
    boundary = str(config.get("window_boundary", "exclude_start"))
    if boundary not in {"exclude_start", "include_start"}:
        raise ValueError("window_boundary must be 'exclude_start' or 'include_start'")
    config["cache_capacity_bytes"] = capacity
    config["window_ms"] = window_ms
    config["window_boundary"] = boundary

    scoring = config["scoring"]
    heat_weight = float(scoring["heat_weight"])
    cost_weight = float(scoring["cost_weight"])
    if heat_weight < 0 or cost_weight < 0 or (heat_weight + cost_weight) <= 0:
        raise ValueError("scoring weights must be non-negative and not both zero")
    scoring["heat_weight"] = heat_weight / (heat_weight + cost_weight)
    scoring["cost_weight"] = cost_weight / (heat_weight + cost_weight)
    if float(scoring["heat_saturation_requests"]) <= 0:
        raise ValueError("heat_saturation_requests must be positive")
    if float(scoring["cost_saturation_latency_ms"]) <= 0:
        raise ValueError("cost_saturation_latency_ms must be positive")

    tiers = scoring["tiers"]
    if not tiers:
        raise ValueError("at least one priority tier is required")
    normalized_tiers: list[dict[str, Any]] = []
    for tier in tiers:
        normalized_tiers.append(
            {
                "name": str(tier["name"]),
                "min_score": float(tier["min_score"]),
                "tier_rank": int(tier.get("tier_rank", len(normalized_tiers) + 1)),
            }
        )
    normalized_tiers.sort(key=lambda item: item["min_score"], reverse=True)
    scoring["tiers"] = normalized_tiers

    prefetch = config["prefetch"]
    prefetch["lookahead_requests"] = max(0, int(prefetch["lookahead_requests"]))
    prefetch["max_shards_per_request"] = max(1, int(prefetch["max_shards_per_request"]))
    accounting = config["accounting"]
    threshold = float(accounting["default_hit_rate_threshold"])
    if not 0.0 <= threshold <= 1.0:
        raise ValueError("default hit-rate threshold must be in [0, 1]")
    accounting["default_hit_rate_threshold"] = threshold
    accounting["hit_rate_threshold_by_category"] = {
        str(category): float(value)
        for category, value in dict(accounting.get("hit_rate_threshold_by_category", {})).items()
    }
    accounting["top_source_shards"] = max(1, int(accounting.get("top_source_shards", 5)))
    return config


def threshold_for_category(config: dict[str, Any], category: str | None) -> float:
    accounting = config["accounting"]
    if category and category in accounting["hit_rate_threshold_by_category"]:
        return float(accounting["hit_rate_threshold_by_category"][category])
    return float(accounting["default_hit_rate_threshold"])
