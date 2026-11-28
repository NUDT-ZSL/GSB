"""配置文件加载、校验与内容指纹。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from .errors import KernelError, ERR_INVALID_PARAM


def load_config(path: str | Path) -> dict[str, Any]:
    p = Path(path)
    if not p.exists():
        raise KernelError(ERR_INVALID_PARAM, f"配置文件不存在: {p}")
    try:
        cfg = json.loads(p.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise KernelError(ERR_INVALID_PARAM, f"配置文件不是合法 JSON: {exc}") from exc
    _validate(cfg)
    return cfg


def _validate(cfg: dict[str, Any]) -> None:
    gen = cfg.get("generator", {})
    if int(gen.get("total_records", 0)) <= 0:
        raise KernelError(ERR_INVALID_PARAM, "generator.total_records 必须为正整数")
    block_rows = cfg.get("partitioning", {}).get("block_row_count", 0)
    if int(block_rows) <= 0:
        raise KernelError(ERR_INVALID_PARAM, "partitioning.block_row_count 必须为正整数")
    profile = cfg.get("encoding", {}).get("active_profile")
    profiles = cfg.get("encoding", {}).get("profiles", {})
    if profile not in profiles:
        raise KernelError(ERR_INVALID_PARAM, f"未知编码档位: {profile}")
    granularity = cfg.get("skip_index", {}).get("granularity", 0)
    if int(granularity) < 1:
        raise KernelError(ERR_INVALID_PARAM, "skip_index.granularity 必须 >= 1")


def data_fingerprint(cfg: dict[str, Any]) -> str:
    """生成器与分区参数决定原始数据布局，作为复用校验指纹。"""
    material = {
        "generator": cfg["generator"],
        "partitioning": cfg["partitioning"],
        "schema_version": 1,
    }
    blob = json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def layout_fingerprint(cfg: dict[str, Any], profile: str, granularity: int) -> str:
    """编码档位与索引粒度参与的完整布局指纹。"""
    material = {
        "data_fingerprint": data_fingerprint(cfg),
        "profile": profile,
        "profile_rules": cfg["encoding"]["profiles"][profile],
        "granularity": int(granularity),
        "skip_index_columns": {
            "timestamp": cfg["skip_index"]["timestamp_columns"],
            "range": cfg["skip_index"]["range_columns"],
            "set": cfg["skip_index"]["set_columns"],
        },
    }
    blob = json.dumps(material, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()
