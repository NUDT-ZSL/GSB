from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .model import IndexKey


@dataclass(frozen=True)
class Candidate:
    source_shard: str
    shard_priority: int
    key: IndexKey
    record: Mapping[str, Any]
    sequence: int

    @property
    def logical_time(self) -> int:
        return self.record["logical_time"]

    @property
    def tombstone(self) -> bool:
        return self.record["tombstone"]

    @property
    def version_vector(self) -> Mapping[str, int]:
        return self.record["version_vector"]


def _record_fingerprint(record: Mapping[str, Any]) -> str:
    return json.dumps(
        record, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    )


def candidate_sort_key(candidate: Candidate) -> tuple[Any, ...]:
    return (
        candidate.shard_priority,
        -candidate.logical_time,
        candidate.source_shard,
        _record_fingerprint(candidate.record),
    )


def candidate_view(candidate: Candidate) -> dict[str, Any]:
    return {
        "source_shard": candidate.source_shard,
        "shard_priority": candidate.shard_priority,
        "logical_time": candidate.logical_time,
        "version_vector": dict(candidate.version_vector),
        "tombstone": candidate.tombstone,
        "load_value": candidate.record["load_value"],
    }


def compare_vectors(
    left: Mapping[str, int], right: Mapping[str, int]
) -> str:
    """Return left_dominates, right_dominates, equal, or concurrent."""
    nodes = set(left) | set(right)
    left_ge = all(left.get(node, 0) >= right.get(node, 0) for node in nodes)
    right_ge = all(right.get(node, 0) >= left.get(node, 0) for node in nodes)
    left_gt = any(left.get(node, 0) > right.get(node, 0) for node in nodes)
    right_gt = any(right.get(node, 0) > left.get(node, 0) for node in nodes)
    if left_ge and left_gt:
        return "left_dominates"
    if right_ge and right_gt:
        return "right_dominates"
    return "equal" if left_ge and right_ge else "concurrent"


def _comparison_name(relation: str) -> str:
    return {
        "left_dominates": "left_dominates",
        "right_dominates": "right_dominates",
        "equal": "equal",
        "concurrent": "concurrent",
    }[relation]


def _pairwise_comparisons(
    candidates: list[Candidate]
) -> list[dict[str, Any]]:
    comparisons: list[dict[str, Any]] = []
    for left_index in range(len(candidates)):
        for right_index in range(left_index + 1, len(candidates)):
            left = candidates[left_index]
            right = candidates[right_index]
            comparisons.append(
                {
                    "left": {
                        "source_shard": left.source_shard,
                        "logical_time": left.logical_time,
                        "version_vector": dict(left.version_vector),
                    },
                    "right": {
                        "source_shard": right.source_shard,
                        "logical_time": right.logical_time,
                        "version_vector": dict(right.version_vector),
                    },
                    "relation": _comparison_name(
                        compare_vectors(left.version_vector, right.version_vector)
                    ),
                }
            )
    return comparisons


def _tombstone_reason(
    tombstone: Candidate,
    winner: Candidate,
    eliminated_reason: str | None,
    outcome: str,
) -> str:
    if tombstone == winner and outcome == "tombstone_filtered":
        return "winning tombstone suppresses the index key"
    if eliminated_reason is None:
        return "tombstone did not suppress the index key"
    return f"tombstone ineffective: {eliminated_reason}"


def resolve_group(
    candidates: Iterable[Candidate],
) -> dict[str, Any]:
    ordered = sorted(candidates, key=candidate_sort_key)
    if not ordered:
        raise ValueError("cannot resolve an empty candidate group")

    dominated_by: dict[int, list[Candidate]] = {index: [] for index in range(len(ordered))}
    for left_index, left in enumerate(ordered):
        for right_index, right in enumerate(ordered):
            if left_index == right_index:
                continue
            relation = compare_vectors(
                right.version_vector, left.version_vector
            )
            if relation == "left_dominates":
                dominated_by[left_index].append(right)

    maximal_indices = [
        index for index in range(len(ordered)) if not dominated_by[index]
    ]
    winner_index = min(maximal_indices, key=lambda index: candidate_sort_key(ordered[index]))
    winner = ordered[winner_index]
    outcome = "tombstone_filtered" if winner.tombstone else "visible"

    eliminated: list[dict[str, Any]] = []
    eliminated_details: dict[int, tuple[str, Candidate | None]] = {}
    for index, candidate in enumerate(ordered):
        if index == winner_index:
            continue
        dominators = dominated_by[index]
        if dominators:
            defeated_by = min(dominators, key=candidate_sort_key)
            if defeated_by.tombstone and not candidate.tombstone:
                reason = "superseded_by_tombstone_successor"
            elif candidate.tombstone and not defeated_by.tombstone:
                reason = "tombstone_ineffective_superseded_by_newer_live_version"
            elif candidate.tombstone:
                reason = "superseded_by_newer_tombstone"
            else:
                reason = "superseded_by_newer_version"
        else:
            defeated_by = None
            if candidate.tombstone:
                reason = "tombstone_ineffective_concurrent_resolution_lost"
            else:
                reason = "concurrent_conflict_lost"
        eliminated_details[index] = (reason, defeated_by)
        item = candidate_view(candidate)
        item["reason"] = reason
        if defeated_by is not None:
            item["defeated_by"] = {
                "source_shard": defeated_by.source_shard,
                "logical_time": defeated_by.logical_time,
                "version_vector": dict(defeated_by.version_vector),
            }
        eliminated.append(item)

    tombstones: list[dict[str, Any]] = []
    for index, candidate in enumerate(ordered):
        if not candidate.tombstone:
            continue
        eliminated_reason = eliminated_details.get(index, (None, None))[0]
        item = candidate_view(candidate)
        item["effective"] = candidate == winner and outcome == "tombstone_filtered"
        item["conclusion"] = _tombstone_reason(
            candidate, winner, eliminated_reason, outcome
        )
        tombstones.append(item)

    basis = "single_version"
    if len(ordered) > 1:
        concurrent_maxima = len(maximal_indices) > 1
        basis = (
            "concurrent_conflict_shard_priority_and_logical_time"
            if concurrent_maxima
            else "version_vector_successor"
        )

    return {
        "winner": winner,
        "outcome": outcome,
        "basis": basis,
        "ordered": ordered,
        "eliminated": eliminated,
        "eliminated_details": eliminated_details,
        "tombstones": tombstones,
        "comparisons": _pairwise_comparisons(ordered),
        "resolution": {
            "index_key": winner.key.as_dict(),
            "candidate_count": len(ordered),
            "winner": candidate_view(winner),
            "outcome": outcome,
            "basis": basis,
            "comparisons": _pairwise_comparisons(ordered),
            "eliminated": eliminated,
            "tombstones": tombstones,
        },
    }


def result_row(candidate: Candidate) -> dict[str, Any]:
    return {
        "index_key": candidate.key.as_dict(),
        "load_value": candidate.record["load_value"],
        "version_vector": dict(candidate.version_vector),
        "tombstone": False,
        "logical_time": candidate.logical_time,
        "source_shard": candidate.source_shard,
        "shard_priority": candidate.shard_priority,
    }
