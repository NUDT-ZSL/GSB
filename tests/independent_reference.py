"""Independent, dependency-free recomputation used by the acceptance tests.

This intentionally does not import the workbench similarity or clustering
modules. It consumes only the documented normalized fields in the output JSON.
"""

from __future__ import annotations

from typing import Any


NEUTRAL_COMPONENT = 0.5
NEUTRAL_TYPE = 0.5
EPSILON = 1e-12


def _jaccard(left: set[str], right: set[str]) -> float:
    union = left | right
    return len(left & right) / len(union) if union else 0.0


def _component(left: set[str], right: set[str]) -> float:
    if not left or not right:
        return NEUTRAL_COMPONENT
    return _jaccard(left, right)


def pair_similarity(
    left: dict[str, Any],
    right: dict[str, Any],
    type_weights: dict[str, float],
    parameters: dict[str, Any],
) -> float:
    formula = parameters["similarity_formula"]
    title_score = _component(
        set(left["normalized_title_fragments"]),
        set(right["normalized_title_fragments"]),
    )
    skill_score = _component(
        set(left["skill_family_ids"]), set(right["skill_family_ids"])
    )
    base = (
        formula["title_base_weight"] * title_score
        + formula["skill_base_weight"] * skill_score
    )
    shared_types = set(left["outcome_types"]) & set(right["outcome_types"])
    if shared_types:
        type_score = sum(
            min(1.0, max(0.0, type_weights.get(item, NEUTRAL_TYPE)))
            for item in shared_types
        ) / len(shared_types)
    else:
        type_score = NEUTRAL_TYPE
    return (
        (1.0 - formula["type_fusion_weight"]) * base
        + formula["type_fusion_weight"] * type_score
    )


def similarity_matrix(
    entries: list[dict[str, Any]],
    type_weights: dict[str, float],
    parameters: dict[str, Any],
) -> dict[tuple[str, str], float]:
    matrix: dict[tuple[str, str], float] = {}
    for left in entries:
        for right in entries:
            matrix[(left["id"], right["id"])] = pair_similarity(
                left, right, type_weights, parameters
            )
    return matrix


def complete_linkage(
    left: frozenset[str],
    right: frozenset[str],
    matrix: dict[tuple[str, str], float],
) -> float:
    return min(matrix[(left_id, right_id)] for left_id in left for right_id in right)


def cluster_at_threshold(
    entries: list[dict[str, Any]],
    matrix: dict[tuple[str, str], float],
    threshold: float,
) -> list[frozenset[str]]:
    active = [frozenset((entry["id"],)) for entry in entries]
    while len(active) > 1:
        candidates: list[
            tuple[float, tuple[str, ...], tuple[str, ...], int, int]
        ] = []
        for left_index, left in enumerate(active):
            for right_index in range(left_index + 1, len(active)):
                right = active[right_index]
                pair_key = tuple(
                    sorted((tuple(sorted(left)), tuple(sorted(right))))
                )
                candidates.append(
                    (
                        complete_linkage(left, right, matrix),
                        pair_key[0],
                        pair_key[1],
                        left_index,
                        right_index,
                    )
                )
        highest = max(candidate[0] for candidate in candidates)
        if highest + EPSILON < threshold:
            break
        tied = [
            candidate
            for candidate in candidates
            if abs(candidate[0] - highest) <= EPSILON
        ]
        tied.sort(key=lambda candidate: (candidate[1], candidate[2]))
        _, _, _, left_index, right_index = tied[0]
        merged = active[left_index] | active[right_index]
        active.pop(max(left_index, right_index))
        active.pop(min(left_index, right_index))
        active.append(merged)
    return sorted((frozenset(cluster) for cluster in active), key=lambda item: tuple(item))


def select_representative(
    cluster: frozenset[str],
    entries_by_id: dict[str, dict[str, Any]],
    matrix: dict[tuple[str, str], float],
    query_skills: set[str],
    query_types: set[str],
    weights: dict[str, float],
) -> str:
    scores: dict[str, tuple[float, float, float, float]] = {}
    for entry_id in cluster:
        entry = entries_by_id[entry_id]
        skill_coverage = (
            len(set(entry["skill_family_ids"]) & query_skills) / len(query_skills)
            if query_skills
            else 0.0
        )
        type_coverage = (
            len(set(entry["outcome_types"]) & query_types) / len(query_types)
            if query_types
            else 0.0
        )
        others = [other_id for other_id in cluster if other_id != entry_id]
        average = (
            sum(matrix[(entry_id, other_id)] for other_id in others) / len(others)
            if others
            else 1.0
        )
        combined = (
            weights["skill_coverage"] * skill_coverage
            + weights["outcome_type_coverage"] * type_coverage
            + weights["cluster_average_similarity"] * average
        )
        scores[entry_id] = (skill_coverage, type_coverage, average, combined)
    return min(cluster, key=lambda entry_id: (-scores[entry_id][3], entry_id))


def coverage_gap_entry_ids(
    cluster: frozenset[str],
    entries_by_id: dict[str, dict[str, Any]],
    representative_id: str,
) -> list[str]:
    gaps: list[str] = []
    for entry_id in cluster:
        if entry_id == representative_id:
            continue
        family_ids = set(entries_by_id[entry_id]["skill_family_ids"])
        other_union: set[str] = set()
        for other_id in cluster:
            if other_id != entry_id:
                other_union |= set(entries_by_id[other_id]["skill_family_ids"])
        if family_ids - other_union:
            gaps.append(entry_id)
    return sorted(gaps)
