from __future__ import annotations

from typing import Mapping

import numpy as np

from .models import Entry


TITLE_BASE_WEIGHT = 0.50
SKILL_BASE_WEIGHT = 0.50
TYPE_FUSION_WEIGHT = 0.20
NEUTRAL_COMPONENT_SIMILARITY = 0.50
NEUTRAL_TYPE_WEIGHT = 0.50
SIMILARITY_EPSILON = 1e-12


def clamp_unit(value: float) -> float:
    return max(0.0, min(1.0, float(value)))


def jaccard(left: frozenset[str], right: frozenset[str]) -> float:
    union = left | right
    if not union:
        return 0.0
    return len(left & right) / len(union)


def jaccard_or_neutral(left: frozenset[str], right: frozenset[str]) -> float:
    if not left or not right:
        return NEUTRAL_COMPONENT_SIMILARITY
    return jaccard(left, right)


def normalize_type_weights(
    raw_weights: Mapping[str, object],
) -> tuple[dict[str, float], dict[str, float]]:
    """Normalize query type weights to [0, 1].

    Non-negative weights are preserved when their maximum is at most one. A
    larger maximum is divided out so relative intent still works for
    human-friendly integer weights.
    """
    converted: dict[str, float] = {}
    for key, value in raw_weights.items():
        converted[str(key)] = max(0.0, float(value))
    maximum = max(converted.values(), default=0.0)
    if maximum > 1.0:
        normalized = {key: value / maximum for key, value in converted.items()}
    else:
        normalized = dict(converted)
    return dict(converted), normalized


def component_scores(
    left: Entry,
    right: Entry,
    type_weights: Mapping[str, float],
) -> dict[str, float]:
    title_score = jaccard_or_neutral(
        left.title_fragment_set, right.title_fragment_set
    )
    skill_score = jaccard_or_neutral(
        left.skill_family_set, right.skill_family_set
    )
    base_score = (
        TITLE_BASE_WEIGHT * title_score + SKILL_BASE_WEIGHT * skill_score
    )

    shared_types = sorted(left.outcome_type_set & right.outcome_type_set)
    if shared_types:
        shared_type_weights = [
            clamp_unit(type_weights.get(outcome_type, NEUTRAL_TYPE_WEIGHT))
            for outcome_type in shared_types
        ]
        type_score = sum(shared_type_weights) / len(shared_type_weights)
    else:
        type_score = NEUTRAL_TYPE_WEIGHT

    similarity = (
        (1.0 - TYPE_FUSION_WEIGHT) * base_score
        + TYPE_FUSION_WEIGHT * type_score
    )
    return {
        "title_jaccard": title_score,
        "skill_jaccard": skill_score,
        "base_similarity": base_score,
        "shared_type_weight": type_score,
        "similarity": similarity,
    }


def similarity_matrix(
    entries: list[Entry],
    type_weights: Mapping[str, float],
) -> np.ndarray:
    count = len(entries)
    matrix = np.zeros((count, count), dtype=np.float64)
    for row in range(count):
        matrix[row, row] = 1.0
        for column in range(row + 1, count):
            score = component_scores(entries[row], entries[column], type_weights)[
                "similarity"
            ]
            matrix[row, column] = score
            matrix[column, row] = score
    return matrix


def pair_detail(
    left: Entry,
    right: Entry,
    type_weights: Mapping[str, float],
    matrix: np.ndarray,
    left_index: int,
    right_index: int,
) -> dict[str, object]:
    scores = component_scores(left, right, type_weights)
    scores["similarity"] = float(matrix[left_index, right_index])
    return {
        "left_id": left.entry_id,
        "right_id": right.entry_id,
        **scores,
    }
