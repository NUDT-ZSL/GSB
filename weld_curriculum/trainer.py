from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable, Sequence

from .config import CLASS_NAMES, RoundConfig
from .model import EvaluationResult, SoftmaxClassifier
from .records import SampleRecord
from .sampling import CurriculumSampler, FixedOrderSampler, RoundSampling


@dataclass
class StepRecord:
    strategy_id: str
    round_no: int
    step: int
    batch_loss: float
    sample_ids: list[str]
    bucket_distribution: dict[str, int]
    class_distribution: dict[str, int]

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "round_no": self.round_no,
            "step": self.step,
            "batch_loss": self.batch_loss,
            "sample_ids": self.sample_ids,
            "bucket_distribution": self.bucket_distribution,
            "class_distribution": self.class_distribution,
        }


@dataclass
class RoundRecord:
    strategy_id: str
    round_no: int
    train_loss: float
    eval_loss: float
    accuracy: float
    recalls: dict[str, float]
    supports: dict[str, int]
    correct_counts: dict[str, int]
    bucket_weights: dict[str, float]
    bucket_distribution: dict[str, int]
    class_distribution: dict[str, int]
    class_bucket_distribution: dict[str, dict[str, int]]
    step_records: list[StepRecord]
    sampling: RoundSampling
    per_sample_loss: dict[str, float]
    predictions: dict[str, str]
    sampled_count: dict[str, int]
    sample_correct: dict[str, bool]

    def to_dict(self, *, include_draws: bool = False) -> dict[str, Any]:
        payload = {
            "strategy_id": self.strategy_id,
            "round_no": self.round_no,
            "train_loss": self.train_loss,
            "eval_loss": self.eval_loss,
            "accuracy": self.accuracy,
            "recalls": self.recalls,
            "supports": self.supports,
            "correct_counts": self.correct_counts,
            "bucket_weights": self.bucket_weights,
            "bucket_distribution": self.bucket_distribution,
            "class_distribution": self.class_distribution,
            "class_bucket_distribution": self.class_bucket_distribution,
            "steps": [record.to_dict() for record in self.step_records],
            "sampled_count": self.sampled_count,
        }
        if include_draws:
            payload["draws"] = [draw.to_dict() for draw in self.sampling.draws]
        return payload


@dataclass
class TrainingTrace:
    strategy_id: str
    rounds: list[RoundRecord] = field(default_factory=list)

    def append(self, record: RoundRecord) -> None:
        self.rounds.append(record)

    def subset(self, start_round: int) -> "TrainingTrace":
        return TrainingTrace(
            strategy_id=self.strategy_id,
            rounds=[
                record
                for record in self.rounds
                if record.round_no >= start_round
            ],
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "strategy_id": self.strategy_id,
            "rounds": [
                {
                    "round_no": record.round_no,
                    "train_loss": record.train_loss,
                    "eval_loss": record.eval_loss,
                    "accuracy": record.accuracy,
                    "recalls": record.recalls,
                    "supports": record.supports,
                    "correct_counts": record.correct_counts,
                    "bucket_weights": record.bucket_weights,
                    "bucket_distribution": record.bucket_distribution,
                    "class_distribution": record.class_distribution,
                    "class_bucket_distribution": record.class_bucket_distribution,
                    "steps": [step.to_dict() for step in record.step_records],
                }
                for record in self.rounds
            ],
        }


def _bucket_counts(draws: Sequence[Any]) -> dict[str, int]:
    return {
        bucket: sum(1 for draw in draws if draw.bucket == bucket)
        for bucket in ("easy", "medium", "hard")
    }


def _class_counts(draws: Sequence[Any]) -> dict[str, int]:
    return {
        class_name: sum(1 for draw in draws if draw.label == class_name)
        for class_name in CLASS_NAMES
    }


def run_training(
    samples: Sequence[SampleRecord],
    config: RoundConfig,
    *,
    strategy: str,
    model: SoftmaxClassifier,
    class_weights: dict[str, float],
    curriculum_sampler: CurriculumSampler | None = None,
    fixed_sampler: FixedOrderSampler | None = None,
    start_round: int = 1,
    on_round: Callable[[RoundRecord, SoftmaxClassifier, Any], None] | None = None,
) -> tuple[SoftmaxClassifier, TrainingTrace, CurriculumSampler | FixedOrderSampler]:
    config.validate()
    sample_map = {sample.sample_id: sample for sample in samples}
    if strategy == "curriculum":
        if curriculum_sampler is None:
            raise ValueError("curriculum sampler is required")
        sampler: CurriculumSampler | FixedOrderSampler = curriculum_sampler
        strategy_id = sampler.strategy_id
    elif strategy == "control":
        if fixed_sampler is None:
            raise ValueError("fixed-order sampler is required")
        sampler = fixed_sampler
        strategy_id = sampler.strategy_id
    else:
        raise ValueError(f"unknown strategy {strategy!r}")

    if start_round < 1 or start_round > config.total_rounds:
        raise ValueError("start_round is outside the configured training window")

    trace = TrainingTrace(strategy_id=strategy_id)
    for round_no in range(start_round, config.total_rounds + 1):
        sampling = sampler.plan_round(round_no)
        step_records: list[StepRecord] = []
        for step in range(config.steps_per_round):
            step_draws = [
                draw for draw in sampling.draws if draw.step == step
            ]
            # Draws already have event_index order. Sorting again makes this
            # aggregation explicit and stable if a future sampler returns
            # physically interleaved events.
            step_draws.sort(key=lambda draw: draw.event_index)
            batch_samples = [sample_map[draw.sample_id] for draw in step_draws]
            batch_loss = model.train_batch(
                batch_samples,
                class_weights,
                learning_rate=config.learning_rate,
                l2_penalty=config.l2_penalty,
            )
            step_records.append(
                StepRecord(
                    strategy_id=strategy_id,
                    round_no=round_no,
                    step=step,
                    batch_loss=float(batch_loss),
                    sample_ids=[draw.sample_id for draw in step_draws],
                    bucket_distribution=_bucket_counts(step_draws),
                    class_distribution=_class_counts(step_draws),
                )
            )

        evaluation: EvaluationResult = model.evaluate(samples, class_weights)
        total_drawn = sum(len(step.sample_ids) for step in step_records)
        aggregated_train_loss = sum(
            step.batch_loss * len(step.sample_ids) for step in step_records
        ) / max(total_drawn, 1)
        draw_counts = {
            sample.sample_id: 0 for sample in samples
        }
        for draw in sampling.draws:
            draw_counts[draw.sample_id] += 1
        sample_correct = {
            sample.sample_id: evaluation.predictions[sample.sample_id] == sample.label
            for sample in samples
        }
        record = RoundRecord(
            strategy_id=strategy_id,
            round_no=round_no,
            train_loss=float(aggregated_train_loss),
            eval_loss=float(evaluation.loss),
            accuracy=float(evaluation.accuracy),
            recalls=evaluation.recalls,
            supports=evaluation.supports,
            correct_counts=evaluation.correct_counts,
            bucket_weights=sampling.bucket_weights,
            bucket_distribution=sampling.bucket_distribution,
            class_distribution=sampling.class_distribution,
            class_bucket_distribution=sampling.class_bucket_distribution,
            step_records=step_records,
            sampling=sampling,
            per_sample_loss=evaluation.per_sample_loss,
            predictions=evaluation.predictions,
            sampled_count=draw_counts,
            sample_correct=sample_correct,
        )
        trace.append(record)
        if on_round is not None:
            on_round(record, model, sampler)
    return model, trace, sampler
