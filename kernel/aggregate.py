"""Cluster aggregation and timeline lane construction."""

from __future__ import annotations

import hashlib
import json
from collections import Counter, defaultdict
from typing import Any, Iterable

from .models import Event, MARKER_TYPES, Topology


def _event_gateway(event: Event, topology: Topology) -> str:
    gateway = topology.gateway_of(event.node_id)
    return gateway or event.node_id


def _canonical_members(members: Iterable[Event]) -> list[Event]:
    return sorted(list(members), key=lambda event: event.canonical_key)


def build_aggregate(
    members: Iterable[Event],
    topology: Topology,
    *,
    cluster_id: str = "",
    window_index: int = 0,
) -> dict[str, Any]:
    ordered = _canonical_members(members)
    if not ordered:
        raise ValueError("cannot aggregate an empty cluster")

    start = ordered[0]
    end = ordered[-1]
    instruments = sorted(
        {event.node_id for event in ordered if topology.node_kind(event.node_id) == "instrument"}
        or {event.node_id for event in ordered if event.node_kind == "instrument"}
    )
    gateways = sorted({_event_gateway(event, topology) for event in ordered})
    labs = sorted({event.lab_id for event in ordered})
    groups = sorted({event.group_id for event in ordered if event.group_id})

    type_sequence = [
        {
            "event_id": event.event_id,
            "event_type": event.event_type,
            "event_time": round(event.event_time, 6),
            "arrival_seq": event.arrival_seq,
            "node_id": event.node_id,
            "node_kind": topology.node_kind(event.node_id) or event.node_kind,
            "value": round(event.value, 6),
        }
        for event in ordered
    ]
    type_counts = dict(sorted(Counter(event.event_type for event in ordered).items()))

    peak_values: dict[str, dict[str, Any]] = {}
    for event_type in sorted(type_counts):
        candidates = [event for event in ordered if event.event_type == event_type]
        peak = min(candidates, key=lambda event: (-event.value, event.arrival_seq, event.event_id))
        peak_values[event_type] = {
            "value": round(peak.value, 6),
            "event_id": peak.event_id,
            "event_time": round(peak.event_time, 6),
        }

    lanes_by_key: dict[tuple[str, str, str], dict[str, Any]] = {}
    for event in ordered:
        gateway = _event_gateway(event, topology)
        component = topology.lane_component_label([gateway])
        key = (event.lab_id, event.group_id or "-", component)
        lane = lanes_by_key.setdefault(
            key,
            {
                "lab_id": event.lab_id,
                "group_id": event.group_id or "-",
                "gateway_component": component,
                "gateway_ids": set(),
                "event_ids": [],
            },
        )
        lane["gateway_ids"].add(gateway)
        lane["event_ids"].append(event.event_id)
    lanes = []
    for key in sorted(lanes_by_key):
        lane = lanes_by_key[key]
        lanes.append(
            {
                "lab_id": lane["lab_id"],
                "group_id": lane["group_id"],
                "gateway_component": lane["gateway_component"],
                "gateway_ids": sorted(lane["gateway_ids"]),
                "event_ids": sorted(lane["event_ids"]),
            }
        )

    markers = []
    for event in ordered:
        marker_kind = MARKER_TYPES.get(event.event_type)
        if not marker_kind:
            continue
        markers.append(
            {
                "kind": marker_kind,
                "event_id": event.event_id,
                "event_type": event.event_type,
                "event_time": round(event.event_time, 6),
                "arrival_seq": event.arrival_seq,
                "node_id": event.node_id,
            }
        )

    aggregate = {
        "cluster_id": cluster_id,
        "window_index": window_index,
        "start_time": round(start.event_time, 6),
        "end_time": round(end.event_time, 6),
        "span_seconds": round(end.event_time - start.event_time, 6),
        "start_event_id": start.event_id,
        "end_event_id": end.event_id,
        "member_count": len(ordered),
        "member_event_ids": [event.event_id for event in ordered],
        "arrival_seq_min": min(event.arrival_seq for event in ordered),
        "arrival_seq_max": max(event.arrival_seq for event in ordered),
        "instrument_ids": instruments,
        "gateway_ids": gateways,
        "lab_ids": labs,
        "group_ids": groups,
        "type_sequence": type_sequence,
        "type_counts": type_counts,
        "peak_values": peak_values,
        "lanes": lanes,
        "markers": markers,
    }
    return aggregate


def aggregate_essentials(aggregate: dict[str, Any]) -> dict[str, Any]:
    """Fields that must stay byte-for-byte stable when a window is unaffected."""
    keys = (
        "start_time",
        "end_time",
        "span_seconds",
        "start_event_id",
        "end_event_id",
        "member_count",
        "member_event_ids",
        "arrival_seq_min",
        "arrival_seq_max",
        "instrument_ids",
        "gateway_ids",
        "lab_ids",
        "group_ids",
        "type_sequence",
        "type_counts",
        "peak_values",
        "lanes",
        "markers",
    )
    return {key: aggregate.get(key) for key in keys}


def aggregate_fingerprint(aggregate: dict[str, Any]) -> str:
    payload = json.dumps(aggregate_essentials(aggregate), ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]


def verify_aggregate(
    aggregate: dict[str, Any],
    members: Iterable[Event],
    topology: Topology,
) -> list[dict[str, Any]]:
    fresh = build_aggregate(
        members,
        topology,
        cluster_id=aggregate.get("cluster_id", ""),
        window_index=aggregate.get("window_index", 0),
    )
    mismatches: list[dict[str, Any]] = []
    for key, expected in aggregate_essentials(fresh).items():
        actual = aggregate.get(key)
        if actual != expected:
            mismatches.append(
                {
                    "field": key,
                    "stored": actual,
                    "recomputed": expected,
                }
            )
    return mismatches


def build_timeline(clusters: Iterable[dict[str, Any]]) -> list[dict[str, Any]]:
    """One timeline item per cluster, ordered by real event time.

    Lanes are attached to the single item so a cluster spanning two adjacent
    gateways is not duplicated in the global timeline.
    """
    items: list[dict[str, Any]] = []
    for cluster in clusters:
        aggregate = cluster["aggregate"]
        propagation = cluster.get("propagation", {})
        items.append(
            {
                "cluster_id": cluster["cluster_id"],
                "window_index": cluster["window_index"],
                "start_time": aggregate["start_time"],
                "end_time": aggregate["end_time"],
                "span_seconds": aggregate["span_seconds"],
                "lab_ids": aggregate["lab_ids"],
                "group_ids": aggregate["group_ids"],
                "gateway_ids": aggregate["gateway_ids"],
                "lanes": aggregate["lanes"],
                "member_event_ids": aggregate["member_event_ids"],
                "type_sequence": aggregate["type_sequence"],
                "peak_values": aggregate["peak_values"],
                "markers": aggregate["markers"],
                "source_candidates": propagation.get("source_candidates", []),
                "ambiguous_source": propagation.get("ambiguous_source", False),
                "paths": propagation.get("paths", []),
                "split_records": cluster.get("split_records", []),
            }
        )
    items.sort(key=lambda item: (item["start_time"], item["cluster_id"]))
    return items


def cluster_lane_indexes(timeline: list[dict[str, Any]]) -> dict[str, list[dict[str, Any]]]:
    indexes: dict[tuple[str, str, str], list[dict[str, Any]]] = defaultdict(list)
    for item in timeline:
        for lane in item["lanes"]:
            indexes[
                (lane["lab_id"], lane["group_id"], lane["gateway_component"])
            ].append(item)
    return [
        {
            "lab_id": key[0],
            "group_id": key[1],
            "gateway_component": key[2],
            "clusters": [
                {
                    "cluster_id": item["cluster_id"],
                    "start_time": item["start_time"],
                    "end_time": item["end_time"],
                }
                for item in sorted(items, key=lambda value: (value["start_time"], value["cluster_id"]))
            ],
        }
        for key, items in sorted(indexes.items())
    ]
