from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Sequence

import numpy as np

from .config import CLASS_NAMES, RoundConfig
from .errors import BusinessError
from .records import SampleRecord


BUCKET_NAMES = ("easy", "medium", "hard")


@dataclass(frozen=True)
class Draw:
    step: int
    event_index: int
    sample_id: str
    label: str
    bucket: str
    difficulty_score: float
    selection_rank: int

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@dataclass
class RoundSampling:
    strategy_id: str
    round_no: int
    bucket_weights: dict[str, float]
    class_bucket_quota: dict[str, dict[str, int]]
    empty_pool_adjustments: dict[str, dict[str, int]] = field(default_factory=dict)
    draws: list[Draw] = field(default_factory=list)

    @property
    def bucket_distribution(self) -> dict[str, int]:
        result = {name: 0 for name in BUCKET_NAMES}
        for draw in self.draws:
            result[draw.bucket] += 1
        return result

    @property
    def class_distribution(self) -> dict[str, int]:
        result = {name: 0 for name in CLASS_NAMES}
        for draw in self.draws:
            result[draw.label] += 1
        return result

    @property
    def class_bucket_distribution(self) -> dict[str, dict[str, int]]:
        result = {
            class_name: {bucket: 0 for bucket in BUCKET_NAMES}
            for class_name in CLASS_NAMES
        }
        for draw in self.draws:
            result[draw.label][draw.bucket] += 1
        return result

    def to_dict(self) -> dict[str, object]:
        return {
            "strategy_id": self.strategy_id,
            "round_no": self.round_no,
            "bucket_weights": self.bucket_weights,
            "class_bucket_quota": self.class_bucket_quota,
            "empty_pool_adjustments": self.empty_pool_adjustments,
            "bucket_distribution": self.bucket_distribution,
            "class_distribution": self.class_distribution,
            "class_bucket_distribution": self.class_bucket_distribution,
            "draws": [draw.to_dict() for draw in self.draws],
        }


def apportion(total: int, weights: dict[str, float]) -> dict[str, int]:
    if total < 0:
        raise BusinessError(
            "E_ROUND_CLASS_QUOTA_RANGE",
            "total",
            "apportioned total cannot be negative",
            details={"value": total},
        )
    if any(weight < 0 for weight in weights.values()):
        raise BusinessError(
            "E_BUCKET_WEIGHT_NEGATIVE",
            "bucket_weights",
            "bucket weights must be non-negative",
            details=weights,
        )
    normalized = {
        bucket: weights.get(bucket, 0.0) for bucket in BUCKET_NAMES
    }
    weight_sum = sum(normalized.values())
    if weight_sum <= 0:
        raise BusinessError(
            "E_BUCKET_WEIGHT_ZERO_SUM",
            "bucket_weights",
            "at least one bucket weight must be positive",
            details=normalized,
        )
    normalized = {bucket: value / weight_sum for bucket, value in normalized.items()}
    raw = {bucket: total * weight for bucket, weight in normalized.items()}
    counts = {bucket: int(np.floor(raw[bucket])) for bucket in BUCKET_NAMES}
    remaining = total - sum(counts.values())
    remainders = {
        bucket: raw[bucket] - counts[bucket] for bucket in BUCKET_NAMES
    }
    order = sorted(
        BUCKET_NAMES,
        key=lambda bucket: (-remainders[bucket], BUCKET_NAMES.index(bucket)),
    )
    for bucket in order[:remaining]:
        counts[bucket] += 1
    return counts


def _split_bucket_counts_over_steps(
    bucket_counts: dict[str, int],
    *,
    steps: int,
    per_step_quota: int,
) -> list[dict[str, int]]:
    result = [{bucket: 0 for bucket in BUCKET_NAMES} for _ in range(steps)]
    totals = [0 for _ in range(steps)]
    for bucket in BUCKET_NAMES:
        for _ in range(bucket_counts.get(bucket, 0)):
            candidates = [
                step
                for step in range(steps)
                if totals[step] < per_step_quota
            ]
            if not candidates:
                raise BusinessError(
                    "E_ROUND_CLASS_QUOTA_SUM",
                    "class_quota_per_step",
                    "sampling plan exceeds per-step class quota",
                    details={
                        "bucket_counts": bucket_counts,
                        "steps": steps,
                        "per_step_quota": per_step_quota,
                    },
                )
            step = min(candidates, key=lambda item: (totals[item], item))
            result[step][bucket] += 1
            totals[step] += 1
    expected_total = steps * per_step_quota
    if sum(totals) != expected_total:
        raise BusinessError(
            "E_ROUND_CLASS_QUOTA_SUM",
            "class_quota_per_step",
            "bucket apportionment does not match the configured class quota",
            details={"actual": sum(totals), "expected": expected_total},
        )
    return result


class CurriculumSampler:
    strategy_id = "curriculum_bucket_v1"

    def __init__(
        self,
        samples: Sequence[SampleRecord],
        config: RoundConfig,
        *,
        seed: int,
        rng: np.random.Generator | None = None,
        hard_cursors: dict[str, int] | None = None,
    ) -> None:
        self.config = config
        self.rng = np.random.default_rng(seed) if rng is None else rng
        self.hard_cursors = (
            {class_name: 0 for class_name in CLASS_NAMES}
            if hard_cursors is None
            else {class_name: int(hard_cursors[class_name]) for class_name in CLASS_NAMES}
        )
        self.pools: dict[tuple[str, str], list[SampleRecord]] = {}
        for class_name in CLASS_NAMES:
            for bucket in BUCKET_NAMES:
                self.pools[(class_name, bucket)] = sorted(
                    [
                        sample
                        for sample in samples
                        if sample.label == class_name
                        and sample.bucket == bucket
                        and sample.difficulty_score is not None
                    ],
                    key=lambda sample: (sample.difficulty_score, sample.sample_id),
                )

    def plan_round(self, round_no: int) -> RoundSampling:
        weights = self.config.bucket_weights(round_no)
        class_bucket_quota: dict[str, dict[str, int]] = {}
        step_bucket_quota: dict[str, list[dict[str, int]]] = {}
        adjustments: dict[str, dict[str, int]] = {}
        for class_name in CLASS_NAMES:
            total = (
                self.config.class_quota_per_step[class_name]
                * self.config.steps_per_round
            )
            quota = apportion(total, weights)
            adjustments_for_class: dict[str, int] = {}
            for bucket in BUCKET_NAMES:
                count = quota[bucket]
                if count <= 0 or self.pools[(class_name, bucket)]:
                    continue
                available = [
                    candidate
                    for candidate in BUCKET_NAMES
                    if self.pools[(class_name, candidate)]
                ]
                if not available:
                    raise BusinessError(
                        "E_SAMPLE_CLASS_EMPTY",
                        "label",
                        "no valid sample remains for a declared defect class",
                        round_no=round_no,
                        details={"class_name": class_name},
                    )
                quota[bucket] = 0
                shifted = apportion(
                    count,
                    {candidate: weights[candidate] for candidate in available},
                )
                for candidate in available:
                    quota[candidate] += shifted[candidate]
                adjustments_for_class[bucket] = count
            if adjustments_for_class:
                adjustments[class_name] = adjustments_for_class
            class_bucket_quota[class_name] = quota
            step_bucket_quota[class_name] = _split_bucket_counts_over_steps(
                quota,
                steps=self.config.steps_per_round,
                per_step_quota=self.config.class_quota_per_step[class_name],
            )
        return RoundSampling(
            strategy_id=self.strategy_id,
            round_no=round_no,
            bucket_weights=weights,
            class_bucket_quota=class_bucket_quota,
            empty_pool_adjustments=adjustments,
            draws=self._draw_round(round_no, step_bucket_quota),
        )

    def _draw_round(
        self,
        round_no: int,
        step_bucket_quota: dict[str, list[dict[str, int]]],
    ) -> list[Draw]:
        draws: list[Draw] = []
        event_index = 0
        for step in range(self.config.steps_per_round):
            for class_name in CLASS_NAMES:
                selection_rank = 0
                for bucket in BUCKET_NAMES:
                    count = step_bucket_quota[class_name][step][bucket]
                    if count == 0:
                        continue
                    if bucket == "hard" and round_no < self.config.hard_recycle_start_round:
                        raise BusinessError(
                            "E_CURRICULUM_HARD_EARLY",
                            "bucket",
                            "hard bucket was selected before the recycle threshold",
                            round_no=round_no,
                            details={"hard_recycle_start_round": self.config.hard_recycle_start_round},
                        )
                    pool = self.pools[(class_name, bucket)]
                    if not pool:
                        raise BusinessError(
                            "E_SAMPLE_BUCKET_EMPTY",
                            f"bucket.{bucket}",
                            "requested class/bucket pool has no valid samples",
                            round_no=round_no,
                            details={"class_name": class_name, "bucket": bucket},
                        )
                    for _ in range(count):
                        if bucket == "hard":
                            # Deterministic rotating coverage makes the hard
                            # cohort auditable: every hard sample is seen after
                            # a finite number of hard draws, independent of RNG
                            # luck, while the bucket draw weights still control
                            # how often hard samples enter each round.
                            cursor = self.hard_cursors[class_name]
                            sample = pool[cursor % len(pool)]
                            self.hard_cursors[class_name] = cursor + 1
                        else:
                            index = int(self.rng.integers(0, len(pool)))
                            sample = pool[index]
                        draws.append(
                            Draw(
                                step=step,
                                event_index=event_index,
                                sample_id=sample.sample_id,
                                label=sample.label,
                                bucket=bucket,
                                difficulty_score=float(sample.difficulty_score),
                                selection_rank=selection_rank,
                            )
                        )
                        selection_rank += 1
                        event_index += 1
        return draws

    def rng_state(self) -> dict[str, object]:
        return dict(self.rng.bit_generator.state)

    def set_rng_state(self, state: dict[str, object]) -> None:
        self.rng.bit_generator.state = state

    def selection_state(self) -> dict[str, object]:
        return {
            "rng_state": self.rng_state(),
            "hard_cursors": dict(self.hard_cursors),
        }

    def set_selection_state(self, state: dict[str, object]) -> None:
        rng_state = state.get("rng_state")
        if isinstance(rng_state, dict):
            self.set_rng_state(rng_state)
        hard_cursors = state.get("hard_cursors")
        if isinstance(hard_cursors, dict):
            for class_name in CLASS_NAMES:
                self.hard_cursors[class_name] = int(hard_cursors[class_name])


class FixedOrderSampler:
    strategy_id = "fixed_order_v1"

    def __init__(
        self,
        samples: Sequence[SampleRecord],
        config: RoundConfig,
        *,
        cursors: dict[str, int] | None = None,
    ) -> None:
        self.config = config
        self.ordered: dict[str, list[SampleRecord]] = {
            class_name: sorted(
                [sample for sample in samples if sample.label == class_name],
                key=lambda sample: sample.sample_id,
            )
            for class_name in CLASS_NAMES
        }
        self.cursors = (
            {class_name: 0 for class_name in CLASS_NAMES}
            if cursors is None
            else {class_name: int(cursors[class_name]) for class_name in CLASS_NAMES}
        )

    def plan_round(self, round_no: int) -> RoundSampling:
        if round_no < 1 or round_no > self.config.total_rounds:
            raise BusinessError(
                "E_ROUND_CONFIG_RANGE",
                "round_no",
                "round number is outside the configured range",
                round_no=round_no,
            )
        draws: list[Draw] = []
        event_index = 0
        for step in range(self.config.steps_per_round):
            for class_name in CLASS_NAMES:
                ordered = self.ordered[class_name]
                if not ordered:
                    raise BusinessError(
                        "E_SAMPLE_CLASS_EMPTY",
                        "label",
                        "fixed-order sampler has no sample for a declared class",
                        round_no=round_no,
                        details={"class_name": class_name},
                    )
                for selection_rank in range(
                    self.config.class_quota_per_step[class_name]
                ):
                    cursor = self.cursors[class_name]
                    sample = ordered[cursor % len(ordered)]
                    self.cursors[class_name] = (cursor + 1) % len(ordered)
                    draws.append(
                        Draw(
                            step=step,
                            event_index=event_index,
                            sample_id=sample.sample_id,
                            label=sample.label,
                            bucket=str(sample.bucket),
                            difficulty_score=float(sample.difficulty_score),
                            selection_rank=selection_rank,
                        )
                    )
                    event_index += 1
        return RoundSampling(
            strategy_id=self.strategy_id,
            round_no=round_no,
            bucket_weights={"easy": 0.0, "medium": 0.0, "hard": 0.0},
            class_bucket_quota={},
            draws=draws,
        )

    def cursor_state(self) -> dict[str, int]:
        return dict(self.cursors)

    def set_cursor_state(self, state: dict[str, int]) -> None:
        for class_name in CLASS_NAMES:
            value = int(state[class_name])
            sample_count = len(self.ordered[class_name])
            self.cursors[class_name] = value % sample_count
