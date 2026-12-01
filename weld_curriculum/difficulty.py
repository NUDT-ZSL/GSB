from __future__ import annotations

import math
from dataclasses import asdict, dataclass, replace
from typing import Any, Iterable, Sequence

from .config import DifficultyConfig
from .errors import BusinessError
from .records import SampleRecord


@dataclass(frozen=True)
class BucketBoundaries:
    lower: float
    upper: float
    ratios: tuple[float, float]
    source: str
    interval_rule: str
    sample_count: int
    truth_counts: dict[str, int]

    def assign(self, score: float) -> str:
        # Right-closed intervals make boundary values belong to the lower
        # bucket.  The tolerance only absorbs IEEE-754 noise from independently
        # normalized loss/confidence records at the exact analytic boundary.
        tolerance = 1e-12
        if score <= self.lower + tolerance:
            return "easy"
        if score <= self.upper + tolerance:
            return "medium"
        return "hard"

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["intervals"] = {
            "easy": f"(-inf, {self.lower!r}]",
            "medium": f"({self.lower!r}, {self.upper!r}]",
            "hard": f"({self.upper!r}, +inf)",
        }
        return payload


@dataclass(frozen=True)
class DifficultyValidation:
    sample_count: int
    max_absolute_error: float
    score_order_matches_truth: bool
    first_order_mismatch: dict[str, Any] | None
    assigned_bucket_matches_truth: bool
    first_bucket_mismatch: dict[str, Any] | None
    hard_subset_matches: bool
    expected_hard_ids: list[str]
    assigned_hard_ids: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _minmax(values: Sequence[float]) -> list[float]:
    if not values:
        return []
    lo = min(values)
    hi = max(values)
    if hi <= lo:
        return [0.0 for _ in values]
    return [(value - lo) / (hi - lo) for value in values]


def calculate_difficulty_scores(
    samples: Iterable[SampleRecord],
    config: DifficultyConfig,
) -> list[SampleRecord]:
    config.validate()
    records = sorted(list(samples), key=lambda sample: sample.sample_id)
    if not records:
        raise BusinessError(
            "E_SAMPLE_EMPTY_BATCH",
            "samples",
            "no valid samples remain for difficulty calculation",
        )
    loss_norm = _minmax([sample.initial_loss for sample in records])
    confidence_risk_norm = _minmax([1.0 - sample.confidence for sample in records])
    scored: list[SampleRecord] = []
    for sample, loss_value, confidence_value in zip(
        records, loss_norm, confidence_risk_norm, strict=True
    ):
        score = (
            config.loss_weight * loss_value
            + config.confidence_weight * confidence_value
        )
        scored.append(replace(sample, difficulty_score=float(score)))
    # The declared tie rule is part of the sort key, not an incidental pandas
    # ordering side effect.
    scored.sort(key=lambda sample: (sample.difficulty_score, sample.sample_id))
    ranked = [
        replace(sample, rank=rank)
        for rank, sample in enumerate(scored, start=1)
    ]
    return sorted(ranked, key=lambda sample: sample.sample_id)


def _boundary_index(sample_count: int, ratio: float) -> int:
    # Quantile convention: inclusive upper edge at ceil(ratio*n)-1.
    return max(0, min(sample_count - 1, math.ceil(ratio * sample_count) - 1))


def derive_bucket_boundaries(
    samples: Sequence[SampleRecord],
    config: DifficultyConfig,
) -> BucketBoundaries:
    config.validate()
    if not samples:
        raise BusinessError(
            "E_SAMPLE_EMPTY_BATCH",
            "analytic_difficulty",
            "analytic truth is required to derive bucket boundaries",
        )
    truth_values = [sample.analytic_difficulty for sample in samples]
    if any(value is None for value in truth_values):
        raise BusinessError(
            "E_SAMPLE_FIELD_MISSING",
            "analytic_difficulty",
            "every valid sample needs analytic difficulty for boundary derivation",
        )
    sorted_values = sorted(float(value) for value in truth_values)
    lower_index = _boundary_index(len(sorted_values), config.bucket_ratios[0])
    upper_index = _boundary_index(len(sorted_values), config.bucket_ratios[1])
    lower = sorted_values[lower_index]
    upper = sorted_values[upper_index]
    truth_counts = {"easy": 0, "medium": 0, "hard": 0}
    boundary = BucketBoundaries(
        lower=lower,
        upper=upper,
        ratios=config.bucket_ratios,
        source="analytic_difficulty_truth",
        interval_rule=config.interval_rule,
        sample_count=len(sorted_values),
        truth_counts=truth_counts,
    )
    counts = {"easy": 0, "medium": 0, "hard": 0}
    for value in sorted_values:
        counts[boundary.assign(value)] += 1
    return BucketBoundaries(
        lower=lower,
        upper=upper,
        ratios=config.bucket_ratios,
        source="analytic_difficulty_truth",
        interval_rule=config.interval_rule,
        sample_count=len(sorted_values),
        truth_counts=counts,
    )


def assign_buckets(
    samples: Sequence[SampleRecord],
    boundaries: BucketBoundaries,
) -> list[SampleRecord]:
    assigned: list[SampleRecord] = []
    for sample in samples:
        if sample.difficulty_score is None:
            raise BusinessError(
                "E_DIFFICULTY_SCORE_MISSING",
                "difficulty_score",
                "difficulty score must be calculated before bucket assignment",
                sample_id=sample.sample_id,
            )
        if sample.analytic_difficulty is None:
            raise BusinessError(
                "E_SAMPLE_FIELD_MISSING",
                "analytic_difficulty",
                "analytic truth is required for bucket cross-check",
                sample_id=sample.sample_id,
            )
        assigned.append(
            replace(
                sample,
                bucket=boundaries.assign(sample.difficulty_score),
                truth_bucket=boundaries.assign(sample.analytic_difficulty),
            )
        )
    return assigned


def validate_difficulty_against_truth(
    samples: Sequence[SampleRecord],
) -> DifficultyValidation:
    if not samples:
        raise BusinessError(
            "E_SAMPLE_EMPTY_BATCH", "samples", "no samples to validate"
        )
    for sample in samples:
        for field_name in ("difficulty_score", "analytic_difficulty", "bucket"):
            if getattr(sample, field_name) is None:
                raise BusinessError(
                    "E_DIFFICULTY_VALIDATION_INPUT",
                    field_name,
                    "difficulty validation requires score, truth and bucket",
                    sample_id=sample.sample_id,
                )

    max_error = max(
        abs(float(sample.difficulty_score) - float(sample.analytic_difficulty))
        for sample in samples
    )
    score_order = sorted(
        samples, key=lambda sample: (sample.difficulty_score, sample.sample_id)
    )
    truth_order = sorted(
        samples, key=lambda sample: (sample.analytic_difficulty, sample.sample_id)
    )
    first_order_mismatch = None
    for position, (score_sample, truth_sample) in enumerate(
        zip(score_order, truth_order, strict=True), start=1
    ):
        if score_sample.sample_id != truth_sample.sample_id:
            first_order_mismatch = {
                "position": position,
                "score_ordered_sample": score_sample.sample_id,
                "truth_ordered_sample": truth_sample.sample_id,
                "score_basis": score_sample.difficulty_score,
                "truth_basis": truth_sample.analytic_difficulty,
                "score_sample_inputs": {
                    "initial_loss": score_sample.initial_loss,
                    "confidence": score_sample.confidence,
                },
                "truth_sample_inputs": {
                    "initial_loss": truth_sample.initial_loss,
                    "confidence": truth_sample.confidence,
                },
            }
            break

    first_bucket_mismatch = None
    for sample in samples:
        if sample.bucket != sample.truth_bucket:
            first_bucket_mismatch = {
                "sample_id": sample.sample_id,
                "assigned_bucket": sample.bucket,
                "truth_bucket": sample.truth_bucket,
                "difficulty_score": sample.difficulty_score,
                "analytic_difficulty": sample.analytic_difficulty,
            }
            break

    expected_hard_ids = sorted(
        sample.sample_id for sample in samples if sample.truth_bucket == "hard"
    )
    assigned_hard_ids = sorted(
        sample.sample_id for sample in samples if sample.bucket == "hard"
    )
    return DifficultyValidation(
        sample_count=len(samples),
        max_absolute_error=max_error,
        score_order_matches_truth=first_order_mismatch is None,
        first_order_mismatch=first_order_mismatch,
        assigned_bucket_matches_truth=first_bucket_mismatch is None,
        first_bucket_mismatch=first_bucket_mismatch,
        hard_subset_matches=expected_hard_ids == assigned_hard_ids,
        expected_hard_ids=expected_hard_ids,
        assigned_hard_ids=assigned_hard_ids,
    )
