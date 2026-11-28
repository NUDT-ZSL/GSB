from __future__ import annotations

from dataclasses import asdict, dataclass, replace
from typing import Any


@dataclass(frozen=True)
class AnalysisConfig:
    """All parameters that can affect boundary or event decisions."""

    hist_weight: float = 0.45
    edge_weight: float = 0.35
    motion_weight: float = 0.20

    hist_bins: int = 8
    edge_gradient_threshold: float = 0.12
    block_size: int = 12
    motion_search_radius: int = 5
    edge_reference: float = 0.075
    motion_reference: float = 0.105

    threshold_window: int = 21
    threshold_multiplier: float = 3.0
    threshold_floor: float = 0.012
    candidate_peak_window: int = 1
    min_shot_length: int = 14

    timestamp_gap_factor: float = 1.75
    local_motion_window: int = 5
    motion_continuity_residual: float = 0.115
    direction_flip_degrees: float = 118.0
    false_cut_hist_max: float = 0.055

    merge_similarity_max: float = 0.16
    merge_boundary_ratio: float = 0.92

    event_speed_low: float = 0.28
    event_speed_high: float = 0.72
    event_deceleration: float = 0.030
    event_yaw_threshold: float = 0.075
    event_lane_shift_threshold: float = 3.0
    event_min_duration: int = 8
    event_merge_gap: int = 3

    def __post_init__(self) -> None:
        weights = (self.hist_weight, self.edge_weight, self.motion_weight)
        if any(weight < 0 for weight in weights):
            raise ValueError("metric weights must be non-negative")
        if sum(weights) <= 0:
            raise ValueError("at least one metric weight must be positive")
        if self.hist_bins < 2:
            raise ValueError("hist_bins must be at least 2")
        if self.block_size < 4:
            raise ValueError("block_size must be at least 4")
        if self.motion_search_radius < 1:
            raise ValueError("motion_search_radius must be positive")
        if self.threshold_window < 3:
            raise ValueError("threshold_window must be at least 3")
        if self.threshold_multiplier <= 0:
            raise ValueError("threshold_multiplier must be positive")
        if self.min_shot_length < 1:
            raise ValueError("min_shot_length must be positive")
        if self.local_motion_window < 1:
            raise ValueError("local_motion_window must be positive")

    @property
    def weight_sum(self) -> float:
        return self.hist_weight + self.edge_weight + self.motion_weight

    def normalized_weights(self) -> tuple[float, float, float]:
        total = self.weight_sum
        return (
            self.hist_weight / total,
            self.edge_weight / total,
            self.motion_weight / total,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def with_changes(self, **changes: Any) -> "AnalysisConfig":
        return replace(self, **changes)


DEFAULT_CONFIG = AnalysisConfig()
