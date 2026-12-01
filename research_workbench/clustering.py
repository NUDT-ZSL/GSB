from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence

import numpy as np

from .similarity import SIMILARITY_EPSILON


@dataclass(frozen=True)
class MergeRecord:
    iteration: int
    left_cluster_id: str
    right_cluster_id: str
    merged_cluster_id: str
    left_members: tuple[str, ...]
    right_members: tuple[str, ...]
    merged_members: tuple[str, ...]
    complete_linkage_similarity: float
    runner_up_similarity: float | None
    tied_pair_count: int
    tie_break_applied: bool
    tie_break_rule: str
    tied_candidates: tuple[
        tuple[tuple[str, ...], tuple[str, ...], float], ...
    ]


@dataclass(frozen=True)
class Dendrogram:
    entry_ids: tuple[str, ...]
    merges: tuple[MergeRecord, ...]


@dataclass(frozen=True)
class ThresholdCut:
    clusters: tuple[tuple[str, ...], ...]
    executed_merge_count: int
    next_merge: MergeRecord | None
    min_intercluster_similarity: float | None


TIE_BREAK_RULE = (
    "降序比较完全连接相似度；相似度差在 1e-12 内视为并列，"
    "并列时按两簇最小条目标识的字典序比较，再按完整成员元组比较。"
)


def _pair_complete_linkage(
    left: Iterable[str],
    right: Iterable[str],
    index_by_id: dict[str, int],
    matrix: np.ndarray,
) -> float:
    return min(
        float(matrix[index_by_id[left_id], index_by_id[right_id]])
        for left_id in left
        for right_id in right
    )


def _cluster_pair_key(
    left: tuple[str, ...], right: tuple[str, ...]
) -> tuple[tuple[str, ...], tuple[str, ...]]:
    return tuple(sorted((left, right)))


def build_dendrogram(
    entry_ids: Sequence[str],
    matrix: np.ndarray,
) -> Dendrogram:
    """Build a deterministic complete-linkage dendrogram.

    The complete linkage between two clusters is the minimum pairwise entry
    similarity. At each merge, highest linkage wins; exact ties are broken by
    the lexicographic member tuples, so the complete merge history is stable.
    """
    ordered_ids = tuple(sorted(entry_ids))
    index_by_id = {entry_id: index for index, entry_id in enumerate(entry_ids)}
    active: dict[str, tuple[str, ...]] = {
        f"C{position:04d}": (entry_id,)
        for position, entry_id in enumerate(ordered_ids, start=1)
    }
    merges: list[MergeRecord] = []
    next_cluster_number = len(active) + 1

    for iteration in range(1, max(1, len(ordered_ids))):
        if len(active) <= 1:
            break
        cluster_ids = sorted(active, key=lambda cid: active[cid])
        candidates: list[tuple[float, tuple[str, ...], tuple[str, ...], str, str]] = []
        for left_pos, left_id in enumerate(cluster_ids):
            left_members = active[left_id]
            for right_id in cluster_ids[left_pos + 1 :]:
                right_members = active[right_id]
                pair_key = _cluster_pair_key(left_members, right_members)
                similarity = _pair_complete_linkage(
                    left_members, right_members, index_by_id, matrix
                )
                candidates.append(
                    (similarity, pair_key[0], pair_key[1], left_id, right_id)
                )

        highest = max(candidate[0] for candidate in candidates)
        tied = [
            candidate
            for candidate in candidates
            if abs(candidate[0] - highest) <= SIMILARITY_EPSILON
        ]
        tied.sort(key=lambda candidate: (candidate[1], candidate[2], candidate[3], candidate[4]))
        chosen = tied[0]
        other_candidates = [
            candidate
            for candidate in candidates
            if candidate[3] != chosen[3] or candidate[4] != chosen[4]
        ]
        runner_up = max(
            (candidate[0] for candidate in other_candidates), default=None
        )

        left_cluster_id, right_cluster_id = sorted(
            (chosen[3], chosen[4]), key=lambda cid: active[cid]
        )
        left_members = active[left_cluster_id]
        right_members = active[right_cluster_id]
        merged_members = tuple(sorted(left_members + right_members))
        merged_cluster_id = f"C{next_cluster_number:04d}"
        next_cluster_number += 1

        merges.append(
            MergeRecord(
                iteration=iteration,
                left_cluster_id=left_cluster_id,
                right_cluster_id=right_cluster_id,
                merged_cluster_id=merged_cluster_id,
                left_members=left_members,
                right_members=right_members,
                merged_members=merged_members,
                complete_linkage_similarity=highest,
                runner_up_similarity=runner_up,
                tied_pair_count=len(tied),
                tie_break_applied=len(tied) > 1,
                tie_break_rule=TIE_BREAK_RULE,
                tied_candidates=tuple(
                    (candidate[1], candidate[2], candidate[0])
                    for candidate in tied
                ),
            )
        )
        del active[left_cluster_id]
        del active[right_cluster_id]
        active[merged_cluster_id] = merged_members

    return Dendrogram(entry_ids=ordered_ids, merges=tuple(merges))


def cut_at_threshold(
    dendrogram: Dendrogram,
    matrix: np.ndarray,
    threshold: float,
) -> ThresholdCut:
    clusters: dict[str, tuple[str, ...]] = {
        f"S{position:04d}": (entry_id,)
        for position, entry_id in enumerate(dendrogram.entry_ids, start=1)
    }
    executed = 0
    for merge in dendrogram.merges:
        if merge.complete_linkage_similarity + SIMILARITY_EPSILON < threshold:
            break
        left_ids = [
            cluster_id
            for cluster_id, members in clusters.items()
            if merge.left_members[0] in members
        ]
        right_ids = [
            cluster_id
            for cluster_id, members in clusters.items()
            if merge.right_members[0] in members
        ]
        if not left_ids or not right_ids:
            raise RuntimeError("dendrogram replay lost cluster membership")
        left_id, right_id = left_ids[0], right_ids[0]
        members = tuple(sorted(clusters.pop(left_id) + clusters.pop(right_id)))
        clusters[f"R{executed + 1:04d}"] = members
        executed += 1

    ordered_clusters = tuple(sorted(clusters.values()))
    index_by_id = {
        entry_id: index for index, entry_id in enumerate(dendrogram.entry_ids)
    }
    if len(ordered_clusters) <= 1:
        minimum = None
    else:
        minimum = min(
            _pair_complete_linkage(left, right, index_by_id, matrix)
            for position, left in enumerate(ordered_clusters)
            for right in ordered_clusters[position + 1 :]
        )
    next_merge = (
        dendrogram.merges[executed] if executed < len(dendrogram.merges) else None
    )
    return ThresholdCut(
        clusters=ordered_clusters,
        executed_merge_count=executed,
        next_merge=next_merge,
        min_intercluster_similarity=minimum,
    )


def scan_thresholds(
    dendrogram: Dendrogram,
    matrix: np.ndarray,
    thresholds: Sequence[float],
) -> dict[str, object]:
    observations: list[dict[str, object]] = []
    for threshold in thresholds:
        cut = cut_at_threshold(dendrogram, matrix, threshold)
        observations.append(
            {
                "threshold": float(threshold),
                "cluster_count": len(cut.clusters),
                "min_intercluster_similarity": cut.min_intercluster_similarity,
            }
        )

    grouped: dict[int, list[dict[str, object]]] = {}
    for observation in observations:
        grouped.setdefault(int(observation["cluster_count"]), []).append(observation)

    candidates: list[dict[str, object]] = []
    for cluster_count in sorted(grouped, reverse=True):
        records = grouped[cluster_count]
        observed_minimums = [
            record["min_intercluster_similarity"]
            for record in records
            if record["min_intercluster_similarity"] is not None
        ]
        candidates.append(
            {
                "cluster_count": cluster_count,
                "min_intercluster_similarity": (
                    min(observed_minimums) if observed_minimums else None
                ),
                "observed_min_intercluster_similarities": sorted(
                    set(observed_minimums)
                ),
                "threshold_min": min(float(record["threshold"]) for record in records),
                "threshold_max": max(float(record["threshold"]) for record in records),
                "thresholds": [float(record["threshold"]) for record in records],
            }
        )
    return {
        "observations": observations,
        "candidate_cluster_counts": candidates,
        "multiple_cluster_counts_observed": len(candidates) > 1,
    }
