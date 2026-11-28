"""Propagation-order, path and source-candidate inference inside a cluster."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .models import Event, MARKER_TYPES, Topology


MAX_GATEWAY_HOPS = 2
AMBIGUITY_TIME_DELTA = 8.0
AMBIGUITY_SCORE_DELTA = 0.08


def _descendants(roots: list[int], children: dict[int, list[int]]) -> dict[int, int]:
    counts: dict[int, int] = {}

    def walk(index: int) -> int:
        total = 0
        for child in children.get(index, []):
            total += 1 + walk(child)
        counts[index] = total
        return total

    for root in roots:
        walk(root)
    return counts


def _reachable_other_events(index: int, events: list[Event], topology: Topology) -> int:
    source = events[index]
    count = 0
    for other_index, other in enumerate(events):
        if other_index == index:
            continue
        hops = topology.gateway_distance(source.node_id, other.node_id)
        if hops is not None and hops <= MAX_GATEWAY_HOPS:
            count += 1
    return count


def build_propagation(
    members: Iterable[Event],
    topology: Topology,
    *,
    time_gap: float | None = None,
) -> dict[str, Any]:
    events = sorted(list(members), key=lambda event: event.canonical_key)
    if not events:
        return {
            "order": [],
            "edges": [],
            "roots": [],
            "paths": [],
            "source_candidates": [],
            "ambiguous_source": False,
            "markers": [],
        }

    gap = max(10.0, 0.75 * topology.window_width) if time_gap is None else time_gap
    parents: dict[int, int | None] = {index: None for index in range(len(events))}
    parent_basis: dict[int, dict[str, Any]] = {}

    for right_index, right in enumerate(events):
        candidates: list[tuple[tuple[float, ...], int, float, float]] = []
        for left_index in range(right_index):
            left = events[left_index]
            delta = right.event_time - left.event_time
            if delta < 0 or delta > gap:
                continue
            hops = topology.gateway_distance(left.node_id, right.node_id)
            if hops is None or hops > MAX_GATEWAY_HOPS:
                continue
            candidates.append(
                (
                    (float(hops), delta, left.event_time, left.arrival_seq, left.event_id),
                    left_index,
                    hops,
                    delta,
                )
            )
        if not candidates:
            continue
        _, left_index, hops, delta = min(candidates, key=lambda item: item[0])
        parents[right_index] = left_index
        parent_basis[right_index] = {
            "gateway_hops": hops,
            "time_delta": round(delta, 6),
            "basis": "nearest earlier event reachable within gateway adjacency",
        }

    children: dict[int, list[int]] = defaultdict(list)
    for child, parent in parents.items():
        if parent is not None:
            children[parent].append(child)
    for key in children:
        children[key].sort(key=lambda index: events[index].canonical_key)

    roots = [index for index, parent in parents.items() if parent is None]
    roots.sort(key=lambda index: events[index].canonical_key)
    descendant_counts = _descendants(roots, children)

    start_time = events[0].event_time
    span = max(events[-1].event_time - start_time, 1e-9)
    gateway_branches: dict[str, list[int]] = defaultdict(list)
    for index, event in enumerate(events):
        gateway_branches[topology.gateway_of(event.node_id) or event.node_id].append(index)
    branch_earliest = {
        gateway: min(indices, key=lambda index: events[index].canonical_key)
        for gateway, indices in gateway_branches.items()
    }
    candidate_indices = sorted(
        set(roots) | set(branch_earliest.values()),
        key=lambda index: events[index].canonical_key,
    )
    candidates_payload: list[dict[str, Any]] = []
    for candidate_index in candidate_indices:
        event = events[candidate_index]
        root = candidate_index in roots
        gateway = topology.gateway_of(event.node_id) or event.node_id
        branch_size = len(gateway_branches[gateway])
        coverage_count = max(descendant_counts.get(candidate_index, 0), branch_size - 1)
        earliness = 1.0 - (event.event_time - start_time) / span
        coverage = coverage_count / max(len(events) - 1, 1)
        reachability_count = _reachable_other_events(candidate_index, events, topology)
        reachability = reachability_count / max(len(events) - 1, 1)
        score = 0.45 * earliness + 0.35 * coverage + 0.20 * reachability
        candidates_payload.append(
            {
                "node_id": event.node_id,
                "event_id": event.event_id,
                "gateway_id": gateway,
                "candidate_type": "root" if root else "gateway_branch",
                "event_time": round(event.event_time, 6),
                "arrival_seq": event.arrival_seq,
                "score": round(score, 6),
                "earliness_component": round(earliness, 6),
                "coverage_component": round(coverage, 6),
                "gateway_reachability_component": round(reachability, 6),
                "descendant_count": descendant_counts.get(candidate_index, 0),
                "branch_event_count": branch_size,
                "basis": [
                    f"earliest relative position {earliness:.3f}",
                    (
                        f"root candidate covers {descendant_counts.get(candidate_index, 0)} later events"
                        if root
                        else f"earliest event on gateway branch {gateway} with {branch_size} events"
                    ),
                    f"{reachability_count} peers within {MAX_GATEWAY_HOPS} gateway hops",
                ],
            }
        )
    candidates_payload.sort(
        key=lambda item: (
            -item["score"],
            item["event_time"],
            item["arrival_seq"],
            item["event_id"],
        )
    )
    for rank, item in enumerate(candidates_payload, start=1):
        item["rank"] = rank

    ambiguous = False
    ambiguity_reason = ""
    if len(candidates_payload) > 1:
        first, second = candidates_payload[0], candidates_payload[1]
        time_gap_between = abs(first["event_time"] - second["event_time"])
        score_gap = abs(first["score"] - second["score"])
        if time_gap_between <= AMBIGUITY_TIME_DELTA or score_gap <= AMBIGUITY_SCORE_DELTA:
            ambiguous = True
            ambiguity_reason = (
                "multiple near-simultaneous gateway/source candidates; "
                f"time gap={time_gap_between:.3f}s, score gap={score_gap:.3f}; "
                "candidates are ranked but the topology and timestamps do not force a unique source"
            )
    if ambiguous:
        for item in candidates_payload:
            item["ambiguous"] = True
        candidates_payload[0]["ambiguity_reason"] = ambiguity_reason

    edges = []
    for child, parent in sorted(parents.items()):
        if parent is None:
            continue
        left = events[parent]
        right = events[child]
        basis = parent_basis[child]
        edges.append(
            {
                "source_event_id": left.event_id,
                "target_event_id": right.event_id,
                "source_node_id": left.node_id,
                "target_node_id": right.node_id,
                "time_delta": basis["time_delta"],
                "gateway_hops": basis["gateway_hops"],
                "basis": basis["basis"],
            }
        )

    paths: list[dict[str, Any]] = []

    def emit_paths(node: int, ancestors: list[int]) -> None:
        node_children = children.get(node, [])
        if not node_children:
            chain = ancestors + [node]
            steps = []
            for left_index, right_index in zip(chain, chain[1:]):
                steps.append(
                    {
                        "from_event_id": events[left_index].event_id,
                        "to_event_id": events[right_index].event_id,
                        "gateway_hops": topology.gateway_distance(
                            events[left_index].node_id,
                            events[right_index].node_id,
                        ),
                        "time_delta": round(
                            events[right_index].event_time - events[left_index].event_time, 6
                        ),
                    }
                )
            paths.append(
                {
                    "path_id": f"PATH-{len(paths) + 1:03d}",
                    "root_event_id": events[chain[0]].event_id,
                    "root_node_id": events[chain[0]].node_id,
                    "event_ids": [events[index].event_id for index in chain],
                    "node_ids": [events[index].node_id for index in chain],
                    "start_time": round(events[chain[0]].event_time, 6),
                    "end_time": round(events[chain[-1]].event_time, 6),
                    "steps": steps,
                }
            )
            return
        for child in node_children:
            emit_paths(child, ancestors + [node])

    for root in roots:
        emit_paths(root, [])

    markers = []
    for event in events:
        marker_kind = MARKER_TYPES.get(event.event_type)
        if marker_kind:
            markers.append(
                {
                    "kind": marker_kind,
                    "event_id": event.event_id,
                    "event_time": round(event.event_time, 6),
                    "node_id": event.node_id,
                }
            )

    order = []
    for index, event in enumerate(events):
        parent = parents[index]
        order.append(
            {
                "event_id": event.event_id,
                "node_id": event.node_id,
                "event_type": event.event_type,
                "event_time": round(event.event_time, 6),
                "arrival_seq": event.arrival_seq,
                "parent_event_id": None if parent is None else events[parent].event_id,
            }
        )

    return {
        "order": order,
        "edges": edges,
        "roots": [
            {
                "event_id": events[root].event_id,
                "node_id": events[root].node_id,
                "event_time": round(events[root].event_time, 6),
            }
            for root in roots
        ],
        "paths": paths,
        "source_candidates": candidates_payload,
        "ambiguous_source": ambiguous,
        "ambiguity_reason": ambiguity_reason,
        "markers": markers,
        "parameters": {
            "time_gap_seconds": gap,
            "max_gateway_hops": MAX_GATEWAY_HOPS,
            "ambiguity_time_delta_seconds": AMBIGUITY_TIME_DELTA,
            "ambiguity_score_delta": AMBIGUITY_SCORE_DELTA,
        },
    }


def verify_propagation(
    propagation: dict[str, Any],
    members: Iterable[Event],
    topology: Topology,
) -> list[dict[str, Any]]:
    events = sorted(list(members), key=lambda event: event.canonical_key)
    findings: list[dict[str, Any]] = []
    member_ids = {event.event_id for event in events}
    roots = {root["event_id"] for root in propagation.get("roots", [])}
    target_ids = [edge["target_event_id"] for edge in propagation.get("edges", [])]
    if set(target_ids) != member_ids - roots or len(target_ids) != len(set(target_ids)):
        findings.append(
            {
                "code": "propagation_forest_coverage",
                "detail": "each non-root event must have exactly one incoming propagation edge",
            }
        )
    ordered = {event.event_id: event for event in events}
    for edge in propagation.get("edges", []):
        source = ordered.get(edge["source_event_id"])
        target = ordered.get(edge["target_event_id"])
        if source is None or target is None:
            findings.append(
                {
                    "code": "propagation_edge_unknown_event",
                    "edge": edge,
                    "detail": "propagation edge references an event outside the cluster",
                }
            )
            continue
        if target.event_time < source.event_time:
            findings.append(
                {
                    "code": "propagation_time_order",
                    "event_ids": [source.event_id, target.event_id],
                    "detail": "propagation edge goes backwards in event time",
                }
            )
        hops = topology.gateway_distance(source.node_id, target.node_id)
        if hops is None or hops > MAX_GATEWAY_HOPS:
            findings.append(
                {
                    "code": "propagation_gateway_break",
                    "event_ids": [source.event_id, target.event_id],
                    "detail": f"event pair is not within {MAX_GATEWAY_HOPS} gateway hops",
                }
            )
    for path in propagation.get("paths", []):
        path_events = [ordered.get(event_id) for event_id in path["event_ids"]]
        if any(event is None for event in path_events):
            findings.append(
                {
                    "code": "propagation_path_unknown_event",
                    "path_id": path.get("path_id"),
                    "detail": "path references an unknown event",
                }
            )
            continue
        times = [event.event_time for event in path_events if event is not None]
        if times != sorted(times):
            findings.append(
                {
                    "code": "propagation_path_order",
                    "path_id": path.get("path_id"),
                    "detail": "path events are not ordered by event time",
                }
            )
    return findings
