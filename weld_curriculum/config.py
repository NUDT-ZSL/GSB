from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from .errors import BusinessError


FEATURE_NAMES = (
    "rust_area",
    "pitting_depth",
    "crack_length",
    "edge_contrast",
    "image_blur",
    "texture_entropy",
)
CLASS_NAMES = ("rust", "crack", "porosity", "no_defect")


@dataclass(frozen=True)
class DifficultyConfig:
    loss_weight: float = 0.65
    confidence_weight: float = 0.35
    bucket_ratios: tuple[float, float] = (0.40, 0.80)
    tie_break: str = "sample_id_ascending"
    interval_rule: str = "left_open_right_closed_boundary_to_lower_bucket"

    @property
    def formula(self) -> str:
        return (
            f"{self.loss_weight:.6g} * minmax(initial_loss) + "
            f"{self.confidence_weight:.6g} * minmax(1 - confidence)"
        )

    def validate(self) -> None:
        for field_name in ("loss_weight", "confidence_weight"):
            value = getattr(self, field_name)
            if not isinstance(value, (int, float)) or value < 0:
                raise BusinessError(
                    "E_DIFFICULTY_WEIGHT_NEGATIVE",
                    field_name,
                    "difficulty weights must be non-negative",
                    details={"value": value},
                )
        if abs(self.loss_weight + self.confidence_weight - 1.0) > 1e-12:
            raise BusinessError(
                "E_DIFFICULTY_WEIGHT_SUM",
                "loss_weight+confidence_weight",
                "difficulty weights must sum to 1",
                details={
                    "loss_weight": self.loss_weight,
                    "confidence_weight": self.confidence_weight,
                },
            )
        if not (0 < self.bucket_ratios[0] < self.bucket_ratios[1] < 1):
            raise BusinessError(
                "E_BUCKET_RATIO_ORDER",
                "bucket_ratios",
                "bucket ratios must satisfy 0 < easy < hard < 1",
                details={"bucket_ratios": list(self.bucket_ratios)},
            )


@dataclass(frozen=True)
class RoundConfig:
    seed: int = 20261201
    sample_count: int = 240
    total_rounds: int = 20
    steps_per_round: int = 3
    batch_size_per_step: int = 16
    class_quota_per_step: dict[str, int] = field(
        default_factory=lambda: {"rust": 4, "crack": 4, "porosity": 4, "no_defect": 4}
    )
    class_quota_round_min: int = 9
    class_quota_round_max: int = 15
    hard_recycle_start_round: int = 11
    resume_probe_round: int = 12
    hard_review_recent_rounds: int = 6
    learning_rate: float = 0.10
    l2_penalty: float = 0.004
    easy_weight_start: float = 0.45
    medium_weight_start: float = 0.55
    hard_weight_start: float = 0.12
    hard_weight_step: float = 0.03
    hard_weight_cap: float = 0.60
    easy_weight_floor: float = 0.20
    medium_weight_floor: float = 0.25

    def validate(self) -> None:
        integer_fields = {
            "seed": self.seed,
            "sample_count": self.sample_count,
            "total_rounds": self.total_rounds,
            "steps_per_round": self.steps_per_round,
            "batch_size_per_step": self.batch_size_per_step,
            "class_quota_round_min": self.class_quota_round_min,
            "class_quota_round_max": self.class_quota_round_max,
            "hard_recycle_start_round": self.hard_recycle_start_round,
            "resume_probe_round": self.resume_probe_round,
            "hard_review_recent_rounds": self.hard_review_recent_rounds,
        }
        for name, value in integer_fields.items():
            if not isinstance(value, int):
                raise BusinessError(
                    "E_ROUND_CONFIG_TYPE",
                    name,
                    "configuration value must be an integer",
                    details={"value": value},
                )
        if self.sample_count <= 0:
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "sample_count",
                "sample_count must be positive",
                details={"value": self.sample_count},
            )
        if not (1 <= self.hard_recycle_start_round <= self.total_rounds):
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "hard_recycle_start_round",
                "hard recycle threshold must be inside the training rounds",
                details={
                    "value": self.hard_recycle_start_round,
                    "total_rounds": self.total_rounds,
                },
            )
        if not (1 <= self.resume_probe_round < self.total_rounds):
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "resume_probe_round",
                "resume probe round must be before the last round",
                details={
                    "value": self.resume_probe_round,
                    "total_rounds": self.total_rounds,
                },
            )
        if self.steps_per_round <= 0 or self.batch_size_per_step <= 0:
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "steps_per_round/batch_size_per_step",
                "steps and batch size must be positive",
                details={
                    "steps_per_round": self.steps_per_round,
                    "batch_size_per_step": self.batch_size_per_step,
                },
            )
        missing = [name for name in CLASS_NAMES if name not in self.class_quota_per_step]
        if missing:
            raise BusinessError(
                "E_ROUND_CLASS_QUOTA_MISSING",
                "class_quota_per_step",
                "every defect class needs a per-step quota",
                details={"missing": missing},
            )
        for class_name in CLASS_NAMES:
            quota = self.class_quota_per_step[class_name]
            if not isinstance(quota, int) or quota < 0:
                raise BusinessError(
                    "E_ROUND_CLASS_QUOTA_RANGE",
                    f"class_quota_per_step.{class_name}",
                    "class quotas must be non-negative integers",
                    details={"value": quota},
                )
        quota_sum = sum(self.class_quota_per_step.values())
        if quota_sum != self.batch_size_per_step:
            raise BusinessError(
                "E_ROUND_CLASS_QUOTA_SUM",
                "class_quota_per_step",
                "class quotas must sum to batch_size_per_step",
                details={
                    "quota_sum": quota_sum,
                    "batch_size_per_step": self.batch_size_per_step,
                },
            )
        round_quota = {
            name: self.class_quota_per_step[name] * self.steps_per_round
            for name in CLASS_NAMES
        }
        for name, value in round_quota.items():
            if not (self.class_quota_round_min <= value <= self.class_quota_round_max):
                raise BusinessError(
                    "E_ROUND_CLASS_QUOTA_RANGE",
                    f"class_quota_round.{name}",
                    "derived round quota is outside the configured range",
                    details={
                        "value": value,
                        "min": self.class_quota_round_min,
                        "max": self.class_quota_round_max,
                    },
                )
        for name in (
            "easy_weight_start",
            "medium_weight_start",
            "hard_weight_start",
            "hard_weight_step",
            "hard_weight_cap",
            "easy_weight_floor",
            "medium_weight_floor",
        ):
            value = getattr(self, name)
            if not isinstance(value, (int, float)) or value < 0:
                raise BusinessError(
                    "E_BUCKET_WEIGHT_NEGATIVE",
                    name,
                    "bucket weights and schedule increments must be non-negative",
                    details={"value": value},
                )
        if self.hard_weight_start + self.hard_weight_step <= 0:
            raise BusinessError(
                "E_BUCKET_WEIGHT_NEGATIVE",
                "hard_weight_start+hard_weight_step",
                "hard recycle must increase the hard-bucket weight",
                details={
                    "hard_weight_start": self.hard_weight_start,
                    "hard_weight_step": self.hard_weight_step,
                },
            )
        if self.class_quota_round_min > self.class_quota_round_max:
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "class_quota_round_min/class_quota_round_max",
                "minimum round class quota cannot exceed the maximum",
            )

    @property
    def samples_per_round(self) -> int:
        return self.batch_size_per_step * self.steps_per_round

    def bucket_weights(self, round_no: int) -> dict[str, float]:
        if round_no < 1 or round_no > self.total_rounds:
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "round_no",
                "round number is outside the configured range",
                round_no=round_no,
            )
        if round_no < self.hard_recycle_start_round:
            easy = self.easy_weight_start
            medium = self.medium_weight_start
            hard = 0.0
        else:
            offset = round_no - self.hard_recycle_start_round
            easy = max(self.easy_weight_floor, 0.40 - 0.015 * offset)
            medium = max(self.medium_weight_floor, 0.48 - 0.010 * offset)
            hard = min(
                self.hard_weight_cap,
                self.hard_weight_start + self.hard_weight_step * offset,
            )
            total = easy + medium + hard
            easy, medium, hard = easy / total, medium / total, hard / total
        weights = {"easy": float(easy), "medium": float(medium), "hard": float(hard)}
        if any(value < 0 for value in weights.values()):
            raise BusinessError(
                "E_BUCKET_WEIGHT_NEGATIVE",
                "bucket_weights",
                "bucket weights must be non-negative",
                round_no=round_no,
                details=weights,
            )
        if abs(sum(weights.values()) - 1.0) > 1e-12:
            raise BusinessError(
                "E_BUCKET_WEIGHT_SUM",
                "bucket_weights",
                "bucket weights must sum to 1",
                round_no=round_no,
                details=weights,
            )
        return weights

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["samples_per_round"] = self.samples_per_round
        payload["round_class_quota"] = {
            name: self.class_quota_per_step[name] * self.steps_per_round
            for name in CLASS_NAMES
        }
        payload["difficulty"] = asdict(DEFAULT_CONFIG.difficulty)
        payload["difficulty"]["formula"] = DEFAULT_CONFIG.difficulty.formula
        payload["bucket_schedule"] = {
            "early_rounds": f"1..{self.hard_recycle_start_round - 1}",
            "hard_recycle_start_round": self.hard_recycle_start_round,
            "hard_weight_start": self.hard_weight_start,
            "hard_weight_step": self.hard_weight_step,
            "hard_weight_cap": self.hard_weight_cap,
            "policy": (
                "hard bucket weight is strictly zero before the recycle "
                "threshold and increases only after it is triggered"
            ),
        }
        payload["strategies"] = {
            "curriculum": "curriculum_bucket_v1",
            "control": "fixed_order_v1",
        }
        return payload


@dataclass(frozen=True)
class PipelineConfig:
    rounds: RoundConfig = field(default_factory=RoundConfig)
    difficulty: DifficultyConfig = field(default_factory=DifficultyConfig)

    def validate(self) -> None:
        self.rounds.validate()
        self.difficulty.validate()


DEFAULT_CONFIG = PipelineConfig()


def round_config_from_dict(payload: dict[str, Any]) -> RoundConfig:
    allowed = set(RoundConfig.__dataclass_fields__)
    values = {key: value for key, value in payload.items() if key in allowed}
    try:
        return RoundConfig(**values)
    except TypeError as exc:
        raise BusinessError(
            "E_ROUND_CONFIG_INVALID",
            "round_config",
            "round configuration cannot be constructed",
            details={"reason": str(exc), "input_keys": sorted(payload)},
        ) from exc
