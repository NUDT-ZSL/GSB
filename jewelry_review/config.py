"""配置加载与路径解析。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Dict


def load_config(config_path: str | Path) -> Dict[str, Any]:
    """读取仓库内 JSON 配置，并把仓库根目录写入 ``_repo_root``。

    配置中的所有相对路径都相对于配置文件所在目录的上一级（仓库根）解析。
    """
    path = Path(config_path).resolve()
    with path.open("r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    cfg["_config_path"] = str(path)
    cfg["_repo_root"] = str(path.parent.parent)
    return cfg


def repo_root(cfg: Dict[str, Any]) -> Path:
    return Path(cfg["_repo_root"])


def resolve_path(cfg: Dict[str, Any], key: str) -> Path:
    """解析 ``paths`` 段中的某个目录键为绝对路径。"""
    rel = cfg["paths"][key]
    candidate = Path(rel)
    if candidate.is_absolute():
        return candidate
    return repo_root(cfg) / candidate


def ensure_dir(path: str | Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path
