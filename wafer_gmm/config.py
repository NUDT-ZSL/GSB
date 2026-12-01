"""配置加载与校验：所有生成/拟合参数均由 JSON 配置声明，禁止硬编码。"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class Config:
    raw: dict[str, Any]
    source_path: Path | None

    def get(self, *keys: str, default: Any = None) -> Any:
        node: Any = self.raw
        for key in keys:
            if not isinstance(node, dict) or key not in node:
                return default
            node = node[key]
        return node


def load_config(path: str | Path) -> Config:
    cfg_path = Path(path)
    raw = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg = Config(raw=raw, source_path=cfg_path)
    validate_config(cfg)
    return cfg


def validate_config(cfg: Config) -> None:
    gen = cfg.get("generation")
    patterns = gen["patterns"]
    share_sum = sum(float(p["share"]) for p in patterns)
    if abs(share_sum - 1.0) > 1e-9:
        raise ValueError(f"各模式份额之和必须为 1，当前为 {share_sum}")
    type_profiles = gen["type_profiles"]
    n_types = len(gen["defect_types"])
    for name, profile in type_profiles.items():
        if len(profile) != n_types or abs(sum(profile) - 1.0) > 1e-9:
            raise ValueError(f"模式 {name} 的缺陷类型计数比必须长度匹配且和为 1")
    gmm = cfg.get("gmm")
    if int(gmm["k_min"]) < 1 or int(gmm["k_max"]) < int(gmm["k_min"]):
        raise ValueError("GMM 成分数候选区间非法")
    if int(cfg.get("features", "n_sectors")) < 1 or int(cfg.get("features", "n_rings")) < 1:
        raise ValueError("扇区数与环带数必须为正整数")
