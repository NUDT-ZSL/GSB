"""配置加载与校验：书页尺寸、折痕位置、阈值与批次版本。"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field


@dataclass
class Config:
    batch_version: str
    version_seq: int
    page_width_mm: float
    page_height_mm: float
    px_per_mm: float
    fold_offset_mm: float
    num_pages: int
    seed: int
    edge_fit_max_mm: float = 1.5
    size_disc_max_mm: float = 2.0
    fold_dir_max_px: float = 6.0
    defect_residual_max_mm: float = 15.0
    conf_confirmed: float = 0.70
    conf_review: float = 0.35
    raw: dict = field(default_factory=dict)


def load_config(path: str) -> Config:
    with open(path, "r", encoding="utf-8") as fh:
        raw = json.load(fh)
    required = [
        "batch_version", "version_seq", "page_width_mm", "page_height_mm",
        "px_per_mm", "fold_offset_mm", "num_pages", "seed",
    ]
    missing = [k for k in required if k not in raw]
    if missing:
        raise ValueError(f"配置缺少字段: {missing}")
    th = raw.get("thresholds", {})
    return Config(
        batch_version=raw["batch_version"],
        version_seq=int(raw["version_seq"]),
        page_width_mm=float(raw["page_width_mm"]),
        page_height_mm=float(raw["page_height_mm"]),
        px_per_mm=float(raw["px_per_mm"]),
        fold_offset_mm=float(raw["fold_offset_mm"]),
        num_pages=int(raw["num_pages"]),
        seed=int(raw["seed"]),
        edge_fit_max_mm=float(th.get("edge_fit_max_mm", 1.5)),
        size_disc_max_mm=float(th.get("size_disc_max_mm", 2.0)),
        fold_dir_max_px=float(th.get("fold_dir_max_px", 6.0)),
        defect_residual_max_mm=float(th.get("defect_residual_max_mm", 15.0)),
        conf_confirmed=float(th.get("conf_confirmed", 0.70)),
        conf_review=float(th.get("conf_review", 0.35)),
        raw=raw,
    )


def ensure_writable_dir(path: str) -> None:
    os.makedirs(path, exist_ok=True)
    if not os.access(path, os.R_OK | os.W_OK):
        raise PermissionError(f"目录不可读写: {path}")
