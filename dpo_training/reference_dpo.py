"""Independent DPO reference implementation.

This module intentionally does not import model, training or main-DPO code.
It receives only the four logarithmic probabilities and recomputes rewards,
reward margin and loss from the DPO formula.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence


@dataclass(frozen=True)
class ReferenceDPOResult:
    chosen_reward: float
    rejected_reward: float
    reward_margin: float
    loss: float


def _softplus_negative_margin(margin: float) -> float:
    """Compute log(1 + exp(-margin)) without overflow."""

    if margin >= 0.0:
        return math.log1p(math.exp(-margin))
    if margin < -40.0:
        return -margin + math.log1p(math.exp(margin))
    return math.log1p(math.exp(-margin))


def recompute_dpo(
    policy_chosen_logp: float,
    policy_rejected_logp: float,
    reference_chosen_logp: float,
    reference_rejected_logp: float,
    temperature: float,
) -> ReferenceDPOResult:
    """Recompute the DPO quantities from log probabilities alone."""

    if not math.isfinite(temperature) or temperature <= 0.0:
        raise ValueError("DPO temperature must be finite and greater than zero")
    values = (
        float(policy_chosen_logp),
        float(policy_rejected_logp),
        float(reference_chosen_logp),
        float(reference_rejected_logp),
    )
    if not all(math.isfinite(value) for value in values):
        raise ValueError("all four DPO log probabilities must be finite")

    chosen_reward = temperature * (values[0] - values[2])
    rejected_reward = temperature * (values[1] - values[3])
    reward_margin = chosen_reward - rejected_reward
    loss = _softplus_negative_margin(reward_margin)
    return ReferenceDPOResult(
        chosen_reward=chosen_reward,
        rejected_reward=rejected_reward,
        reward_margin=reward_margin,
        loss=loss,
    )


def check_pairs(
    training_records: Sequence[Mapping[str, Any]],
    temperature: float,
    tolerance: float,
) -> dict[str, Any]:
    """Compare independently recomputed values with primary-pipeline records.

    Each record must expose `sample_id` and the four log-probability fields.
    The primary values are read from `loss` and `reward_margin` (or
    `reference_loss` / `reference_reward_margin` when explicit expected keys
    are supplied).
    """

    if tolerance < 0.0:
        raise ValueError("comparison tolerance cannot be negative")

    pair_results: list[dict[str, Any]] = []
    mismatched_ids: list[str] = []
    max_loss_error = 0.0
    max_margin_error = 0.0
    max_chosen_reward_error = 0.0
    max_rejected_reward_error = 0.0

    for index, record in enumerate(training_records):
        sample_id = str(record.get("sample_id", f"pair-{index:03d}"))
        recomputed = recompute_dpo(
            float(record["policy_chosen_logp"]),
            float(record["policy_rejected_logp"]),
            float(record["reference_chosen_logp"]),
            float(record["reference_rejected_logp"]),
            temperature,
        )
        expected_loss = float(
            record.get("reference_loss", record.get("loss"))
        )
        expected_margin = float(
            record.get("reference_reward_margin", record.get("reward_margin"))
        )
        expected_chosen = float(
            record.get("reference_chosen_reward", record.get("chosen_reward", math.nan))
        )
        expected_rejected = float(
            record.get("reference_rejected_reward", record.get("rejected_reward", math.nan))
        )

        loss_error = abs(recomputed.loss - expected_loss)
        margin_error = abs(recomputed.reward_margin - expected_margin)
        chosen_error = (
            abs(recomputed.chosen_reward - expected_chosen)
            if math.isfinite(expected_chosen)
            else 0.0
        )
        rejected_error = (
            abs(recomputed.rejected_reward - expected_rejected)
            if math.isfinite(expected_rejected)
            else 0.0
        )
        max_loss_error = max(max_loss_error, loss_error)
        max_margin_error = max(max_margin_error, margin_error)
        max_chosen_reward_error = max(max_chosen_reward_error, chosen_error)
        max_rejected_reward_error = max(max_rejected_reward_error, rejected_error)
        inconsistent = loss_error > tolerance or margin_error > tolerance
        if inconsistent:
            mismatched_ids.append(sample_id)
        pair_results.append(
            {
                "sample_id": sample_id,
                "recomputed_loss": recomputed.loss,
                "expected_loss": expected_loss,
                "loss_abs_error": loss_error,
                "recomputed_reward_margin": recomputed.reward_margin,
                "expected_reward_margin": expected_margin,
                "reward_margin_abs_error": margin_error,
                "recomputed_chosen_reward": recomputed.chosen_reward,
                "recomputed_rejected_reward": recomputed.rejected_reward,
                "consistent": not inconsistent,
            }
        )

    return {
        "tolerance": float(tolerance),
        "max_abs_loss_error": float(max_loss_error),
        "max_abs_reward_margin_error": float(max_margin_error),
        "max_abs_chosen_reward_error": float(max_chosen_reward_error),
        "max_abs_rejected_reward_error": float(max_rejected_reward_error),
        "numerically_consistent": not mismatched_ids,
        "mismatched_sample_ids": mismatched_ids,
        "pairs": pair_results,
    }
