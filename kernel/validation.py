"""Input and run verification with event/edge locators."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .models import EVENT_TYPES, Event, Topology
from .topology import validate_topology_structure


EXCLUSIVE_EVENT_PAIRS = {
    frozenset(("startup", "shutdown")),
}


def validate_input(
    events: Iterable[Event],
    topology: Topology,
    *,
    variant: str = "",
) -> dict[str, Any]:
    event_list = list(events)
    findings: list[dict[str, Any]] = []

    for item in validate_topology_structure(topology):
        findings.append(item)

    duplicate_event_ids = []
    seen_event_ids: set[str] = set()
    duplicate_arrivals = []
    seen_arrivals: set[int] = set()
    for event in event_list:
        if event.event_id in seen_event_ids:
            duplicate_event_ids.append(event.event_id)
        seen_event_ids.add(event.event_id)
        if event.arrival_seq in seen_arrivals:
            duplicate_arrivals.append(
                {"arrival_seq": event.arrival_seq, "event_id": event.event_id}
            )
        seen_arrivals.add(event.arrival_seq)
    if duplicate_event_ids:
        findings.append(
            {
                "code": "duplicate_event_id",
                "severity": "error",
                "event_ids": sorted(duplicate_event_ids),
                "detail": "event identifiers must be unique",
            }
        )
    if duplicate_arrivals:
        findings.append(
            {
                "code": "duplicate_arrival_seq",
                "severity": "error",
                "arrivals": duplicate_arrivals,
                "detail": "arrival_seq must uniquely identify the stream position",
            }
        )

    for event in event_list:
        node = topology.nodes.get(event.node_id)
        if node is None:
            findings.append(
                {
                    "code": "unknown_event_node",
                    "severity": "error",
                    "event_id": event.event_id,
                    "node_id": event.node_id,
                    "detail": f"event {event.event_id} references unknown topology node {event.node_id}",
                }
            )
            continue
        if event.node_kind and event.node_kind != node.kind:
            findings.append(
                {
                    "code": "event_node_kind_conflict",
                    "severity": "error",
                    "event_id": event.event_id,
                    "node_id": event.node_id,
                    "detail": f"event declares {event.node_kind!r}, topology declares {node.kind!r}",
                }
            )
        if event.lab_id and event.lab_id != node.lab_id:
            findings.append(
                {
                    "code": "event_lab_conflict",
                    "severity": "error",
                    "event_id": event.event_id,
                    "node_id": event.node_id,
                    "detail": f"event lab {event.lab_id} != topology lab {node.lab_id}",
                }
            )
        if node.kind == "instrument":
            if event.group_id and event.group_id != node.group_id:
                findings.append(
                    {
                        "code": "event_group_conflict",
                        "severity": "error",
                        "event_id": event.event_id,
                        "node_id": event.node_id,
                        "detail": f"event group {event.group_id} != topology group {node.group_id}",
                    }
                )
            for target, label in (
                (node.group_id, "group"),
                (node.gateway_id, "gateway"),
            ):
                if target and topology.distance(node.node_id, target) is None:
                    expected = topology.expected_edge(node.node_id, target)
                    findings.append(
                        {
                            "code": f"event_{label}_unreachable",
                            "severity": "error",
                            "event_id": event.event_id,
                            "node_id": node.node_id,
                            "edge": expected,
                            "detail": (
                                f"event {event.event_id} at {node.node_id} cannot reach "
                                f"declared {label} {target}; check edge {expected}"
                            ),
                        }
                    )
        if topology.distance(node.node_id, node.lab_id) is None:
            expected = topology.expected_edge(node.node_id, node.lab_id)
            findings.append(
                {
                    "code": "event_node_unreachable_from_lab",
                    "severity": "error",
                    "event_id": event.event_id,
                    "node_id": node.node_id,
                    "edge": expected,
                    "detail": (
                        f"event {event.event_id} node {node.node_id} has no topology path "
                        f"to declared lab {node.lab_id}; check edge {expected}"
                    ),
                }
            )
        if event.event_type not in EVENT_TYPES:
            findings.append(
                {
                    "code": "unknown_event_type",
                    "severity": "error",
                    "event_id": event.event_id,
                    "event_type": event.event_type,
                    "detail": f"event {event.event_id} has unknown event type {event.event_type!r}",
                }
            )

    by_node: dict[str, list[Event]] = defaultdict(list)
    for event in event_list:
        by_node[event.node_id].append(event)
    for node_id, node_events in sorted(by_node.items()):
        ordered = sorted(node_events, key=lambda item: item.canonical_key)
        for left_index, left in enumerate(ordered):
            for right in ordered[left_index + 1 :]:
                if right.event_time - left.event_time > 2.0:
                    break
                if frozenset((left.event_type, right.event_type)) in EXCLUSIVE_EVENT_PAIRS:
                    findings.append(
                        {
                            "code": "mutually_exclusive_event_types",
                            "severity": "error",
                            "node_id": node_id,
                            "event_ids": [left.event_id, right.event_id],
                            "event_types": [left.event_type, right.event_type],
                            "time_delta": round(right.event_time - left.event_time, 6),
                            "detail": (
                                f"events {left.event_id}/{right.event_id} on {node_id} "
                                f"conflict: {left.event_type} and {right.event_type} within 2 seconds"
                            ),
                        }
                    )

    variant_info = topology.raw.get("variant_info", {})
    removed_edge = variant_info.get("removed_edge")
    if removed_edge and removed_edge not in topology.edge_by_id:
        findings.append(
            {
                "code": "topology_edge_missing",
                "severity": "error",
                "edge": removed_edge,
                "detail": f"declared variant removed edge {removed_edge} is absent from topology",
            }
        )

    errors = [item for item in findings if item.get("severity") == "error"]
    return {
        "ok": not errors,
        "variant": variant or topology.raw.get("variant", ""),
        "checks": {
            "event_count": len(event_list),
            "topology_nodes": len(topology.nodes),
            "topology_edges": len(topology.edges),
            "event_types": sorted({event.event_type for event in event_list}),
        },
        "errors": errors,
        "findings": findings,
    }


def validate_plan_result(
    result: dict[str, Any],
    events: Iterable[Event],
    topology: Topology,
    coverage: dict[str, Any] | None = None,
) -> dict[str, Any]:
    event_list = list(events)
    event_ids = {event.event_id for event in event_list}
    findings: list[dict[str, Any]] = []
    mapped_ids = {
        event_id
        for cluster in result["clusters"]
        for event_id in cluster["member_event_ids"]
    }
    if mapped_ids != event_ids:
        findings.append(
            {
                "code": "cluster_mapping_coverage",
                "severity": "error",
                "missing_event_ids": sorted(event_ids - mapped_ids),
                "extra_event_ids": sorted(mapped_ids - event_ids),
                "detail": "clusters must cover every raw event exactly once",
            }
        )
    duplicated = []
    seen: dict[str, str] = {}
    for cluster in result["clusters"]:
        for event_id in cluster["member_event_ids"]:
            if event_id in seen:
                duplicated.append({"event_id": event_id, "cluster_ids": [seen[event_id], cluster["cluster_id"]]})
            seen[event_id] = cluster["cluster_id"]
    if duplicated:
        findings.append(
            {
                "code": "duplicate_cluster_membership",
                "severity": "error",
                "duplicates": duplicated,
                "detail": "an event may belong to only one cluster",
            }
        )
    if coverage is not None and not coverage.get("complete"):
        findings.append(
            {
                "code": "sqlite_mapping_incomplete",
                "severity": "error",
                "coverage": coverage,
                "detail": "SQLite mapping/traceback does not fully cover raw events",
            }
        )
    verification = result.get("verification", {})
    if not verification.get("aggregate_consistent", True):
        findings.append(
            {
                "code": "aggregate_recompute_mismatch",
                "severity": "error",
                "details": verification.get("aggregate_findings", []),
                "detail": "cluster aggregate fields do not match their raw members",
            }
        )
    if not verification.get("propagation_consistent", True):
        findings.append(
            {
                "code": "propagation_recompute_mismatch",
                "severity": "error",
                "details": verification.get("propagation_findings", []),
                "detail": "cluster propagation paths do not match member time/adjacency",
            }
        )
    consistency = result.get("incremental_consistency", {})
    if consistency.get("checked") and not consistency.get("matches_batch"):
        findings.append(
            {
                "code": "incremental_batch_mismatch",
                "severity": "error",
                "detail": "late-arrival incremental result differs from a full event-time batch rerun",
            }
        )
    for late in result.get("late_records", []):
        if not late.get("unaffected_clusters_unchanged", True):
            findings.append(
                {
                    "code": "late_recompute_changed_unaffected_window",
                    "severity": "error",
                    "event_id": late["event_id"],
                    "window_index": late["window_index"],
                    "unaffected_windows": late.get("unaffected_windows", []),
                    "detail": "late recomputation changed clusters outside the affected window",
                }
            )
    errors = [item for item in findings if item.get("severity") == "error"]
    return {
        "ok": not errors,
        "checks": {
            "raw_event_count": len(event_list),
            "mapped_event_count": len(mapped_ids),
            "cluster_count": len(result["clusters"]),
            "split_record_count": len(result.get("splits", [])),
            "late_event_count": len(result.get("late_records", [])),
            "compression_ratio": result.get("meta", {}).get("compression_ratio"),
        },
        "errors": errors,
        "findings": findings,
    }
