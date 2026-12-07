"""Pipeline configuration with validated defaults and JSON loading."""

from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Sequence


@dataclass(frozen=True)
class PipelineConfig:
    """All knobs of the discrimination pipeline.

    A frozen dataclass keeps the configuration immutable during a run so that
    the same config object always yields byte-identical outputs.
    """

    seed: int = 20240608
    n_samples: int = 600
    n_layers: int = 5
    class_names: Sequence[str] = field(
        default_factory=lambda: ["Pinus", "Quercus", "Artemisia", "Poaceae"]
    )
    class_ratios: Sequence[float] = field(
        default_factory=lambda: [0.35, 0.25, 0.25, 0.15]
    )
    correlation_strength: float = 0.75
    noise_scale: float = 1.0
    anomaly_fraction: float = 0.08
    missing_fraction: float = 0.05
    outlier_fraction: float = 0.03
    n_bins: int = 7
    robust_z_threshold: float = 3.5
    variance_threshold: float = 0.01
    mi_threshold: float = 0.05
    mi_keep_top_k: int = 4
    min_cross_keep: int = 2
    cumvar_threshold: float = 0.85
    loading_sparsity_target: float = 0.5
    loading_epsilon: float = 0.3
    test_size: float = 0.3

    def __post_init__(self) -> None:
        if self.n_samples < 4 * len(self.class_names):
            raise ValueError("n_samples is too small for the requested classes")
        if len(self.class_names) != len(self.class_ratios):
            raise ValueError("class_names and class_ratios must have equal length")
        if not 0.0 <= self.correlation_strength < 1.0:
            raise ValueError("correlation_strength must lie in [0, 1)")
        if not 0.0 < self.test_size < 1.0:
            raise ValueError("test_size must lie in (0, 1)")
        for frac_name in ("anomaly_fraction", "missing_fraction", "outlier_fraction"):
            value = getattr(self, frac_name)
            if not 0.0 <= value <= 0.5:
                raise ValueError(f"{frac_name} must lie in [0, 0.5]")
        total_ratio = float(sum(self.class_ratios))
        if abs(total_ratio - 1.0) > 1e-9:
            raise ValueError(f"class_ratios must sum to 1.0, got {total_ratio}")
        if len(set(self.class_names)) != len(self.class_names):
            raise ValueError("class_names must be unique")

    def to_dict(self) -> dict:
        return asdict(self)


def load_config(path: str | Path, overrides: dict | None = None) -> PipelineConfig:
    """Load a JSON config and apply optional CLI overrides."""

    with Path(path).open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    if overrides:
        raw.update({k: v for k, v in overrides.items() if v is not None})

    valid_names = {item.name for item in fields(PipelineConfig)}
    unknown = sorted(set(raw) - valid_names)
    if unknown:
        raise ValueError(f"Unknown configuration keys: {', '.join(unknown)}")
    return PipelineConfig(**raw)
