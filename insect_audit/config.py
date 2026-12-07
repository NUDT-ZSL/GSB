"""Analysis configuration and deterministic hashing helpers."""

from __future__ import annotations

import hashlib
import json
from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class AnalysisConfig:
    """All algorithm parameters that can affect persisted results."""

    match_iou_threshold: float = 0.10
    confusion_iou_threshold: float = 0.10
    denominator_mode: str = "baseline"
    baseline_policy: str = "history"
    cluster_eps: float = 0.64
    cluster_min_samples: int = 2
    cluster_min_photos: int = 2
    training_min_samples: int = 20
    training_consistency_threshold: float = 0.60
    training_isolated_ratio_threshold: float = 0.20
    annotation_weight: float = 0.65
    appearance_weight: float = 0.35
    expert_disagreement_threshold: float = 0.60
    expert_uncertainty_threshold: float = 0.45
    seed: int = 20261208
    feature_weights: dict[str, float] = field(
        default_factory=lambda: {
            "position": 0.35,
            "size": 0.25,
            "aspect": 0.15,
            "category": 0.25,
        }
    )

    def validate(self) -> None:
        if self.denominator_mode not in {"baseline", "union"}:
            raise ValueError("denominator_mode must be 'baseline' or 'union'")
        if self.baseline_policy not in {"history", "most_boxes", "lexical"}:
            raise ValueError("baseline_policy must be history, most_boxes, or lexical")
        for name in (
            "match_iou_threshold",
            "confusion_iou_threshold",
            "cluster_eps",
            "training_consistency_threshold",
            "training_isolated_ratio_threshold",
            "annotation_weight",
            "appearance_weight",
            "expert_disagreement_threshold",
            "expert_uncertainty_threshold",
        ):
            value = float(getattr(self, name))
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be in [0, 1]")
        if self.cluster_min_samples < 1:
            raise ValueError("cluster_min_samples must be >= 1")
        if self.cluster_min_photos < 1:
            raise ValueError("cluster_min_photos must be >= 1")
        if self.training_min_samples < 1:
            raise ValueError("training_min_samples must be >= 1")
        if self.annotation_weight + self.appearance_weight <= 0:
            raise ValueError("difficulty weights must be positive")
        weight_sum = sum(float(v) for v in self.feature_weights.values())
        if weight_sum <= 0:
            raise ValueError("feature_weights must contain positive weights")

    def canonical_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["feature_weights"] = {
            key: round(float(value), 8)
            for key, value in sorted(self.feature_weights.items())
        }
        float_fields = {
            "match_iou_threshold",
            "confusion_iou_threshold",
            "cluster_eps",
            "training_consistency_threshold",
            "training_isolated_ratio_threshold",
            "annotation_weight",
            "appearance_weight",
            "expert_disagreement_threshold",
            "expert_uncertainty_threshold",
        }
        for key in float_fields:
            data[key] = round(float(data[key]), 8)
        return data

    def normalized_weights(self) -> dict[str, float]:
        total = sum(float(v) for v in self.feature_weights.values())
        return {
            key: float(value) / total
            for key, value in sorted(self.feature_weights.items())
        }

    def config_hash(self) -> str:
        payload = json.dumps(
            self.canonical_dict(), sort_keys=True, separators=(",", ":"), ensure_ascii=False
        )
        return hashlib.sha256(payload.encode("utf-8")).hexdigest()
