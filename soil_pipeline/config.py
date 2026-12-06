"""配置加载与仓库路径解析。"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent

PROPERTIES: list[str] = [
    "organic_matter_gkg",
    "ph_h2o",
    "total_nitrogen_gkg",
    "available_phosphorus_mgkg",
    "clay_pct",
]

PROPERTY_CN: dict[str, str] = {
    "organic_matter_gkg": "有机质(g/kg)",
    "ph_h2o": "pH(H2O)",
    "total_nitrogen_gkg": "全氮(g/kg)",
    "available_phosphorus_mgkg": "有效磷(mg/kg)",
    "clay_pct": "黏粒(%)",
}

LEDGER_FILES: dict[str, str] = {
    "coordinates": "coordinates.csv",
    "horizons": "horizons.csv",
    "measurements": "measurements.csv",
    "adjacency": "adjacency.csv",
}


def load_config(config_path: str | Path | None = None) -> tuple[dict[str, Any], Path]:
    """读取 JSON 种子配置，返回 (配置字典, 仓库根目录)。

    配置中的相对路径一律相对于仓库根目录（run_pipeline.py 所在目录）解析，
    因此从任意工作目录调用入口都得到一致结果。
    """
    root = REPO_ROOT
    if config_path is None:
        config_path = root / "configs" / "seed_config.json"
    config_path = Path(config_path).resolve()
    with config_path.open("r", encoding="utf-8") as handle:
        cfg = json.load(handle)
    return cfg, root


def resolve_path(cfg: dict[str, Any], root: Path, key: str) -> Path:
    """把 cfg['paths'][key] 解析为绝对路径。"""
    raw = cfg["paths"][key]
    path = Path(raw)
    if not path.is_absolute():
        path = root / path
    return path


def config_sha256(cfg: dict[str, Any]) -> str:
    blob = json.dumps(cfg, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()
