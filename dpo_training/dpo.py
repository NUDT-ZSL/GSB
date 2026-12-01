"""Main DPO objective implementation and its NumPy gradient."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .data import PreferenceSample
from .model import BigramLanguageModel


def stable_sigmoid(value: float) -> float:
    if value >= 0.0:
        return float(1.0 / (1.0 + np.exp(-value)))
    exp_value = float(np.exp(value))
    return float(exp_value / (1.0 + exp_value))


def dpo_loss_from_margin(margin: float) -> float:
    """`-log sigmoid(margin)`, evaluated without overflow."""

    return float(np.logaddexp(0.0, -float(margin)))


@dataclass(frozen=True)
class DPOTerms:
    policy_chosen_logp: float
    policy_rejected_logp: float
    reference_chosen_logp: float
    reference_rejected_logp: float
    chosen_raw_log_ratio: float
    rejected_raw_log_ratio: float
    chosen_reward: float
    rejected_reward: float
    reward_margin: float
    loss: float


def compute_dpo_terms(
    policy_chosen_logp: float,
    policy_rejected_logp: float,
    reference_chosen_logp: float,
    reference_rejected_logp: float,
    temperature: float,
) -> DPOTerms:
    """Construct implicit rewards and the pairwise DPO loss.

    `temperature` is the standard DPO beta coefficient:
        reward(side) = temperature * (log pi(side) - log pi_ref(side))
        margin = reward(chosen) - reward(rejected)
        loss = softplus(-margin)
    """

    if not (np.isfinite(temperature) and temperature > 0.0):
        raise ValueError("DPO temperature must be finite and greater than zero")
    values = (
        policy_chosen_logp,
        policy_rejected_logp,
        reference_chosen_logp,
        reference_rejected_logp,
    )
    if not all(np.isfinite(value) for value in values):
        raise ValueError("DPO log probabilities must all be finite")

    chosen_raw_log_ratio = float(policy_chosen_logp) - float(reference_chosen_logp)
    rejected_raw_log_ratio = float(policy_rejected_logp) - float(reference_rejected_logp)
    chosen_reward = float(temperature) * chosen_raw_log_ratio
    rejected_reward = float(temperature) * rejected_raw_log_ratio
    reward_margin = chosen_reward - rejected_reward
    loss = dpo_loss_from_margin(reward_margin)
    return DPOTerms(
        policy_chosen_logp=float(policy_chosen_logp),
        policy_rejected_logp=float(policy_rejected_logp),
        reference_chosen_logp=float(reference_chosen_logp),
        reference_rejected_logp=float(reference_rejected_logp),
        chosen_raw_log_ratio=float(chosen_raw_log_ratio),
        rejected_raw_log_ratio=float(rejected_raw_log_ratio),
        chosen_reward=float(chosen_reward),
        rejected_reward=float(rejected_reward),
        reward_margin=float(reward_margin),
        loss=float(loss),
    )


def dpo_gradient_for_pair(
    policy_model: BigramLanguageModel,
    sample: PreferenceSample,
    terms: DPOTerms,
    temperature: float,
) -> np.ndarray:
    """Analytic gradient of the DPO loss with respect to policy weights."""

    sigmoid_negative_margin = stable_sigmoid(-terms.reward_margin)
    chosen_coefficient = -float(temperature) * sigmoid_negative_margin
    rejected_coefficient = float(temperature) * sigmoid_negative_margin
    _, chosen_gradient = policy_model.sequence_logprob_and_gradient(
        sample.chosen_tokens, chosen_coefficient
    )
    _, rejected_gradient = policy_model.sequence_logprob_and_gradient(
        sample.rejected_tokens, rejected_coefficient
    )
    return chosen_gradient + rejected_gradient


@dataclass(frozen=True)
class EvaluatedPair:
    sample: PreferenceSample
    terms: DPOTerms

    @property
    def preferred(self) -> bool:
        return self.terms.reward_margin > 0.0

    def as_record(self) -> dict[str, object]:
        return {
            "sample_id": self.sample.sample_id,
            "context_id": self.sample.context_id,
            "chosen_text": self.sample.chosen_text,
            "rejected_text": self.sample.rejected_text,
            "chosen_tokens": list(self.sample.chosen_tokens),
            "rejected_tokens": list(self.sample.rejected_tokens),
            "policy_chosen_logp": self.terms.policy_chosen_logp,
            "policy_rejected_logp": self.terms.policy_rejected_logp,
            "reference_chosen_logp": self.terms.reference_chosen_logp,
            "reference_rejected_logp": self.terms.reference_rejected_logp,
            "chosen_raw_log_ratio": self.terms.chosen_raw_log_ratio,
            "rejected_raw_log_ratio": self.terms.rejected_raw_log_ratio,
            "chosen_reward": self.terms.chosen_reward,
            "rejected_reward": self.terms.rejected_reward,
            "reward_margin": self.terms.reward_margin,
            "loss": self.terms.loss,
            "preferred": self.preferred,
        }


def evaluate_preferences(
    policy_model: BigramLanguageModel,
    reference_model: BigramLanguageModel,
    samples: Sequence[PreferenceSample],
    temperature: float,
) -> list[EvaluatedPair]:
    """Compute all four log probabilities, rewards and loss for each pair."""

    evaluated: list[EvaluatedPair] = []
    for sample in samples:
        policy_chosen = policy_model.sequence_logprob(sample.chosen_tokens)
        policy_rejected = policy_model.sequence_logprob(sample.rejected_tokens)
        reference_chosen = reference_model.sequence_logprob(sample.chosen_tokens)
        reference_rejected = reference_model.sequence_logprob(sample.rejected_tokens)
        terms = compute_dpo_terms(
            policy_chosen,
            policy_rejected,
            reference_chosen,
            reference_rejected,
            temperature,
        )
        evaluated.append(EvaluatedPair(sample=sample, terms=terms))
    return evaluated


def mean_loss(evaluated: Iterable[EvaluatedPair]) -> float:
    losses = [pair.terms.loss for pair in evaluated]
    if not losses:
        raise ValueError("cannot average an empty list of DPO losses")
    return float(np.mean(np.asarray(losses, dtype=np.float64)))
