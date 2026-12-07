"""工作台配置：权重、k 值、自助重采样与分层阈值，可序列化、可哈希。"""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "configs" / "default.json"


@dataclass(frozen=True)
class Config:
    seed: int = 20261208
    k: int = 5
    recommend_size: int = 5
    w_topic: float = 0.55
    w_prof: float = 0.25
    w_heat: float = 0.20
    prof_cold_default: float = 0.5
    prof_critical_weight: float = 2.0
    bootstrap_iterations: int = 1000
    bootstrap_ci: float = 0.95
    bootstrap_seed: int = 20261208
    heat_hot_quantile: float = 0.80
    heat_long_tail_quantile: float = 0.50
    cold_start_min_practice: int = 1
    window_start: str = "2026-09-01T00:00:00"
    window_end: str = "2026-12-01T00:00:00"

    @classmethod
    def load(cls, path: str | Path | None = None) -> "Config":
        config_path = Path(path) if path else DEFAULT_CONFIG_PATH
        if not config_path.exists():
            return cls()
        data = json.loads(config_path.read_text(encoding="utf-8"))
        weights = data.pop("weights", {}) or {}
        data.setdefault("w_topic", weights.get("topic", cls.w_topic))
        data.setdefault("w_prof", weights.get("proficiency", cls.w_prof))
        data.setdefault("w_heat", weights.get("heat", cls.w_heat))
        known = set(cls.__dataclass_fields__)
        return cls(**{key: value for key, value in data.items() if key in known})

    def with_overrides(self, **overrides: object) -> "Config":
        return replace(self, **overrides)  # type: ignore[arg-type]

    def snapshot(self) -> dict:
        return asdict(self)

    def config_hash(self) -> str:
        raw = json.dumps(self.snapshot(), sort_keys=True, ensure_ascii=False).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()[:16]
