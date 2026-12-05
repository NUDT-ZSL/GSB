from __future__ import annotations

import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = REPO_ROOT / "configs" / "rehearsal.json"
DEFAULT_DATA_DIR = REPO_ROOT / "data" / "rehearsal"
DEFAULT_OUTPUT_DIR = REPO_ROOT / "output"


def load_config(config_path: str | Path | None = None) -> dict[str, Any]:
    path = Path(config_path) if config_path else DEFAULT_CONFIG_PATH
    with path.open("r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    cfg["_config_path"] = str(path.resolve())
    return cfg


def data_dir_for(cfg: dict[str, Any], override: str | Path | None = None) -> Path:
    if override:
        path = Path(override)
        return path if path.is_absolute() else REPO_ROOT / path
    raw = cfg.get("paths", {}).get("data_dir", "data/rehearsal")
    path = Path(raw)
    return path if path.is_absolute() else REPO_ROOT / path


def output_dir_for(cfg: dict[str, Any], override: str | Path | None = None) -> Path:
    if override:
        path = Path(override)
        return path if path.is_absolute() else REPO_ROOT / path
    raw = cfg.get("paths", {}).get("output_dir", "output")
    path = Path(raw)
    return path if path.is_absolute() else REPO_ROOT / path


def camera_by_id(cfg: dict[str, Any], camera_id: str) -> dict[str, Any]:
    for cam in cfg["cameras"]:
        if cam["id"] == camera_id:
            return cam
    raise KeyError(f"未知机位: {camera_id}")


def node_by_id(cfg: dict[str, Any], node_id: str) -> dict[str, Any]:
    for node in cfg["nodes"]:
        if node["id"] == node_id:
            return node
    raise KeyError(f"未知换位节点: {node_id}")
