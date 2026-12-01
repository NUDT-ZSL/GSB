"""Independent reference implementation.

This module intentionally imports no training, sampling, difficulty or model
function from the main pipeline.  It reads the generated CSV/JSON artifacts, reimplements
the formulas and SGD loop, and compares the recomputed values with the primary
SQLite records.
"""

from __future__ import annotations

import csv
import hashlib
import json
import math
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Sequence

import numpy as np


FEATURE_NAMES = (
    "rust_area",
    "pitting_depth",
    "crack_length",
    "edge_contrast",
    "image_blur",
    "texture_entropy",
)
CLASS_NAMES = ("rust", "crack", "porosity", "no_defect")
CLASS_TO_INDEX = {name: index for index, name in enumerate(CLASS_NAMES)}
INDEX_TO_CLASS = {index: name for name, index in CLASS_TO_INDEX.items()}
BUCKET_NAMES = ("easy", "medium", "hard")


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _minmax(values: Sequence[float]) -> list[float]:
    low = min(values)
    high = max(values)
    if high <= low:
        return [0.0 for _ in values]
    return [(value - low) / (high - low) for value in values]


def _boundary_index(count: int, ratio: float) -> int:
    return max(0, min(count - 1, math.ceil(ratio * count) - 1))


def _bucket(score: float, lower: float, upper: float) -> str:
    tolerance = 1e-12
    if score <= lower + tolerance:
        return "easy"
    if score <= upper + tolerance:
        return "medium"
    return "hard"


@dataclass
class RefSample:
    sample_id: str
    features: tuple[float, ...]
    label: str
    initial_loss: float
    confidence: float
    truth: float
    score: float = 0.0
    rank: int = 0
    bucket: str = ""
    truth_bucket: str = ""


def load_artifacts(
    artifacts_dir: Path,
) -> tuple[list[RefSample], dict[str, Any]]:
    samples: list[RefSample] = []
    with (artifacts_dir / "weld_samples.csv").open(
        "r", encoding="utf-8", newline=""
    ) as handle:
        reader = csv.DictReader(handle)
        for row in reader:
            samples.append(
                RefSample(
                    sample_id=row["sample_id"],
                    features=tuple(float(row[name]) for name in FEATURE_NAMES),
                    label=row["label"],
                    initial_loss=float(row["initial_loss"]),
                    confidence=float(row["confidence"]),
                    truth=float(row["analytic_difficulty"]),
                )
            )
    config = json.loads(
        (artifacts_dir / "round_config.json").read_text(encoding="utf-8")
    )
    return samples, config


@dataclass
class RefBoundaries:
    lower: float
    upper: float
    counts: dict[str, int]


def reference_difficulty(
    samples: Sequence[RefSample], config: dict[str, Any]
) -> tuple[list[RefSample], RefBoundaries]:
    loss_weight = float(config["difficulty"]["loss_weight"])
    confidence_weight = float(config["difficulty"]["confidence_weight"])
    ratios = tuple(float(value) for value in config["difficulty"]["bucket_ratios"])
    loss_norm = _minmax([sample.initial_loss for sample in samples])
    confidence_norm = _minmax([1.0 - sample.confidence for sample in samples])
    for sample, loss_value, confidence_value in zip(
        samples, loss_norm, confidence_norm, strict=True
    ):
        sample.score = loss_weight * loss_value + confidence_weight * confidence_value
    truth_sorted = sorted(sample.truth for sample in samples)
    lower = truth_sorted[_boundary_index(len(samples), ratios[0])]
    upper = truth_sorted[_boundary_index(len(samples), ratios[1])]
    counts = {"easy": 0, "medium": 0, "hard": 0}
    for sample in samples:
        sample.bucket = _bucket(sample.score, lower, upper)
        sample.truth_bucket = _bucket(sample.truth, lower, upper)
        counts[sample.truth_bucket] += 1
    ordered = sorted(samples, key=lambda sample: (sample.score, sample.sample_id))
    for rank, sample in enumerate(ordered, start=1):
        sample.rank = rank
    return sorted(samples, key=lambda sample: sample.sample_id), RefBoundaries(
        lower=lower, upper=upper, counts=counts
    )


class RefSoftmax:
    def __init__(
        self,
        weight: np.ndarray,
        bias: np.ndarray,
    ) -> None:
        self.weight = np.asarray(weight, dtype=np.float64)
        self.bias = np.asarray(bias, dtype=np.float64)

    @classmethod
    def initialize(cls, feature_count: int, seed: int) -> "RefSoftmax":
        rng = np.random.default_rng(seed ^ 0x5A17C0DE)
        weight = rng.normal(0.0, 0.055, size=(feature_count, len(CLASS_NAMES)))
        bias = np.zeros(len(CLASS_NAMES), dtype=np.float64)
        return cls(weight, bias)

    def clone(self) -> "RefSoftmax":
        return RefSoftmax(self.weight.copy(), self.bias.copy())

    def probabilities(self, x: np.ndarray) -> np.ndarray:
        logits = x @ self.weight + self.bias[None, :]
        shifted = logits - np.max(logits, axis=1, keepdims=True)
        exps = np.exp(shifted)
        return exps / np.sum(exps, axis=1, keepdims=True)

    def train(
        self,
        samples: Sequence[RefSample],
        class_weights: dict[str, float],
        learning_rate: float,
        l2_penalty: float,
    ) -> float:
        x = np.asarray([sample.features for sample in samples], dtype=np.float64)
        y = np.asarray([CLASS_TO_INDEX[sample.label] for sample in samples], dtype=np.int64)
        probabilities = self.probabilities(x)
        sample_weights = np.asarray(
            [class_weights[INDEX_TO_CLASS[int(index)]] for index in y],
            dtype=np.float64,
        )
        selected = probabilities[np.arange(len(y)), y]
        sample_losses = -np.log(np.maximum(selected, 1e-15))
        denominator = float(np.sum(sample_weights))
        weighted_loss = float(
            np.sum(sample_weights * sample_losses) / max(denominator, 1e-15)
        )
        regularization = 0.5 * l2_penalty * float(np.sum(self.weight * self.weight))
        loss = weighted_loss + regularization
        residual = probabilities.copy()
        residual[np.arange(len(y)), y] -= 1.0
        residual *= (sample_weights / max(denominator, 1e-15))[:, None]
        grad_weight = x.T @ residual + l2_penalty * self.weight
        grad_bias = np.sum(residual, axis=0)
        self.weight -= learning_rate * grad_weight
        self.bias -= learning_rate * grad_bias
        return loss

    def evaluate(
        self,
        samples: Sequence[RefSample],
        class_weights: dict[str, float],
    ) -> dict[str, Any]:
        x = np.asarray([sample.features for sample in samples], dtype=np.float64)
        y = np.asarray([CLASS_TO_INDEX[sample.label] for sample in samples], dtype=np.int64)
        probabilities = self.probabilities(x)
        sample_weights = np.asarray(
            [class_weights[sample.label] for sample in samples], dtype=np.float64
        )
        selected = probabilities[np.arange(len(y)), y]
        sample_losses = -np.log(np.maximum(selected, 1e-15))
        loss = float(
            np.sum(sample_weights * sample_losses) / max(float(np.sum(sample_weights)), 1e-15)
        )
        predictions = [INDEX_TO_CLASS[int(index)] for index in np.argmax(probabilities, axis=1)]
        supports = {name: 0 for name in CLASS_NAMES}
        correct = {name: 0 for name in CLASS_NAMES}
        prediction_map: dict[str, str] = {}
        loss_map: dict[str, float] = {}
        for sample, prediction, sample_loss in zip(
            samples, predictions, sample_losses, strict=True
        ):
            supports[sample.label] += 1
            prediction_map[sample.sample_id] = prediction
            loss_map[sample.sample_id] = float(sample_loss)
            if prediction == sample.label:
                correct[sample.label] += 1
        recalls = {
            name: correct[name] / supports[name] if supports[name] else 0.0
            for name in CLASS_NAMES
        }
        return {
            "loss": loss,
            "accuracy": sum(correct.values()) / len(samples),
            "recalls": recalls,
            "supports": supports,
            "correct": correct,
            "predictions": prediction_map,
            "sample_losses": loss_map,
        }


def reference_class_weights(samples: Sequence[RefSample]) -> dict[str, float]:
    supports = {name: 0 for name in CLASS_NAMES}
    for sample in samples:
        supports[sample.label] += 1
    raw = {
        name: len(samples) / (len(CLASS_NAMES) * supports[name])
        for name in CLASS_NAMES
    }
    mean = sum(raw.values()) / len(CLASS_NAMES)
    return {name: raw[name] / mean for name in CLASS_NAMES}


def _apportion(total: int, weights: dict[str, float]) -> dict[str, int]:
    weight_sum = sum(weights.get(bucket, 0.0) for bucket in BUCKET_NAMES)
    normalized = {
        bucket: weights.get(bucket, 0.0) / weight_sum for bucket in BUCKET_NAMES
    }
    raw = {bucket: total * normalized[bucket] for bucket in BUCKET_NAMES}
    counts = {bucket: int(np.floor(raw[bucket])) for bucket in BUCKET_NAMES}
    remaining = total - sum(counts.values())
    order = sorted(
        BUCKET_NAMES,
        key=lambda bucket: (
            -(raw[bucket] - counts[bucket]),
            BUCKET_NAMES.index(bucket),
        ),
    )
    for bucket in order[:remaining]:
        counts[bucket] += 1
    return counts


def _split_counts(
    bucket_counts: dict[str, int], steps: int, per_step: int
) -> list[dict[str, int]]:
    result = [{bucket: 0 for bucket in BUCKET_NAMES} for _ in range(steps)]
    totals = [0 for _ in range(steps)]
    for bucket in BUCKET_NAMES:
        for _ in range(bucket_counts[bucket]):
            candidates = [step for step in range(steps) if totals[step] < per_step]
            step = min(candidates, key=lambda item: (totals[item], item))
            result[step][bucket] += 1
            totals[step] += 1
    return result


def _bucket_weights(config: dict[str, Any], round_no: int) -> dict[str, float]:
    start = int(config["hard_recycle_start_round"])
    if round_no < start:
        easy = float(config["easy_weight_start"])
        medium = float(config["medium_weight_start"])
        hard = 0.0
    else:
        offset = round_no - start
        easy = max(float(config["easy_weight_floor"]), 0.40 - 0.015 * offset)
        medium = max(float(config["medium_weight_floor"]), 0.48 - 0.010 * offset)
        hard = min(
            float(config.get("hard_weight_cap", 0.60)),
            float(config["hard_weight_start"])
            + float(config["hard_weight_step"]) * offset,
        )
        total = easy + medium + hard
        easy, medium, hard = easy / total, medium / total, hard / total
    return {"easy": easy, "medium": medium, "hard": hard}


@dataclass
class RefDraw:
    step: int
    event_index: int
    sample_id: str
    bucket: str


@dataclass
class RefRound:
    round_no: int
    train_loss: float
    eval_loss: float
    accuracy: float
    recalls: dict[str, float]
    supports: dict[str, int]
    correct: dict[str, int]
    bucket_weights: dict[str, float]
    bucket_distribution: dict[str, int]
    class_distribution: dict[str, int]
    sample_ids_by_step: list[list[str]]
    step_losses: list[float]
    predictions: dict[str, str] = field(default_factory=dict)
    sample_losses: dict[str, float] = field(default_factory=dict)


class RefCurriculumSampler:
    strategy_id = "curriculum_bucket_v1"

    def __init__(
        self,
        samples: Sequence[RefSample],
        config: dict[str, Any],
        rng: np.random.Generator,
        hard_cursors: dict[str, int] | None = None,
    ) -> None:
        self.config = config
        self.rng = rng
        self.hard_cursors = (
            {class_name: 0 for class_name in CLASS_NAMES}
            if hard_cursors is None
            else {class_name: int(hard_cursors[class_name]) for class_name in CLASS_NAMES}
        )
        self.pools: dict[tuple[str, str], list[RefSample]] = {}
        for class_name in CLASS_NAMES:
            for bucket in BUCKET_NAMES:
                self.pools[(class_name, bucket)] = sorted(
                    [
                        sample
                        for sample in samples
                        if sample.label == class_name and sample.bucket == bucket
                    ],
                    key=lambda sample: (sample.score, sample.sample_id),
                )

    def draw(self, round_no: int) -> tuple[list[RefDraw], dict[str, float]]:
        weights = _bucket_weights(self.config, round_no)
        quotas: dict[str, dict[str, int]] = {}
        step_quotas: dict[str, list[dict[str, int]]] = {}
        for class_name in CLASS_NAMES:
            total = int(self.config["class_quota_per_step"][class_name]) * int(
                self.config["steps_per_round"]
            )
            quota = _apportion(total, weights)
            for bucket in BUCKET_NAMES:
                count = quota[bucket]
                if count <= 0 or self.pools[(class_name, bucket)]:
                    continue
                available = [
                    candidate
                    for candidate in BUCKET_NAMES
                    if self.pools[(class_name, candidate)]
                ]
                quota[bucket] = 0
                shifted = _apportion(
                    count,
                    {candidate: weights[candidate] for candidate in available},
                )
                for candidate in available:
                    quota[candidate] += shifted[candidate]
            quotas[class_name] = quota
            step_quotas[class_name] = _split_counts(
                quota,
                int(self.config["steps_per_round"]),
                int(self.config["class_quota_per_step"][class_name]),
            )
        draws: list[RefDraw] = []
        event_index = 0
        for step in range(int(self.config["steps_per_round"])):
            for class_name in CLASS_NAMES:
                for bucket in BUCKET_NAMES:
                    count = step_quotas[class_name][step][bucket]
                    pool = self.pools[(class_name, bucket)]
                    for _ in range(count):
                        if bucket == "hard":
                            cursor = self.hard_cursors[class_name]
                            sample = pool[cursor % len(pool)]
                            self.hard_cursors[class_name] = cursor + 1
                        else:
                            index = int(self.rng.integers(0, len(pool)))
                            sample = pool[index]
                        draws.append(
                            RefDraw(
                                step=step,
                                event_index=event_index,
                                sample_id=sample.sample_id,
                                bucket=bucket,
                            )
                        )
                        event_index += 1
        return draws, weights


class RefFixedSampler:
    strategy_id = "fixed_order_v1"

    def __init__(self, samples: Sequence[RefSample], config: dict[str, Any]) -> None:
        self.config = config
        self.ordered = {
            class_name: sorted(
                [sample for sample in samples if sample.label == class_name],
                key=lambda sample: sample.sample_id,
            )
            for class_name in CLASS_NAMES
        }
        self.cursors = {class_name: 0 for class_name in CLASS_NAMES}

    def draw(self, round_no: int) -> tuple[list[RefDraw], dict[str, float]]:
        draws: list[RefDraw] = []
        event_index = 0
        for step in range(int(self.config["steps_per_round"])):
            for class_name in CLASS_NAMES:
                for _ in range(int(self.config["class_quota_per_step"][class_name])):
                    cursor = self.cursors[class_name]
                    sample = self.ordered[class_name][cursor % len(self.ordered[class_name])]
                    self.cursors[class_name] = (cursor + 1) % len(self.ordered[class_name])
                    draws.append(
                        RefDraw(
                            step=step,
                            event_index=event_index,
                            sample_id=sample.sample_id,
                            bucket=sample.bucket,
                        )
                    )
                    event_index += 1
        return draws, {"easy": 0.0, "medium": 0.0, "hard": 0.0}


def reference_train(
    samples: Sequence[RefSample],
    config: dict[str, Any],
    strategy: str,
    *,
    model: RefSoftmax,
    class_weights: dict[str, float],
    sampler: RefCurriculumSampler | RefFixedSampler,
    start_round: int = 1,
    on_round: Callable[[RefRound, RefSoftmax, Any], None] | None = None,
) -> list[RefRound]:
    sample_map = {sample.sample_id: sample for sample in samples}
    rounds: list[RefRound] = []
    for round_no in range(start_round, int(config["total_rounds"]) + 1):
        draws, weights = sampler.draw(round_no)
        step_ids: list[list[str]] = []
        step_losses: list[float] = []
        for step in range(int(config["steps_per_round"])):
            step_draws = sorted(
                [draw for draw in draws if draw.step == step],
                key=lambda draw: draw.event_index,
            )
            batch = [sample_map[draw.sample_id] for draw in step_draws]
            step_loss = model.train(
                batch,
                class_weights,
                float(config["learning_rate"]),
                float(config["l2_penalty"]),
            )
            step_ids.append([draw.sample_id for draw in step_draws])
            step_losses.append(step_loss)
        evaluation = model.evaluate(samples, class_weights)
        total = sum(len(ids) for ids in step_ids)
        train_loss = sum(
            loss * len(ids) for loss, ids in zip(step_losses, step_ids, strict=True)
        ) / total
        bucket_distribution = {bucket: 0 for bucket in BUCKET_NAMES}
        class_distribution = {name: 0 for name in CLASS_NAMES}
        for draw in draws:
            bucket_distribution[draw.bucket] += 1
            class_distribution[sample_map[draw.sample_id].label] += 1
        record = RefRound(
            round_no=round_no,
            train_loss=train_loss,
            eval_loss=evaluation["loss"],
            accuracy=evaluation["accuracy"],
            recalls=evaluation["recalls"],
            supports=evaluation["supports"],
            correct=evaluation["correct"],
            bucket_weights=weights,
            bucket_distribution=bucket_distribution,
            class_distribution=class_distribution,
            sample_ids_by_step=step_ids,
            step_losses=step_losses,
            predictions=evaluation["predictions"],
            sample_losses=evaluation["sample_losses"],
        )
        rounds.append(record)
        if on_round is not None:
            on_round(record, model, sampler)
    return rounds


def _difficulty_check(
    artifacts_dir: Path,
    samples: list[RefSample],
    boundaries: RefBoundaries,
    connection: sqlite3.Connection,
) -> dict[str, Any]:
    db_samples = {
        row["sample_id"]: dict(row)
        for row in connection.execute("SELECT * FROM samples ORDER BY sample_id")
    }
    first_sample_mismatch = None
    for sample in samples:
        db = db_samples.get(sample.sample_id)
        if db is None:
            first_sample_mismatch = {
                "sample_id": sample.sample_id,
                "reason": "missing_from_primary_sample_table",
                "input_basis": {
                    "initial_loss": sample.initial_loss,
                    "confidence": sample.confidence,
                    "analytic_difficulty": sample.truth,
                    "features": dict(zip(FEATURE_NAMES, sample.features, strict=True)),
                },
            }
            break
        checks = {
            "difficulty_score": abs(sample.score - db["difficulty_score"]) <= 1e-12,
            "difficulty_rank": sample.rank == db["difficulty_rank"],
            "bucket": sample.bucket == db["bucket"],
            "truth_bucket": sample.truth_bucket == db["truth_bucket"],
        }
        if not all(checks.values()):
            first_sample_mismatch = {
                "sample_id": sample.sample_id,
                "reason": "difficulty_record_mismatch",
                "checks": checks,
                "input_basis": {
                    "initial_loss": sample.initial_loss,
                    "confidence": sample.confidence,
                    "analytic_difficulty": sample.truth,
                    "features": dict(zip(FEATURE_NAMES, sample.features, strict=True)),
                },
                "reference": {
                    "difficulty_score": sample.score,
                    "difficulty_rank": sample.rank,
                    "bucket": sample.bucket,
                    "truth_bucket": sample.truth_bucket,
                },
                "primary": {
                    "difficulty_score": db["difficulty_score"],
                    "difficulty_rank": db["difficulty_rank"],
                    "bucket": db["bucket"],
                    "truth_bucket": db["truth_bucket"],
                },
            }
            break
    boundary_row = connection.execute(
        "SELECT * FROM bucket_boundaries ORDER BY sample_count DESC LIMIT 1"
    ).fetchone()
    boundary_match = (
        boundary_row is not None
        and abs(boundary_row["lower_boundary"] - boundaries.lower) <= 1e-12
        and abs(boundary_row["upper_boundary"] - boundaries.upper) <= 1e-12
    )
    reference_hard = sorted(
        sample.sample_id for sample in samples if sample.truth_bucket == "hard"
    )
    primary_hard = sorted(
        sample_id
        for sample_id, row in db_samples.items()
        if row["truth_bucket"] == "hard"
    )
    return {
        "status": "PASS"
        if first_sample_mismatch is None and boundary_match and reference_hard == primary_hard
        else "FAIL",
        "first_mismatch_sample": first_sample_mismatch,
        "boundary_match": boundary_match,
        "reference_boundaries": {
            "lower": boundaries.lower,
            "upper": boundaries.upper,
            "counts": boundaries.counts,
        },
        "primary_boundaries": None
        if boundary_row is None
        else {
            "lower": boundary_row["lower_boundary"],
            "upper": boundary_row["upper_boundary"],
            "counts": json.loads(boundary_row["truth_counts_json"]),
        },
        "hard_subset_match": reference_hard == primary_hard,
        "reference_hard_sample_ids": reference_hard,
        "input_basis": (
            "analytic truth quantiles with right-closed intervals; score formula "
            "w_loss*minmax(initial_loss)+w_conf*minmax(1-confidence)"
        ),
    }


def _query_rounds(
    connection: sqlite3.Connection, strategy: str
) -> tuple[dict[int, dict[str, Any]], dict[int, list[dict[str, Any]]]]:
    rounds: dict[int, dict[str, Any]] = {}
    recalls: dict[int, dict[str, dict[str, Any]]] = {}
    for row in connection.execute(
        "SELECT * FROM round_metrics WHERE strategy = ? ORDER BY round_no",
        (strategy,),
    ):
        rounds[row["round_no"]] = dict(row)
    for row in connection.execute(
        "SELECT * FROM class_recalls WHERE strategy = ? ORDER BY round_no, class_name",
        (strategy,),
    ):
        recalls.setdefault(row["round_no"], {})[row["class_name"]] = dict(row)
    steps: dict[int, list[dict[str, Any]]] = {}
    for row in connection.execute(
        "SELECT * FROM step_metrics WHERE strategy = ? ORDER BY round_no, step",
        (strategy,),
    ):
        steps.setdefault(row["round_no"], []).append(dict(row))
    for round_no, record in rounds.items():
        record["recalls"] = {
            name: recalls[round_no][name]["recall"] for name in CLASS_NAMES
        }
        record["supports"] = {
            name: recalls[round_no][name]["support"] for name in CLASS_NAMES
        }
        record["correct"] = {
            name: recalls[round_no][name]["correct"] for name in CLASS_NAMES
        }
    return rounds, steps


def _training_check(
    connection: sqlite3.Connection,
    strategy: str,
    reference_rounds: Sequence[RefRound],
    config: dict[str, Any],
    class_weights: dict[str, float],
) -> dict[str, Any]:
    primary_rounds, primary_steps = _query_rounds(connection, strategy)
    first_round_mismatch = None
    for reference_round in reference_rounds:
        primary = primary_rounds.get(reference_round.round_no)
        if primary is None:
            first_round_mismatch = {
                "round_no": reference_round.round_no,
                "kind": "missing_primary_round",
                "input_basis": {
                    "bucket_weights": reference_round.bucket_weights,
                    "sample_ids_by_step": reference_round.sample_ids_by_step,
                    "class_weights": class_weights,
                },
            }
            break
        step_rows = primary_steps.get(reference_round.round_no, [])
        step_sample_match = len(step_rows) == len(reference_round.sample_ids_by_step)
        for step_index, step_row in enumerate(step_rows):
            primary_ids = json.loads(step_row["sample_ids_json"])
            if primary_ids != reference_round.sample_ids_by_step[step_index]:
                step_sample_match = False
                break
        numeric_checks = {
            "train_loss": abs(reference_round.train_loss - primary["train_loss"]) <= 1e-10,
            "eval_loss": abs(reference_round.eval_loss - primary["eval_loss"]) <= 1e-10,
            "accuracy": abs(reference_round.accuracy - primary["accuracy"]) <= 1e-12,
            "recalls": all(
                abs(reference_round.recalls[name] - primary["recalls"][name]) <= 1e-12
                for name in CLASS_NAMES
            ),
            "bucket_distribution": reference_round.bucket_distribution
            == json.loads(primary["bucket_distribution_json"]),
            "step_sample_sequence": step_sample_match,
        }
        if not all(numeric_checks.values()):
            first_round_mismatch = {
                "round_no": reference_round.round_no,
                "kind": "round_or_sampling_record_mismatch",
                "checks": numeric_checks,
                "input_basis": {
                    "bucket_weights": reference_round.bucket_weights,
                    "class_weights": class_weights,
                    "reference_step_sample_ids": reference_round.sample_ids_by_step,
                    "primary_step_sample_ids": [
                        json.loads(row["sample_ids_json"]) for row in step_rows
                    ],
                },
                "reference": {
                    "train_loss": reference_round.train_loss,
                    "eval_loss": reference_round.eval_loss,
                    "accuracy": reference_round.accuracy,
                    "recalls": reference_round.recalls,
                    "bucket_distribution": reference_round.bucket_distribution,
                },
                "primary": {
                    "train_loss": primary["train_loss"],
                    "eval_loss": primary["eval_loss"],
                    "accuracy": primary["accuracy"],
                    "recalls": primary["recalls"],
                    "bucket_distribution": json.loads(primary["bucket_distribution_json"]),
                },
                "round_config_snapshot": config,
            }
            break
    return {
        "status": "PASS" if first_round_mismatch is None else "FAIL",
        "first_mismatch_round": first_round_mismatch,
        "rounds_compared": len(reference_rounds),
        "input_basis": (
            "same fixed seed, same initial softmax parameters, same balanced "
            "class weights, and the reference's independently reconstructed sampling order"
        ),
    }


def _resume_check(
    artifacts_dir: Path,
    samples: Sequence[RefSample],
    config: dict[str, Any],
    class_weights: dict[str, float],
    reference_curriculum_rounds: Sequence[RefRound],
) -> dict[str, Any]:
    checkpoint_path = artifacts_dir / "checkpoints" / "curriculum_resume_probe.npz"
    if not checkpoint_path.exists():
        return {
            "status": "FAIL",
            "first_mismatch_round": None,
            "reason": "E_REFERENCE_RESUME_CHECKPOINT_MISSING",
            "input_basis": {"path": str(checkpoint_path)},
        }
    with np.load(checkpoint_path, allow_pickle=False) as archive:
        weight = np.asarray(archive["weight"], dtype=np.float64)
        bias = np.asarray(archive["bias"], dtype=np.float64)
        metadata = json.loads(str(archive["metadata_json"].item()))
    model = RefSoftmax(weight, bias)
    state = metadata.get("sampling_rng_state")
    sampler_state = metadata.get("sampler_state")
    rng = np.random.default_rng(int(config["seed"]))
    if isinstance(sampler_state, dict) and isinstance(
        sampler_state.get("rng_state"), dict
    ):
        rng.bit_generator.state = sampler_state["rng_state"]
    elif state is not None:
        rng.bit_generator.state = state
    hard_cursors = (
        sampler_state.get("hard_cursors")
        if isinstance(sampler_state, dict)
        else None
    )
    sampler = RefCurriculumSampler(samples, config, rng, hard_cursors=hard_cursors)
    probe_round = int(metadata["round_no"])
    resumed_rounds = reference_train(
        samples,
        config,
        "curriculum",
        model=model,
        class_weights=class_weights,
        sampler=sampler,
        start_round=probe_round + 1,
    )
    full_by_round = {
        record.round_no: record for record in reference_curriculum_rounds
    }
    first_mismatch = None
    for resumed in resumed_rounds:
        expected = full_by_round.get(resumed.round_no)
        if expected is None:
            first_mismatch = {
                "round_no": resumed.round_no,
                "kind": "missing_uninterrupted_round",
            }
            break
        checks = {
            "step_sample_sequence": resumed.sample_ids_by_step
            == expected.sample_ids_by_step,
            "train_loss": abs(resumed.train_loss - expected.train_loss) <= 1e-12,
            "eval_loss": abs(resumed.eval_loss - expected.eval_loss) <= 1e-12,
            "accuracy": abs(resumed.accuracy - expected.accuracy) <= 1e-12,
            "recalls": all(
                abs(resumed.recalls[name] - expected.recalls[name]) <= 1e-12
                for name in CLASS_NAMES
            ),
        }
        if not all(checks.values()):
            first_mismatch = {
                "round_no": resumed.round_no,
                "kind": "resumed_sequence_diverged",
                "checks": checks,
                "input_basis": {
                    "checkpoint_round": probe_round,
                    "strategy_id": metadata.get("strategy_id"),
                    "bucket_snapshot_hash": metadata.get("bucket_snapshot_hash"),
                    "sampling_rng_state": state,
                    "resumed_step_sample_ids": resumed.sample_ids_by_step,
                    "uninterrupted_step_sample_ids": expected.sample_ids_by_step,
                },
                "resumed": {
                    "train_loss": resumed.train_loss,
                    "eval_loss": resumed.eval_loss,
                    "accuracy": resumed.accuracy,
                    "recalls": resumed.recalls,
                },
                "uninterrupted": {
                    "train_loss": expected.train_loss,
                    "eval_loss": expected.eval_loss,
                    "accuracy": expected.accuracy,
                    "recalls": expected.recalls,
                },
            }
            break
    audit_path = artifacts_dir / "resume_audit.json"
    main_audit = (
        json.loads(audit_path.read_text(encoding="utf-8"))
        if audit_path.exists()
        else None
    )
    return {
        "status": "PASS" if first_mismatch is None else "FAIL",
        "first_mismatch_round": first_mismatch,
        "checkpoint_round": probe_round,
        "rounds_compared": len(resumed_rounds),
        "primary_resume_audit_status": (
            None if main_audit is None else main_audit.get("status")
        ),
        "input_basis": (
            "reference loaded the probe checkpoint tensors and serialized RNG state "
            "without importing main-pipeline functions"
        ),
    }


def _hard_subset_reference(
    samples: Sequence[RefSample],
    curriculum: Sequence[RefRound],
    control: Sequence[RefRound],
) -> dict[str, Any]:
    hard = [sample for sample in samples if sample.truth_bucket == "hard"]
    curriculum_final = curriculum[-1]
    control_final = control[-1]
    by_class: dict[str, Any] = {}
    for class_name in CLASS_NAMES:
        members = [sample for sample in hard if sample.label == class_name]
        correct_curriculum = sum(
            int(curriculum_final.predictions[sample.sample_id] == sample.label)
            for sample in members
        )
        correct_control = sum(
            int(control_final.predictions[sample.sample_id] == sample.label)
            for sample in members
        )
        count = len(members)
        by_class[class_name] = {
            "hard_sample_count": count,
            "curriculum_recall": correct_curriculum / count if count else 0.0,
            "control_recall": correct_control / count if count else 0.0,
            "recall_difference_curriculum_minus_control": (
                (correct_curriculum - correct_control) / count if count else 0.0
            ),
        }
    count = len(hard)
    return {
        "hard_sample_count": count,
        "hard_sample_ids": sorted(sample.sample_id for sample in hard),
        "by_class": by_class,
        "overall": {
            "curriculum_recall": sum(
                int(curriculum_final.predictions[sample.sample_id] == sample.label)
                for sample in hard
            )
            / count,
            "control_recall": sum(
                int(control_final.predictions[sample.sample_id] == sample.label)
                for sample in hard
            )
            / count,
        },
    }


def run_reference_check(artifacts_dir: Path) -> dict[str, Any]:
    artifacts_dir = Path(artifacts_dir)
    samples, config = load_artifacts(artifacts_dir)
    reference_samples, boundaries = reference_difficulty(samples, config)
    class_weights = reference_class_weights(reference_samples)
    connection = sqlite3.connect(artifacts_dir / "weld_training.sqlite3")
    connection.row_factory = sqlite3.Row
    try:
        difficulty_report = _difficulty_check(
            artifacts_dir, reference_samples, boundaries, connection
        )
        curriculum_model = RefSoftmax.initialize(len(FEATURE_NAMES), int(config["seed"]))
        control_model = RefSoftmax.initialize(len(FEATURE_NAMES), int(config["seed"]))
        curriculum_sampler = RefCurriculumSampler(
            reference_samples, config, np.random.default_rng(int(config["seed"]))
        )
        control_sampler = RefFixedSampler(reference_samples, config)
        curriculum_rounds = reference_train(
            reference_samples,
            config,
            "curriculum",
            model=curriculum_model,
            class_weights=class_weights,
            sampler=curriculum_sampler,
        )
        control_rounds = reference_train(
            reference_samples,
            config,
            "control",
            model=control_model,
            class_weights=class_weights,
            sampler=control_sampler,
        )
        curriculum_check = _training_check(
            connection,
            "curriculum",
            curriculum_rounds,
            config,
            class_weights,
        )
        control_check = _training_check(
            connection,
            "control",
            control_rounds,
            config,
            class_weights,
        )
        hard_reference = _hard_subset_reference(
            reference_samples, curriculum_rounds, control_rounds
        )
        comparison_path = artifacts_dir / "hard_subset_comparison.json"
        primary_hard = (
            json.loads(comparison_path.read_text(encoding="utf-8"))
            if comparison_path.exists()
            else None
        )
        hard_match = primary_hard is not None
        hard_first_mismatch = None
        if primary_hard is not None:
            for class_name in CLASS_NAMES:
                reference_class = hard_reference["by_class"][class_name]
                primary_class = primary_hard["by_class"][class_name]
                checks = {
                    "hard_sample_count": reference_class["hard_sample_count"]
                    == primary_class["hard_sample_count"],
                    "curriculum_recall": abs(
                        reference_class["curriculum_recall"]
                        - primary_class["curriculum_recall"]
                    )
                    <= 1e-12,
                    "control_recall": abs(
                        reference_class["control_recall"]
                        - primary_class["control_recall"]
                    )
                    <= 1e-12,
                    "recall_difference": abs(
                        reference_class["recall_difference_curriculum_minus_control"]
                        - primary_class["recall_difference_curriculum_minus_control"]
                    )
                    <= 1e-12,
                }
                if not all(checks.values()):
                    hard_match = False
                    hard_first_mismatch = {
                        "class_name": class_name,
                        "checks": checks,
                        "input_basis": {
                            "hard_sample_ids": hard_reference["hard_sample_ids"],
                            "final_round": int(config["total_rounds"]),
                            "class_weights": class_weights,
                        },
                        "reference": reference_class,
                        "primary": primary_class,
                    }
                    break
        resume_report = _resume_check(
            artifacts_dir,
            reference_samples,
            config,
            class_weights,
            curriculum_rounds,
        )
        report = {
            "reference_imports_main_pipeline": False,
            "difficulty": difficulty_report,
            "training": {
                "curriculum": curriculum_check,
                "control": control_check,
            },
            "hard_subset": {
                "status": "PASS" if hard_match else "FAIL",
                "first_mismatch_class": hard_first_mismatch,
                "reference": hard_reference,
                "primary": primary_hard,
                "statistical_basis": (
                    "paired final-round predictions on the fixed analytic hard subset; "
                    "recall difference = (curriculum correct - control correct) / n"
                ),
            },
            "resume": resume_report,
        }
        report["status"] = (
            "PASS"
            if difficulty_report["status"] == "PASS"
            and curriculum_check["status"] == "PASS"
            and control_check["status"] == "PASS"
            and hard_match
            and resume_report["status"] == "PASS"
            else "FAIL"
        )
        return report
    finally:
        connection.close()
