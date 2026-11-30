"""Runtime-filter configuration."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .errors import ConfigurationError
from .plan import load_json


@dataclass(frozen=True)
class FilterConfig:
    capacity: int
    target_false_positive_rate: float
    memory_limit_bytes: int
    max_false_positive_rate: float
    hash_seed: str
    fallback_estimated_hit_ratio: float

    @classmethod
    def load(cls, path: Path) -> "FilterConfig":
        raw = load_json(path)
        return cls.from_dict(raw)

    @classmethod
    def from_dict(cls, raw: dict[str, Any]) -> "FilterConfig":
        filt = raw.get("filter") or {}
        scan = raw.get("scan") or {}
        try:
            capacity = int(filt.get("capacity", 0))
            target = float(filt.get("target_false_positive_rate", 0.01))
            memory_limit = int(filt.get("memory_limit_bytes", 0))
            max_fpr = float(filt.get("max_false_positive_rate", 0.05))
            seed = str(filt.get("hash_seed", "rtf-v1"))
            threshold = float(scan.get("fallback_estimated_hit_ratio", 0.5))
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(f"过滤器配置字段类型无效: {exc}") from exc
        if capacity < 0:
            raise ConfigurationError("capacity 不得为负数")
        if memory_limit < 0:
            raise ConfigurationError("memory_limit_bytes 不得为负数")
        if capacity > 0 and not (0.0 < target < 1.0):
            raise ConfigurationError("target_false_positive_rate 必须在 (0,1) 之间")
        if not (0.0 < max_fpr < 1.0):
            raise ConfigurationError("max_false_positive_rate 必须在 (0,1) 之间")
        if not (0.0 <= threshold <= 1.0):
            raise ConfigurationError("fallback_estimated_hit_ratio 必须在 [0,1] 之间")
        if not seed:
            raise ConfigurationError("hash_seed 不得为空")
        return cls(
            capacity=capacity,
            target_false_positive_rate=target,
            memory_limit_bytes=memory_limit,
            max_false_positive_rate=max_fpr,
            hash_seed=seed,
            fallback_estimated_hit_ratio=threshold,
        )
