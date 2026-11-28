"""Time-window assignment and agglomerative event clustering."""

from __future__ import annotations

import math
from collections import defaultdict
from dataclasses import dataclass
from typing import Iterable

import numpy as np

from .models import Event, Topology, WindowSeed


TOPO_WEIGHT = 0.50
TYPE_WEIGHT = 0.30
VALUE_WEIGHT = 0.10
TOPO_NORMALIZATION_CAP = 6.0


def window_index(event_time: float, width: float) -> int:
    if width <= 0:
        raise ValueError("window width must be positive")
    return int(math.floor(event_time / width))


def value_relative_difference(left: float, right: float) -> float:
    denominator = max(abs(left), abs(right), 1e-9)
    return min(1.0, abs(left - right) / denominator)


@dataclass(frozen=True)
class DistanceTerms:
    topology_hops: float | None
    topology_term: float
    type_term: float
    value_term: float
    total: float
    same_type: bool
    value_relative_difference: float


def distance_terms(left: Event, right: Event, topology: Topology) -> DistanceTerms:
    hops = topology.distance(left.node_id, right.node_id)
    if hops is None:
        return DistanceTerms(
            topology_hops=None,
            topology_term=math.inf,
            type_term=math.inf,
            value_term=math.inf,
            total=math.inf,
            same_type=left.event_type == right.event_type,
            value_relative_difference=value_relative_difference(left.value, right.value),
        )
    topology_term = TOPO_WEIGHT * min(hops, TOPO_NORMALIZATION_CAP) / TOPO_NORMALIZATION_CAP
    same_type = left.event_type == right.event_type
    type_term = 0.0 if same_type else TYPE_WEIGHT
    relative = value_relative_difference(left.value, right.value)
    value_term = VALUE_WEIGHT * relative
    total = topology_term + type_term + value_term
    return DistanceTerms(
        topology_hops=hops,
        topology_term=topology_term,
        type_term=type_term,
        value_term=value_term,
        total=total,
        same_type=same_type,
        value_relative_difference=relative,
    )


def event_distance(left: Event, right: Event, topology: Topology) -> float:
    return distance_terms(left, right, topology).total


def distance_matrix(events: list[Event], topology: Topology) -> np.ndarray:
    count = len(events)
    matrix = np.full((count, count), np.inf, dtype=float)
    np.fill_diagonal(matrix, 0.0)
    for left in range(count):
        for right in range(left + 1, count):
            terms = distance_terms(events[left], events[right], topology)
            matrix[left, right] = terms.total
            matrix[right, left] = terms.total
    return matrix


def _cluster_key(members: Iterable[int], events: list[Event]) -> tuple[float, int, str]:
    canonical = min(events[index].canonical_key for index in members)
    return canonical


def agglomerate_window(
    events: list[Event],
    topology: Topology,
    threshold: float,
    *,
    window: int,
) -> list[WindowSeed]:
    """Complete-linkage agglomeration.

    Complete linkage uses the maximum event-pair distance between two candidate
    clusters.  A merge is therefore impossible when any cross-cluster pair
    exceeds ``threshold``; this is the strict interpretation of "distance over
    the threshold must not be merged".
    """
    if not events:
        return []
    ordered = sorted(events, key=lambda event: event.canonical_key)
    matrix = distance_matrix(ordered, topology)
    active: list[list[int]] = [[index] for index in range(len(ordered))]
    active_keys: dict[tuple[int, ...], tuple[float, int, str]] = {
        (index,): ordered[index].canonical_key for index in range(len(ordered))
    }

    while len(active) > 1:
        best_pair: tuple[int, int] | None = None
        best_score = math.inf
        best_key: tuple[tuple[float, int, str], tuple[float, int, str]] | None = None
        for left_index in range(len(active)):
            for right_index in range(left_index + 1, len(active)):
                left_members = active[left_index]
                right_members = active[right_index]
                cross = matrix[np.ix_(left_members, right_members)]
                complete_distance = float(np.max(cross))
                if complete_distance > threshold + 1e-12:
                    continue
                left_key = active_keys[tuple(left_members)]
                right_key = active_keys[tuple(right_members)]
                key = tuple(sorted((left_key, right_key)))
                score = (complete_distance,) + key
                if best_pair is None or score < (best_score,) + best_key:
                    best_pair = (left_index, right_index)
                    best_score = complete_distance
                    best_key = (left_key, right_key)
        if best_pair is None:
            break
        left_index, right_index = best_pair
        merged = sorted(active[left_index] + active[right_index])
        active[left_index] = merged
        del active[right_index]
        active_keys.pop(tuple(sorted(merged)), None)
        active_keys[tuple(merged)] = _cluster_key(merged, ordered)

    seeds: list[WindowSeed] = []
    for ordinal, members in enumerate(sorted(active, key=lambda item: _cluster_key(item, ordered))):
        seeds.append(
            WindowSeed(
                window_index=window,
                provisional_id=f"W{window:04d}-P{ordinal:02d}",
                members=tuple(ordered[index] for index in members),
            )
        )
    return seeds


def seeds_by_window(
    events: list[Event],
    topology: Topology,
    window_width: float | None = None,
    threshold: float | None = None,
) -> dict[int, list[WindowSeed]]:
    width = topology.window_width if window_width is None else window_width
    limit = topology.similarity_threshold if threshold is None else threshold
    grouped: dict[int, list[Event]] = defaultdict(list)
    for event in sorted(events, key=lambda item: item.canonical_key):
        grouped[window_index(event.event_time, width)].append(event)
    return {
        index: agglomerate_window(items, topology, limit, window=index)
        for index, items in sorted(grouped.items())
    }


def batch_window_partition(
    events: list[Event],
    topology: Topology,
    window_width: float | None = None,
    threshold: float | None = None,
) -> dict[int, list[WindowSeed]]:
    return seeds_by_window(events, topology, window_width, threshold)
