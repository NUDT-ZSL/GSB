"""Configuration loading and validation."""

from __future__ import annotations

import copy
from pathlib import Path
from typing import Any

from .utils import load_json


REQUIRED_PATHS = (
    ("seed",),
    ("window", "start"),
    ("window", "minutes"),
    ("window", "current_time"),
    ("generator", "terminal_count"),
    ("generator", "saturation_truth"),
    ("instance_spec", "current_replicas"),
    ("instance_spec", "capacity_per_replica"),
    ("thresholds", "headroom_trigger_pct"),
    ("thresholds", "target_headroom_pct"),
)


def _get_path(value: dict[str, Any], path: tuple[str, ...]) -> Any:
    cursor: Any = value
    for key in path:
        if not isinstance(cursor, dict) or key not in cursor:
            raise ValueError(f"config is missing required key: {'.'.join(path)}")
        cursor = cursor[key]
    return cursor


def validate_config(config: dict[str, Any]) -> None:
    for path in REQUIRED_PATHS:
        _get_path(config, path)
    if int(config["window"]["minutes"]) <= 0:
        raise ValueError("window.minutes must be positive")
    if int(config["instance_spec"]["current_replicas"]) <= 0:
        raise ValueError("instance_spec.current_replicas must be positive")
    for dimension, capacity in config["instance_spec"]["capacity_per_replica"].items():
        if float(capacity) <= 0:
            raise ValueError(f"capacity_per_replica[{dimension}] must be positive")
    truth = config["generator"]["saturation_truth"]
    missing = [
        dimension
        for dimension in ("connections", "message_rate", "command_rate")
        if dimension not in truth
    ]
    if missing:
        raise ValueError(f"saturation_truth is missing dimensions: {', '.join(missing)}")


def load_config(path: Path, seed: int | None = None) -> dict[str, Any]:
    config = copy.deepcopy(load_json(path))
    if seed is not None:
        config["seed"] = int(seed)
    validate_config(config)
    return config

