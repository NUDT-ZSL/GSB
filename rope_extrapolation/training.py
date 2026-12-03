"""Training loop and perplexity/evidence statistics."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

import numpy as np

from .corpus import LiteratureCorpus, LiteratureSequence
from .model import AdamOptimizer, MiniTransformer, sequence_nll


LENGTH_BANDS: tuple[str, ...] = ("short", "medium", "long")


@dataclass
class PPLAccumulator:
    total_nll: float = 0.0
    token_count: int = 0
    sample_count: int = 0

    def add(self, nll: float, token_count: int) -> None:
        self.total_nll += float(nll)
        self.token_count += int(token_count)
        self.sample_count += 1

    def as_dict(self) -> dict[str, Any]:
        if self.token_count <= 0:
            perplexity = float("nan")
        else:
            perplexity = float(np.exp(self.total_nll / self.token_count))
        return {
            "perplexity": perplexity,
            "nll": float(self.total_nll),
            "token_count": int(self.token_count),
            "sample_count": int(self.sample_count),
        }


def evaluate_sequences(
    model: MiniTransformer,
    sequences: Iterable[LiteratureSequence],
    angles: np.ndarray,
) -> dict[str, Any]:
    """Compute perplexity grouped by length band and then by domain."""

    by_length: dict[str, PPLAccumulator] = {
        band: PPLAccumulator() for band in LENGTH_BANDS
    }
    by_length_domain: dict[str, PPLAccumulator] = {}
    per_sequence: list[dict[str, Any]] = []

    for sequence in sequences:
        if sequence.length_band not in by_length:
            by_length[sequence.length_band] = PPLAccumulator()
        group_key = f"{sequence.length_band}|{sequence.domain}"
        if group_key not in by_length_domain:
            by_length_domain[group_key] = PPLAccumulator()
        tokens = np.asarray(sequence.tokens, dtype=np.int64)[None, :]
        logits = model.forward(tokens, angles[:, :, : sequence.length, :])
        nll, token_count = sequence_nll(logits, tokens)
        by_length[sequence.length_band].add(nll, token_count)
        by_length_domain[group_key].add(nll, token_count)
        per_sequence.append(
            {
                "sequence_id": sequence.sequence_id,
                "length_band": sequence.length_band,
                "domain": sequence.domain,
                "length": sequence.length,
                "perplexity": float(np.exp(nll / token_count)),
                "nll": float(nll),
                "token_count": int(token_count),
            }
        )

    length_records = {
        band: accumulator.as_dict()
        for band, accumulator in by_length.items()
        if accumulator.sample_count > 0
    }
    domain_records: dict[str, dict[str, PPLAccumulator]] = {}
    for key, accumulator in by_length_domain.items():
        band, domain = key.split("|", 1)
        domain_records.setdefault(band, {})[domain] = accumulator

    by_length_domain_records: dict[str, dict[str, dict[str, Any]]] = {
        band: {
            domain: accumulator.as_dict()
            for domain, accumulator in sorted(domains.items())
        }
        for band, domains in sorted(domain_records.items())
    }
    return {
        "by_length": length_records,
        "by_length_domain": by_length_domain_records,
        "per_sequence": per_sequence,
    }


def deterministic_training_order(length: int, seed: int) -> list[int]:
    if length <= 0:
        return []
    rng = np.random.default_rng(int(seed))
    return [int(index) for index in rng.permutation(length)]


@dataclass
class TrainRunResult:
    run_name: str
    model: MiniTransformer
    angles: np.ndarray
    steps: int
    history: list[dict[str, Any]] = field(default_factory=list)
    evaluation: dict[str, Any] = field(default_factory=dict)

    @property
    def final_loss(self) -> float:
        if not self.history:
            return float("nan")
        return float(self.history[-1]["train_loss"])

    @property
    def segment_ppl(self) -> dict[str, float]:
        return {
            band: float(record["perplexity"])
            for band, record in self.evaluation.get("by_length", {}).items()
        }


def train_model(
    model: MiniTransformer,
    train_sequences: Iterable[LiteratureSequence],
    validation_sequences: Iterable[LiteratureSequence],
    angles: np.ndarray,
    *,
    run_name: str,
    steps: int,
    learning_rate: float = 1e-3,
    batch_order_seed: int = 20261204,
    clip_norm: float = 1.0,
    evaluate_each_step: bool = True,
) -> TrainRunResult:
    """Train with causal NLL and record step loss plus segment validation PPL."""

    train_list = list(train_sequences)
    validation_list = list(validation_sequences)
    if not train_list:
        raise ValueError("at least one training sequence is required")
    if steps < 0:
        raise ValueError("steps must be non-negative")
    order = deterministic_training_order(len(train_list), batch_order_seed)
    optimizer = AdamOptimizer(
        model.params,
        learning_rate=learning_rate,
        clip_norm=clip_norm,
    )
    history: list[dict[str, Any]] = []

    evaluation = evaluate_sequences(model, validation_list, angles)
    for step_index in range(int(steps)):
        sequence = train_list[order[step_index % len(order)]]
        tokens = np.asarray(sequence.tokens, dtype=np.int64)[None, :]
        loss, gradients = model.loss_and_gradients(
            tokens, angles[:, :, : sequence.length, :]
        )
        gradient_norm = optimizer.step(gradients)
        record: dict[str, Any] = {
            "run_name": run_name,
            "step": step_index + 1,
            "train_loss": float(loss),
            "gradient_norm": float(gradient_norm),
            "train_sequence_id": sequence.sequence_id,
            "train_length_band": sequence.length_band,
            "train_length": sequence.length,
        }
        if evaluate_each_step:
            step_evaluation = evaluate_sequences(
                model, validation_list, angles
            )
            record["segment_ppl"] = {
                band: float(value["perplexity"])
                for band, value in step_evaluation["by_length"].items()
            }
            evaluation = step_evaluation
        history.append(record)

    if steps == 0:
        evaluation = evaluate_sequences(model, validation_list, angles)
    elif not evaluate_each_step:
        evaluation = evaluate_sequences(model, validation_list, angles)

    return TrainRunResult(
        run_name=run_name,
        model=model,
        angles=angles,
        steps=int(steps),
        history=history,
        evaluation=evaluation,
    )


def detect_degradation_knee(
    segment_ppl: Mapping[str, float],
    increase_threshold: float = 0.25,
    bands: Iterable[str] = LENGTH_BANDS,
) -> dict[str, Any]:
    """Find the first adjacent-band PPL increase at/above the threshold.

    The threshold is a relative increase:
    ``(ppl_next - ppl_previous) / ppl_previous``.  The returned knee is the
    first band whose entry marks the transition into degradation.  No band is
    selected by hand.
    """

    if increase_threshold < 0:
        raise ValueError("increase_threshold must be non-negative")
    ordered_bands = tuple(band for band in bands if band in segment_ppl)
    transitions: list[dict[str, Any]] = []
    knee: dict[str, Any] | None = None
    for previous, current in zip(ordered_bands, ordered_bands[1:]):
        previous_ppl = float(segment_ppl[previous])
        current_ppl = float(segment_ppl[current])
        relative_increase = (
            (current_ppl - previous_ppl) / previous_ppl
            if previous_ppl > 0
            else float("inf")
        )
        transition = {
            "from_band": previous,
            "to_band": current,
            "previous_perplexity": previous_ppl,
            "current_perplexity": current_ppl,
            "relative_increase": float(relative_increase),
            "exceeds_threshold": bool(
                relative_increase >= float(increase_threshold)
            ),
        }
        transitions.append(transition)
        if knee is None and transition["exceeds_threshold"]:
            knee = {
                "position": current,
                "between": [previous, current],
                "relative_increase": float(relative_increase),
                "threshold": float(increase_threshold),
                "previous_perplexity": previous_ppl,
                "current_perplexity": current_ppl,
            }

    return {
        "threshold": float(increase_threshold),
        "knee": knee,
        "degradation_detected": knee is not None,
        "transitions": transitions,
    }


def segment_ppl_table(
    segment_ppl: Mapping[str, float],
) -> list[dict[str, Any]]:
    return [
        {"length_band": band, "perplexity": float(segment_ppl[band])}
        for band in LENGTH_BANDS
        if band in segment_ppl
    ]
