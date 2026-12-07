"""Distribution comparison and offset-safe speculative verification."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

import numpy as np


@dataclass(frozen=True)
class PositionDecision:
    position: int
    accepted: bool
    divergence: float
    distributions_equal: bool
    basis: str
    metric: str = "total_variation"

    def to_dict(self) -> dict[str, object]:
        return {
            "position": self.position,
            "accepted": self.accepted,
            "divergence": self.divergence,
            "metric": self.metric,
            "distributions_equal": self.distributions_equal,
            "basis": self.basis,
        }


def _normalized_distribution(values: Iterable[float], name: str) -> np.ndarray:
    array = np.asarray(list(values), dtype=np.float64)
    if array.ndim != 1 or array.size == 0:
        raise ValueError(f"{name} distribution must be a non-empty 1-D sequence")
    if not np.all(np.isfinite(array)):
        raise ValueError(f"{name} distribution contains a non-finite value")
    if np.any(array < 0.0):
        raise ValueError(f"{name} distribution contains a negative value")
    total = float(np.sum(array))
    if total <= 0.0:
        raise ValueError(f"{name} distribution has zero mass")
    return array / total


def total_variation(draft: Iterable[float], target: Iterable[float]) -> float:
    left = _normalized_distribution(draft, "draft")
    right = _normalized_distribution(target, "target")
    if left.shape != right.shape:
        raise ValueError("draft and target distributions must have the same shape")
    return float(0.5 * np.sum(np.abs(left - right)))


def compare_position(
    draft: Iterable[float],
    target: Iterable[float],
    acceptance_threshold: float,
    position: int = 0,
) -> PositionDecision:
    if not np.isfinite(acceptance_threshold) or acceptance_threshold < 0.0:
        raise ValueError("acceptance_threshold must be a non-negative finite number")
    left = _normalized_distribution(draft, "draft")
    right = _normalized_distribution(target, "target")
    if left.shape != right.shape:
        raise ValueError("draft and target distributions must have the same shape")

    distributions_equal = bool(np.array_equal(left, right))
    if distributions_equal:
        return PositionDecision(
            position=position,
            accepted=True,
            divergence=0.0,
            distributions_equal=True,
            basis="distributions_equal",
        )

    divergence = float(0.5 * np.sum(np.abs(left - right)))
    accepted = bool(divergence <= acceptance_threshold)
    return PositionDecision(
        position=position,
        accepted=accepted,
        divergence=divergence,
        distributions_equal=False,
        basis=(
            "divergence_within_threshold"
            if accepted
            else "divergence_exceeds_threshold"
        ),
    )


def verify_batch(
    draft_distributions: list[Iterable[float]],
    target_distributions: list[Iterable[float]],
    acceptance_threshold: float,
) -> list[PositionDecision]:
    if len(draft_distributions) != len(target_distributions):
        raise ValueError("draft and target batches must contain the same number of positions")
    decisions: list[PositionDecision] = []
    for offset, (draft, target) in enumerate(zip(draft_distributions, target_distributions)):
        decisions.append(
            compare_position(
                draft,
                target,
                acceptance_threshold=acceptance_threshold,
                position=offset,
            )
        )
    return decisions


def first_rejection(decisions: list[PositionDecision]) -> int | None:
    for decision in decisions:
        if not decision.accepted:
            return decision.position
    return None


def verify_manual_acceptance(acceptance_threshold: float = 0.08) -> dict[str, object]:
    """Check known exact/near/far positions without a whole-batch offset.

    Position 1 and 3 are exactly equal and must be accepted even though
    position 2 is a deliberate rejection.  This catches both an index shift
    and accidental rejection of equal distributions.
    """

    draft = [
        [0.50, 0.30, 0.20],
        [0.40, 0.40, 0.20],
        [0.70, 0.10, 0.20],
        [0.25, 0.25, 0.50],
        [0.60, 0.25, 0.15],
    ]
    target = [
        [0.50, 0.32, 0.18],  # near: TV = 0.02, accepted
        [0.40, 0.40, 0.20],  # exact: accepted
        [0.10, 0.70, 0.20],  # far: rejected
        [0.25, 0.25, 0.50],  # exact: accepted
        [0.50, 0.25, 0.25],  # near: TV = 0.10, rejected by 0.08
    ]
    expected_accepted = [True, True, False, True, False]
    expected_exact_positions = [1, 3]

    decisions = verify_batch(draft, target, acceptance_threshold)
    actual_accepted = [decision.accepted for decision in decisions]
    exact_positions = [
        decision.position for decision in decisions if decision.distributions_equal
    ]
    rejection = first_rejection(decisions)
    passed = bool(
        actual_accepted == expected_accepted
        and exact_positions == expected_exact_positions
        and rejection == 2
        and all(
            decision.accepted
            for decision in decisions
            if decision.distributions_equal
        )
    )
    return {
        "passed": passed,
        "acceptance_threshold": acceptance_threshold,
        "expected_accepted": expected_accepted,
        "actual_accepted": actual_accepted,
        "expected_exact_positions": expected_exact_positions,
        "actual_exact_positions": exact_positions,
        "first_rejection_position": rejection,
        "decisions": [decision.to_dict() for decision in decisions],
    }

