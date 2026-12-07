"""Typed pipeline configuration, loaded from a JSON sample file."""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any


class ConfigError(ValueError):
    """Raised when the configuration sample is invalid."""


@dataclass
class PipelineConfig:
    # Reproducibility / data entry
    seed: int = 20261208
    data_csv: str = "data/buoy_readings.csv"
    dataset_manifest: str = "data/dataset_manifest.json"
    output_dir: str = "output"

    # Sliding window slicing (requirement 1)
    window_minutes: int = 30
    step_minutes: int = 10
    min_window_samples: int = 12
    max_missing_ratio: float = 0.05
    symmetry_tol: float = 1e-10

    # Blocked reduction over the sample axis (requirement 4)
    sample_reduce_block_rows: int = 10

    # Blocked Cholesky / inverse over the sensor square matrix (requirements 2-3)
    block_size: int = 2
    chol_pivot_abs_floor: float = 1e-10
    chol_pivot_rel_tol: float = 1e-12
    inv_residual_tol: float = 1e-8
    corr_element_tol: float = 1e-10

    # Ill-conditioning gate and regularization fallback (requirement 5)
    ill_condition_log10_threshold: float = 8.0
    condition_eigen_floor: float = 1e-12
    regularization_relative_strength: float = 1e-6
    regularization_scale: str = "trace_mean"

    # Batch scheduling / persistence (requirement 8)
    batch_size: int = 12
    parallel_workers: int = 1

    # Buoy / sensor selection (empty list means every buoy in the file)
    buoys: list[str] = field(default_factory=lambda: ["B01", "B02", "B03"])
    sensor_order: dict[str, list[str]] = field(default_factory=dict)

    # Regularization sensitivity grid (requirement 7), relative strengths
    sensitivity_grid: list[float] = field(
        default_factory=lambda: [0.0, 1e-9, 1e-7, 1e-6, 1e-5, 1e-4, 1e-3, 1e-2]
    )

    @classmethod
    def load(cls, path: str | Path) -> "PipelineConfig":
        config_path = Path(path)
        if not config_path.is_file():
            raise ConfigError(f"配置文件不存在: {config_path}")
        try:
            raw = json.loads(config_path.read_text(encoding="utf-8"))
        except json.JSONDecodeError as exc:
            raise ConfigError(f"配置文件不是合法 JSON: {config_path}: {exc}") from exc
        if not isinstance(raw, dict):
            raise ConfigError("配置文件根节点必须是 JSON 对象")
        known = {item.name for item in fields(cls)}
        unknown = sorted(set(raw) - known)
        if unknown:
            raise ConfigError(f"配置包含未知字段: {unknown}")
        config = cls(**raw)
        config.validate()
        return config

    def validate(self) -> None:
        if self.window_minutes <= 0:
            raise ConfigError("window_minutes 必须为正整数")
        if self.step_minutes <= 0:
            raise ConfigError("step_minutes 必须为正整数")
        if self.step_minutes > self.window_minutes:
            raise ConfigError("step_minutes 不应大于 window_minutes（否则窗口之间出现空隙）")
        if self.min_window_samples <= 0 or self.min_window_samples > self.window_minutes:
            raise ConfigError("min_window_samples 必须在 (0, window_minutes] 内")
        if not 0.0 <= self.max_missing_ratio <= 1.0:
            raise ConfigError("max_missing_ratio 必须在 [0, 1] 内")
        if self.block_size <= 0:
            raise ConfigError("block_size 必须为正整数")
        if self.sample_reduce_block_rows <= 0:
            raise ConfigError("sample_reduce_block_rows 必须为正整数")
        if self.symmetry_tol <= 0:
            raise ConfigError("symmetry_tol 必须为正数")
        if self.inv_residual_tol <= 0:
            raise ConfigError("inv_residual_tol 必须为正数")
        if self.corr_element_tol <= 0:
            raise ConfigError("corr_element_tol 必须为正数")
        if self.ill_condition_log10_threshold <= 0:
            raise ConfigError("ill_condition_log10_threshold 必须为正数")
        if self.regularization_relative_strength < 0:
            raise ConfigError("regularization_relative_strength 不能为负")
        if self.regularization_scale not in ("trace_mean", "identity"):
            raise ConfigError("regularization_scale 仅支持 trace_mean 或 identity")
        if self.batch_size <= 0:
            raise ConfigError("batch_size 必须为正整数")
        if self.parallel_workers < 1:
            raise ConfigError("parallel_workers 至少为 1")
        if any(value < 0 for value in self.sensitivity_grid):
            raise ConfigError("sensitivity_grid 不能包含负值")

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def resolve_path(self, value: str, root: Path) -> Path:
        path = Path(value)
        return path if path.is_absolute() else (root / path)

    def regularization_lambda(self, covariance: "object") -> float:
        """Absolute Tikhonov strength for ``C + lambda * I``.

        ``trace_mean`` scales the relative strength by the mean diagonal of C
        so the same configured strength behaves comparably across sensor units.
        """
        import numpy as np

        strength = float(self.regularization_relative_strength)
        if strength == 0.0:
            return 0.0
        if self.regularization_scale == "identity":
            return strength
        matrix = np.asarray(covariance, dtype=float)
        scale = float(np.trace(matrix) / max(matrix.shape[0], 1))
        return strength * max(scale, 1e-12)
