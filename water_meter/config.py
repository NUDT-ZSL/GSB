"""Configuration objects shared by the analysis pipeline and CLI."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class HOGConfig:
    """Parameters for the hand-written HOG extractor.

    The crop is resized to 32 x 32 pixels.  Cells are 8 x 8 pixels and a 2 x 2
    cell block is L2-Hys normalized, which removes local contrast/brightness
    shifts caused by dirt and reflections.
    """

    image_height: int = 48
    image_width: int = 48
    cell_size: int = 8
    block_size: int = 2
    block_stride: int = 1
    orientation_bins: int = 9
    l2_clip: float = 0.2
    epsilon: float = 1.0e-6

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class AnalysisConfig:
    """Thresholds and model settings used for one deterministic analysis run."""

    seed: int = 2026
    confidence_mass: float = 0.90
    low_confidence_threshold: float = 0.60
    low_confidence_entropy_ratio: float = 0.75
    review_threshold: float = 0.25
    leak_flow_threshold: float = 0.20
    reliable_credit_threshold: float = 0.55
    fault_credit_threshold: float = 0.20
    prediction_interval_level: float = 0.95
    forecast_horizon: int = 24
    evaluation_hours: int = 96
    training_hours: int = 240
    gp_max_per_class: int = 48
    gp_grid_multipliers: tuple[float, ...] = (0.5, 1.0, 2.0, 4.0)
    gp_signal_variances: tuple[float, ...] = (0.5, 1.0, 2.0)
    hog: HOGConfig = field(default_factory=HOGConfig)

    def __post_init__(self) -> None:
        if not 0.0 < self.confidence_mass <= 1.0:
            raise ValueError("confidence_mass must be in (0, 1]")
        if not 0.0 < self.low_confidence_threshold <= 1.0:
            raise ValueError("low_confidence_threshold must be in (0, 1]")
        if not 0.0 <= self.review_threshold <= 1.0:
            raise ValueError("review_threshold must be in [0, 1]")
        if not 0.0 <= self.leak_flow_threshold <= 1.0:
            raise ValueError("leak_flow_threshold must be in [0, 1]")
        if not 0.0 <= self.reliable_credit_threshold <= 1.0:
            raise ValueError("reliable_credit_threshold must be in [0, 1]")
        if not 0.0 <= self.fault_credit_threshold <= 1.0:
            raise ValueError("fault_credit_threshold must be in [0, 1]")
        if not 0.0 < self.prediction_interval_level < 1.0:
            raise ValueError("prediction_interval_level must be in (0, 1)")
        if self.forecast_horizon <= 0 or self.evaluation_hours <= 0:
            raise ValueError("forecast_horizon and evaluation_hours must be positive")
        if self.training_hours <= 0:
            raise ValueError("training_hours must be positive")
        if self.gp_max_per_class < 4:
            raise ValueError("gp_max_per_class must be at least 4")

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["gp_grid_multipliers"] = list(self.gp_grid_multipliers)
        data["gp_signal_variances"] = list(self.gp_signal_variances)
        return data
