"""配置加载：默认值 + JSON 覆盖，全部参数显式声明。"""
from __future__ import annotations

import json
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any


DEFAULT_CONFIG: dict[str, Any] = {
    "seed": 20261203,
    "output_dir": "output",
    "data_dir": "data/scenes",
    "depth_width": 640,
    "depth_height": 360,
    "query_samples": 48,
    "reference_samples": 32,
    "reference_samples_massive": 16,
    "depth_margin": 0.06,
    "eps": 1e-9,
    "batch_max_instances": 8192,
    "map_dpi": 130,
    "map_max_points_per_scatter": 60000,
    "profiles": ["garden", "massive", "nearfield"],
    "run_naive_demo": True,
    "run_incremental_demo": True,
    "acceptance": True,
}


@dataclass
class Config:
    seed: int = DEFAULT_CONFIG["seed"]
    output_dir: str = DEFAULT_CONFIG["output_dir"]
    data_dir: str = DEFAULT_CONFIG["data_dir"]
    depth_width: int = DEFAULT_CONFIG["depth_width"]
    depth_height: int = DEFAULT_CONFIG["depth_height"]
    query_samples: int = DEFAULT_CONFIG["query_samples"]
    reference_samples: int = DEFAULT_CONFIG["reference_samples"]
    reference_samples_massive: int = DEFAULT_CONFIG["reference_samples_massive"]
    depth_margin: float = DEFAULT_CONFIG["depth_margin"]
    eps: float = DEFAULT_CONFIG["eps"]
    batch_max_instances: int = DEFAULT_CONFIG["batch_max_instances"]
    map_dpi: int = DEFAULT_CONFIG["map_dpi"]
    map_max_points_per_scatter: int = DEFAULT_CONFIG["map_max_points_per_scatter"]
    profiles: list[str] = field(default_factory=lambda: list(DEFAULT_CONFIG["profiles"]))
    run_naive_demo: bool = True
    run_incremental_demo: bool = True
    acceptance: bool = True
    overrides: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d.pop("overrides", None)
        return d

    def out_path(self, *parts: str) -> Path:
        return Path(self.output_dir).joinpath(*parts)

    def data_path(self, *parts: str) -> Path:
        return Path(self.data_dir).joinpath(*parts)


def load_config(path: str | Path | None = None, overrides: dict[str, Any] | None = None) -> Config:
    """从 JSON 加载配置；``overrides`` 优先级最高（用于 --quick 等）。"""
    raw: dict[str, Any] = dict(DEFAULT_CONFIG)
    if path is not None:
        p = Path(path)
        if p.exists():
            user = json.loads(p.read_text(encoding="utf-8"))
            raw.update(user)
    if overrides:
        raw.update({k: v for k, v in overrides.items() if v is not None})
    known = {f for f in Config.__dataclass_fields__}
    cfg_kwargs = {k: v for k, v in raw.items() if k in known}
    cfg = Config(**cfg_kwargs)
    cfg.overrides = {k: v for k, v in raw.items() if k not in known}
    return cfg


def write_default_config(path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(DEFAULT_CONFIG, ensure_ascii=False, indent=2), encoding="utf-8")
    return p
