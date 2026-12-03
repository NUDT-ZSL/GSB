"""Configuration loading and validation."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, fields
from pathlib import Path
from typing import Any

from .errors import BusinessError


@dataclass(frozen=True)
class Settings:
    seed: int = 20261204
    n_observations: int = 420
    test_size: float = 0.2
    numeric_bins: int = 4
    variance_threshold: float = 0.001
    mi_top_k: int = 34
    mi_threshold: float = 0.002
    stability_repeats: int = 20
    stability_subsample_fraction: float = 0.7
    stability_threshold: float = 0.6
    max_category_levels: int = 8
    min_class_eval_support: int = 2
    queue_size: int = 40
    conflict_boost: float = 1.0
    rf_estimators: int = 160
    rf_max_depth: int = 12
    gb_estimators: int = 100
    gb_max_depth: int = 2
    gb_learning_rate: float = 0.06
    incremental_rf_trees: int = 40
    incremental_gb_stages: int = 20
    config_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


DEFAULT_CONFIG: dict[str, Any] = Settings().to_dict()


def _coerce_number(name: str, value: Any, integer: bool) -> int | float:
    if isinstance(value, bool):
        raise BusinessError("CFG_002", f"配置项 {name} 必须是数值", {"field": name})
    try:
        number = int(value) if integer else float(value)
    except (TypeError, ValueError) as exc:
        raise BusinessError(
            "CFG_002", f"配置项 {name} 必须是数值", {"field": name}
        ) from exc
    return number


def load_settings(config_path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> Settings:
    """Load JSON defaults, optional file, and CLI overrides in that order."""

    raw = dict(DEFAULT_CONFIG)
    if config_path:
        path = Path(config_path)
        if not path.exists():
            raise BusinessError(
                "CFG_001",
                "配置文件不存在",
                {"path": str(path)},
            )
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError) as exc:
            raise BusinessError(
                "CFG_001",
                "配置文件无法解析",
                {"path": str(path), "detail": str(exc)},
            ) from exc
        if not isinstance(payload, dict):
            raise BusinessError(
                "CFG_001",
                "配置文件顶层必须是 JSON 对象",
                {"path": str(path)},
            )
        unknown = sorted(set(payload) - set(DEFAULT_CONFIG))
        if unknown:
            raise BusinessError(
                "CFG_003",
                "配置文件包含未知字段",
                {"fields": unknown, "path": str(path)},
            )
        raw.update(payload)
    if overrides:
        unknown = sorted(set(overrides) - set(DEFAULT_CONFIG))
        if unknown:
            raise BusinessError("CFG_003", "命令行配置包含未知字段", {"fields": unknown})
        raw.update({key: value for key, value in overrides.items() if value is not None})

    integer_fields = {
        "seed",
        "n_observations",
        "numeric_bins",
        "mi_top_k",
        "stability_repeats",
        "max_category_levels",
        "min_class_eval_support",
        "queue_size",
        "rf_estimators",
        "rf_max_depth",
        "gb_estimators",
        "gb_max_depth",
        "incremental_rf_trees",
        "incremental_gb_stages",
        "config_version",
    }
    numeric_fields = set(DEFAULT_CONFIG) - integer_fields
    converted: dict[str, Any] = {}
    for field_def in fields(Settings):
        name = field_def.name
        value = raw[name]
        if name in integer_fields:
            converted[name] = int(_coerce_number(name, value, integer=True))
        elif name in numeric_fields:
            converted[name] = float(_coerce_number(name, value, integer=False))
        else:
            converted[name] = value

    checks = [
        ("n_observations", converted["n_observations"] >= 40),
        ("numeric_bins", 2 <= converted["numeric_bins"] <= 12),
        ("mi_top_k", converted["mi_top_k"] >= 1),
        ("stability_repeats", converted["stability_repeats"] >= 1),
        ("stability_subsample_fraction", 0.3 <= converted["stability_subsample_fraction"] <= 0.95),
        ("stability_threshold", 0.0 <= converted["stability_threshold"] <= 1.0),
        ("test_size", 0.05 <= converted["test_size"] <= 0.5),
        ("variance_threshold", converted["variance_threshold"] >= 0.0),
        ("mi_threshold", converted["mi_threshold"] >= 0.0),
        ("max_category_levels", converted["max_category_levels"] >= 2),
        ("min_class_eval_support", converted["min_class_eval_support"] >= 1),
        ("queue_size", converted["queue_size"] >= 1),
        ("conflict_boost", converted["conflict_boost"] >= 0.0),
        ("rf_estimators", converted["rf_estimators"] >= 10),
        ("rf_max_depth", converted["rf_max_depth"] >= 1),
        ("gb_estimators", converted["gb_estimators"] >= 10),
        ("gb_max_depth", converted["gb_max_depth"] >= 1),
        ("gb_learning_rate", converted["gb_learning_rate"] > 0.0),
        ("incremental_rf_trees", converted["incremental_rf_trees"] >= 1),
        ("incremental_gb_stages", converted["incremental_gb_stages"] >= 1),
        ("config_version", converted["config_version"] == 1),
    ]
    failed = [name for name, ok in checks if not ok]
    if failed:
        raise BusinessError(
            "CFG_002",
            "配置取值超出允许范围",
            {"fields": failed, "values": {name: converted[name] for name in failed}},
        )
    return Settings(**converted)

