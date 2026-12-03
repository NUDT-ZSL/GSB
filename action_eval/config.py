"""Configuration loading and normalization."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from .errors import ConfigError


DEFAULT_CONFIG: dict[str, Any] = {
    "seed": 20261204,
    "bootstrap_samples": 1000,
    "confidence_level": 0.95,
    "cutoff": 10,
    "relevance_threshold": 1.0,
    "ndcg_gain": "exponential",
    "reference_tolerance": 1e-9,
    "quantile_levels": [0.025, 0.1, 0.25, 0.5, 0.75, 0.9, 0.975],
    "input": {
        "queries": "data/queries.jsonl",
        "relevance": "data/relevance.jsonl",
        "rankings": "data/rankings.jsonl",
        "truth": "data/truth.json",
    },
    "output_dir": "output",
}


def _first(raw: dict[str, Any], names: tuple[str, ...], default=None):
    for name in names:
        if name in raw and raw[name] is not None:
            return raw[name]
    return default


def _nested(raw: dict[str, Any], section: str, name: str, default=None):
    value = raw.get(section)
    if isinstance(value, dict):
        return value.get(name, default)
    return default


def normalize_config(raw: dict[str, Any], base_dir: Path) -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ConfigError("配置文件根节点必须是 JSON 对象")

    seed = _first(raw, ("seed", "random_seed"), None)
    if seed is None:
        seed = _nested(raw, "bootstrap", "seed", DEFAULT_CONFIG["seed"])
    samples = _first(
        raw,
        ("bootstrap_samples", "bootstrap_iterations", "num_bootstrap"),
        None,
    )
    if samples is None:
        samples = _nested(raw, "bootstrap", "samples", DEFAULT_CONFIG["bootstrap_samples"])
    confidence = _first(
        raw,
        ("confidence_level", "confidence"),
        _nested(raw, "bootstrap", "confidence_level", DEFAULT_CONFIG["confidence_level"]),
    )
    cutoff = _first(raw, ("cutoff", "k", "top_k"), DEFAULT_CONFIG["cutoff"])
    threshold = _first(
        raw,
        ("relevance_threshold", "map_relevance_threshold"),
        DEFAULT_CONFIG["relevance_threshold"],
    )
    gain = _first(raw, ("ndcg_gain", "gain"), DEFAULT_CONFIG["ndcg_gain"])
    tolerance = _first(
        raw,
        ("reference_tolerance", "metric_tolerance"),
        DEFAULT_CONFIG["reference_tolerance"],
    )
    quantile_levels = _first(
        raw,
        ("quantile_levels", "quantiles"),
        DEFAULT_CONFIG["quantile_levels"],
    )
    output_dir = _first(
        raw,
        ("output_dir", "report_dir"),
        _nested(raw, "output", "dir", DEFAULT_CONFIG["output_dir"]),
    )

    input_raw = raw.get("input")
    if not isinstance(input_raw, dict):
        input_raw = raw.get("paths")
    if not isinstance(input_raw, dict):
        input_raw = {}

    def input_path(name: str, default: str) -> str:
        value = input_raw.get(name)
        if value is None and name == "queries":
            value = raw.get("queries_path")
        elif value is None and name == "relevance":
            value = raw.get("relevance_path") or raw.get("annotations_path")
        elif value is None and name == "rankings":
            value = raw.get("rankings_path") or raw.get("results_path")
        elif value is None and name == "truth":
            value = raw.get("truth_path")
        return str(value if value is not None else default)

    try:
        seed = int(seed)
        samples = int(samples)
        cutoff = int(cutoff)
        threshold = float(threshold)
        confidence = float(confidence)
        tolerance = float(tolerance)
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"配置中的数值字段无效: {exc}") from exc

    if samples < 2:
        raise ConfigError("bootstrap_samples 必须是不小于 2 的整数")
    if cutoff < 1:
        raise ConfigError("cutoff/k 必须是正整数")
    if not 0.0 < confidence < 1.0:
        raise ConfigError("confidence_level 必须位于 (0, 1) 内")
    if tolerance < 0.0:
        raise ConfigError("reference_tolerance 必须大于等于 0")
    if gain not in {"exponential", "linear"}:
        raise ConfigError("ndcg_gain 仅支持 exponential 或 linear")
    if not isinstance(quantile_levels, list) or not quantile_levels:
        raise ConfigError("quantile_levels 必须是非空数组")
    try:
        quantiles = sorted({float(value) for value in quantile_levels})
    except (TypeError, ValueError) as exc:
        raise ConfigError(f"quantile_levels 含无效值: {exc}") from exc
    if any(value <= 0.0 or value >= 1.0 for value in quantiles):
        raise ConfigError("quantile_levels 的每个值必须位于 (0, 1) 内")

    paths = {
        name: _resolve_path(input_path(name, DEFAULT_CONFIG["input"][name]), base_dir)
        for name in ("queries", "relevance", "rankings", "truth")
    }

    normalized = {
        "seed": seed,
        "bootstrap_samples": samples,
        "confidence_level": confidence,
        "cutoff": cutoff,
        "relevance_threshold": threshold,
        "ndcg_gain": gain,
        "reference_tolerance": tolerance,
        "quantile_levels": quantiles,
        "input": paths,
        "output_dir": str(_resolve_path(output_dir, base_dir)),
    }
    return normalized


def _resolve_path(value: str, base_dir: Path) -> str:
    candidate = Path(value)
    if candidate.is_absolute():
        return str(candidate)
    return str((base_dir / candidate).resolve())


def load_config(path: str | Path) -> dict[str, Any]:
    config_path = Path(path).resolve()
    try:
        raw = json.loads(config_path.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ConfigError(f"配置文件不存在: {config_path}") from exc
    except json.JSONDecodeError as exc:
        raise ConfigError(f"配置文件不是合法 JSON: {exc}") from exc
    normalized = normalize_config(raw, config_path.parent)
    normalized["config_path"] = str(config_path)
    normalized["raw"] = raw
    return normalized
