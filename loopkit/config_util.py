"""配置加载、路径解析与内容哈希。"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any


def repo_root() -> Path:
    return Path(__file__).resolve().parents[1]


def load_config(root: str | Path | None = None, config_path: str | Path = "config.json") -> dict[str, Any]:
    root = Path(root).resolve() if root else repo_root()
    cfg_path = Path(config_path)
    if not cfg_path.is_absolute():
        cfg_path = root / cfg_path
    with open(cfg_path, "r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    cfg["_config_path"] = str(cfg_path)
    cfg["_root"] = str(root)
    return cfg


def resolve_path(cfg: dict, rel: str) -> Path:
    """配置中的相对路径一律相对仓库根目录解析。"""
    path = Path(rel)
    if path.is_absolute():
        return path
    return Path(cfg["_root"]) / path


def canonical_json(payload: Any) -> str:
    return json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"), default=str)


def short_hash(payload: Any) -> str:
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:16]


def config_signature(cfg: dict) -> str:
    """参与处理的配置签名（剔除运行时注入的绝对路径字段）。"""
    payload = {k: v for k, v in cfg.items() if not k.startswith("_")}
    return hashlib.sha256(canonical_json(payload).encode("utf-8")).hexdigest()[:12]


def ensure_dir(path: str | Path) -> Path:
    path = Path(path)
    path.mkdir(parents=True, exist_ok=True)
    return path
