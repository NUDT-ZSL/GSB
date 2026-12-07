"""运行配置加载与路径解析。"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def project_root() -> Path:
    """返回工程根目录（本文件位于 <root>/cavlab/config.py）。"""
    return Path(__file__).resolve().parent.parent


def default_config_path() -> Path:
    return project_root() / "configs" / "runtime.json"


def load_config(path: str | Path | None = None) -> dict[str, Any]:
    """加载 JSON 运行配置，并注入解析后的绝对路径。"""
    config_path = Path(path).resolve() if path else default_config_path()
    with config_path.open("r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    cfg["_config_path"] = str(config_path)
    cfg["_root"] = str(config_path.parent.parent)
    return cfg


def resolve_path(cfg: dict[str, Any], key: str) -> Path:
    """把配置 paths 中的相对路径解析为相对工程根的绝对路径。"""
    raw = cfg["paths"][key]
    path = Path(raw)
    if path.is_absolute():
        return path
    return Path(cfg["_root"]) / path


def config_sha256(cfg: dict[str, Any]) -> str:
    import hashlib

    raw = Path(cfg["_config_path"]).read_bytes()
    return hashlib.sha256(raw).hexdigest()
