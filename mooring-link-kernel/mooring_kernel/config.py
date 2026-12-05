"""Configuration loading and threshold-version selection."""

from __future__ import annotations
import json
from pathlib import Path
from typing import Any


REQUIRED_TOP_LEVEL_KEYS = (
    "seed",
    "generator",
    "window",
    "tide",
    "threshold_versions",
    "segment_rules",
    "attribution_rules",
    "maintenance_rules",
)


def load_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path)
    with config_path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)
    validate_config(config)
    config["_config_path"] = str(config_path.resolve())
    return config


def validate_config(config: dict[str, Any]) -> None:
    missing = [key for key in REQUIRED_TOP_LEVEL_KEYS if key not in config]
    if missing:
        raise ValueError(f"配置缺少必要字段: {', '.join(missing)}")
    window = config["window"]
    if int(window["window_cycles"]) <= 0 or int(window["step_cycles"]) <= 0:
        raise ValueError("window_cycles 与 step_cycles 必须为正整数")
    if int(window["step_cycles"]) > int(window["window_cycles"]):
        raise ValueError("step_cycles 不应大于 window_cycles")
    versions = config["threshold_versions"]
    if not versions:
        raise ValueError("至少需要一个阈值版本")
    indices = [int(item["effective_cycle_index"]) for item in versions]
    if indices != sorted(indices) or len(set(indices)) != len(indices):
        raise ValueError("threshold_versions 必须按 effective_cycle_index 升序且唯一")
    for version in versions:
        thresholds = version["thresholds"]
        for metric in ("latency_ms", "loss_rate", "jitter_ms"):
            pair = thresholds[metric]
            if float(pair["normal_max"]) >= float(pair["degraded_max"]):
                raise ValueError(f"{version['version']} 的 {metric} 阈值必须满足 normal_max < degraded_max")


def threshold_version_at(config: dict[str, Any], cycle_index: int) -> dict[str, Any]:
    """Return the threshold version effective at a cycle."""
    current = config["threshold_versions"][0]
    for version in config["threshold_versions"]:
        if int(version["effective_cycle_index"]) <= int(cycle_index):
            current = version
        else:
            break
    return current


def config_change_cycles(config: dict[str, Any]) -> list[int]:
    return [
        int(version["effective_cycle_index"])
        for version in config["threshold_versions"][1:]
    ]


def segment_rule_for(config: dict[str, Any], segment_key: str) -> dict[str, Any]:
    for rule in config["segment_rules"]:
        if rule["segment_key"] == segment_key:
            return rule
    return {
        "segment_key": segment_key,
        "label": segment_key,
        "threshold_scale": 1.0,
        "risk_weight": 0.5,
    }
