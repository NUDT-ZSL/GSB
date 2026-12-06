from __future__ import annotations

import json
import math
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

from .errors import E_CONFIG, E_PARA, BusinessError


@dataclass(frozen=True)
class PruneConfig:
    seed: int = 42
    pruning_ratio: float = 0.25
    group_width: int = 4
    degradation_tolerance: float = 0.05
    n_standard_per_label: int = 18
    n_narrow_per_label: int = 4
    n_uniform_per_label: int = 2
    model_seed: int = 20261207
    d_model: int = 32
    ffn_dim: int = 64
    n_heads: int = 4
    positional_scale: float = 0.10
    max_tokens: int = 80
    batch_size: int = 64
    benchmark_repeats: int = 50
    benchmark_warmup: int = 5
    benchmark_batch_size: int = 256
    min_speedup: float = 1.0
    min_uniform_retained_mass: float = 0.70
    output_dir: str = "data"
    db_path: str = "data/emergency_pruning.sqlite3"
    weights_path: str = "data/pruned_weights.npz"
    samples_path: str = "data/samples.jsonl"
    report_path: str = "reports/verdict_report.json"
    run_report_dir: str = "reports/runs"
    run_id: str | None = None

    @property
    def calibration_per_label(self) -> int:
        return self.n_standard_per_label + self.n_narrow_per_label + self.n_uniform_per_label

    def validate(self) -> None:
        if not isinstance(self.seed, int) or isinstance(self.seed, bool):
            raise BusinessError(E_PARA, "sample generation seed must be an integer", {"seed": self.seed})
        if not isinstance(self.pruning_ratio, (int, float)) or isinstance(self.pruning_ratio, bool):
            raise BusinessError(E_PARA, "pruning ratio must be a number", {"pruning_ratio": self.pruning_ratio})
        ratio = float(self.pruning_ratio)
        if not math.isfinite(ratio) or ratio < 0.0 or ratio >= 1.0:
            raise BusinessError(
                E_PARA,
                "pruning ratio must be in [0, 1); ratio=1 leaves no retained channel",
                {"pruning_ratio": self.pruning_ratio},
            )
        if not isinstance(self.group_width, int) or isinstance(self.group_width, bool) or self.group_width <= 0:
            raise BusinessError(E_PARA, "group width must be a positive integer", {"group_width": self.group_width})
        if not isinstance(self.degradation_tolerance, (int, float)) or isinstance(
            self.degradation_tolerance, bool
        ):
            raise BusinessError(E_PARA, "degradation tolerance must be a number", {"tolerance": self.degradation_tolerance})
        tolerance = float(self.degradation_tolerance)
        if not math.isfinite(tolerance) or tolerance < 0.0 or tolerance > 1.0:
            raise BusinessError(
                E_PARA,
                "degradation tolerance must be in [0, 1]",
                {"degradation_tolerance": self.degradation_tolerance},
            )
        for name in (
            "n_standard_per_label",
            "n_narrow_per_label",
            "n_uniform_per_label",
            "batch_size",
            "benchmark_repeats",
            "benchmark_warmup",
            "benchmark_batch_size",
        ):
            value = getattr(self, name)
            if not isinstance(value, int) or isinstance(value, bool) or value <= 0:
                raise BusinessError(E_PARA, f"{name} must be a positive integer", {name: value})
        if self.d_model <= 0 or self.ffn_dim <= 0 or self.n_heads <= 0:
            raise BusinessError(E_PARA, "model dimensions and head count must be positive")
        if self.d_model % self.n_heads != 0:
            raise BusinessError(
                E_PARA,
                "d_model must be divisible by n_heads",
                {"d_model": self.d_model, "n_heads": self.n_heads},
            )
        if not math.isfinite(float(self.positional_scale)) or not 0.0 <= float(self.positional_scale) <= 1.0:
            raise BusinessError(E_PARA, "positional_scale must be in [0, 1]")
        if not math.isfinite(float(self.min_speedup)) or float(self.min_speedup) <= 0:
            raise BusinessError(E_PARA, "min_speedup must be positive")
        if not math.isfinite(float(self.min_uniform_retained_mass)) or not 0 <= float(self.min_uniform_retained_mass) <= 1:
            raise BusinessError(E_PARA, "min_uniform_retained_mass must be in [0, 1]")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_json_file(cls, path: str | Path) -> "PruneConfig":
        config_path = Path(path)
        if not config_path.exists():
            raise BusinessError(E_CONFIG, f"configuration file does not exist: {config_path}")
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise BusinessError(E_CONFIG, f"invalid JSON configuration: {exc}") from exc
        if not isinstance(raw, dict):
            raise BusinessError(E_CONFIG, "configuration root must be a JSON object")
        known = {field.name for field in cls.__dataclass_fields__.values()}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise BusinessError(E_PARA, "unknown configuration keys", {"unknown_keys": unknown})
        return cls(**raw)
