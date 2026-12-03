"""配置加载与路径解析。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


DEFAULT_CONFIG_PATH = Path("config/kernel.json")


def project_root_from_config(config_path: Path) -> Path:
    """配置位于 ``<root>/config/kernel.json`` 时，根目录为其上两级。"""
    resolved = config_path.resolve()
    if resolved.parent.name == "config":
        return resolved.parent.parent
    return resolved.parent


def load_config(config_path: str | Path) -> Dict[str, Any]:
    """读取 JSON 配置，并把 ``paths`` 中的相对路径解析为绝对路径。"""
    path = Path(config_path)
    if not path.is_file():
        raise FileNotFoundError(f"配置文件不存在: {path}")
    with path.open("r", encoding="utf-8") as handle:
        config = json.load(handle)

    root = project_root_from_config(path)
    config["_config_path"] = str(path.resolve())
    config["_project_root"] = str(root)

    paths = config.setdefault("paths", {})
    resolved_paths: Dict[str, str] = {}
    for key, value in paths.items():
        candidate = Path(value)
        if not candidate.is_absolute():
            candidate = root / candidate
        resolved_paths[key] = str(candidate.resolve())
    config["_paths"] = resolved_paths
    return config


def path_of(config: Dict[str, Any], key: str) -> Path:
    """取配置 ``paths`` 下的某个已解析路径。"""
    if key not in config.get("_paths", {}):
        raise KeyError(f"配置 paths 中缺少 {key!r}")
    return Path(config["_paths"][key])


def ensure_dirs(config: Dict[str, Any]) -> None:
    """确保数据库与输出目录的父目录存在。"""
    db_path = path_of(config, "database")
    db_path.parent.mkdir(parents=True, exist_ok=True)
    path_of(config, "output_dir").mkdir(parents=True, exist_ok=True)
    sample_dir = path_of(config, "sample_dir")
    sample_dir.mkdir(parents=True, exist_ok=True)
    path_of(config, "dictionary_dir").mkdir(parents=True, exist_ok=True)
