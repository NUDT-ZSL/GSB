"""Configuration loading; default config lives in ``config/default_config.json``."""
from __future__ import annotations

import copy
import json
import os
from typing import Any, Dict


def repo_root() -> str:
    """Return the repository root (parent of the ``foldbench`` package)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def default_config_path() -> str:
    return os.path.join(repo_root(), "config", "default_config.json")


def resolve_path(path: str) -> str:
    """Resolve config-relative paths against the repository root."""
    if os.path.isabs(path):
        return path
    return os.path.join(repo_root(), path)


def deep_merge(base: Dict[str, Any], override: Dict[str, Any]) -> Dict[str, Any]:
    """Recursively merge two dicts; ``override`` wins. Returns a new dict."""
    result = copy.deepcopy(base)
    for key, value in override.items():
        if isinstance(value, dict) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def load_config(path: str | None = None, overrides: Dict[str, Any] | None = None) -> Dict[str, Any]:
    """Load config JSON with optional deep overrides (tests / CLI)."""
    cfg_path = path or default_config_path()
    with open(cfg_path, "r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    if overrides:
        cfg = deep_merge(cfg, overrides)
    cfg["_config_path"] = os.path.abspath(cfg_path)
    return cfg


def tolerances_from_config(cfg: Dict[str, Any]) -> Dict[str, float]:
    tol = cfg["tolerances"]
    return {
        "offset_px": float(tol["offset_px"]),
        "stretch_ratio": float(tol["stretch_ratio"]),
        "mark_residual_px": float(tol["mark_residual_px"]),
    }
