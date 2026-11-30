from __future__ import annotations

from dataclasses import asdict, dataclass, fields
from typing import Any


@dataclass
class AssociationConfig:
    """Tunable association thresholds shared by the engine and the UI."""

    appearance_weight: float = 0.56
    motion_weight: float = 0.44
    max_match_cost: float = 0.50
    max_missing_frames: int = 4
    reconnect_window_frames: int = 20
    reconnect_appearance_max: float = 0.42
    reconnect_position_max: float = 0.05
    reconnect_margin: float = 0.035
    default_feature_drift: float = 0.28
    track_review_threshold: float = 0.64
    cross_max_time_gap: float = 8.0
    cross_min_similarity: float = 0.55
    cross_high_similarity: float = 0.90
    cross_min_score: float = 0.56
    cross_review_threshold: float = 0.82
    ambiguity_margin: float = 0.075
    cross_time_falloff: float = 3.0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: dict[str, Any] | None) -> "AssociationConfig":
        if not payload:
            return cls()
        known = {item.name for item in fields(cls)}
        values = {key: value for key, value in payload.items() if key in known}
        return cls(**values)


DEFAULT_CONFIG = AssociationConfig()

