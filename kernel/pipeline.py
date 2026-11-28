"""Window orchestration, incremental recomputation, and deterministic output."""

from __future__ import annotations

import hashlib
import json
from collections import defaultdict
from typing import Any, Iterable

from .aggregate import (
    aggregate_essentials,
    build_aggregate,
    build_timeline,
    cluster_lane_indexes,
    verify_aggregate,
)
from .clustering import agglomerate_window, window_index
from .models import Cluster, Event, Topology
from .propagation import build_propagation, verify_propagation
from .splitting import split_seeds


def _canonical_cluster_members(members: Iterable[Event]) -> tuple[Event, ...]:
    return tuple(sorted(members, key=lambda event: event.canonical_key))


def cluster_snapshot(cluster: Cluster) -> dict[str, Any]:
    return {
        "cluster_id": cluster.cluster_id,
        "window_index": cluster.window_index,
        "origin_cluster_id": cluster.origin_cluster_id,
        "members": [event.to_dict() for event in cluster.members],
        "member_event_ids": sorted(event.event_id for event in cluster.members),
        "aggregate": cluster.aggregate,
        "propagation": cluster.propagation,
        "split_records": list(cluster.split_records),
    }


def snapshot_fingerprint(cluster: Cluster) -> str:
    return json.dumps(cluster_snapshot(cluster), ensure_ascii=False, sort_keys=True)


def _snapshot_digest(payload: Any) -> str:
    text = json.dumps(payload, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _build_cluster(
    window: int,
    cluster_id: str,
    origin_id: str,
    members: Iterable[Event],
    split_records: Iterable[dict[str, Any]],
    topology: Topology,
) -> Cluster:
    ordered = _canonical_cluster_members(members)
    aggregate = build_aggregate(ordered, topology, cluster_id=cluster_id, window_index=window)
    propagation = build_propagation(ordered, topology)
    return Cluster(
        cluster_id=cluster_id,
        window_index=window,
        members=ordered,
        aggregate=aggregate,
        propagation=propagation,
        origin_cluster_id=origin_id,
        split_records=tuple(dict(item) for item in split_records),
    )


def _decorate_split_records(clusters: list[Cluster]) -> None:
    event_to_cluster = {
        event.event_id: cluster.cluster_id for cluster in clusters for event in cluster.members
    }
    for cluster in clusters:
        decorated: list[dict[str, Any]] = []
        for raw in cluster.split_records:
            record = dict(raw)
            record["cluster_id"] = cluster.cluster_id
            if "members_removed" in record:
                record["removed_cluster_map"] = {
                    event_id: event_to_cluster.get(event_id)
                    for event_id in record["members_removed"]
                }
            if "member_event_ids" in record:
                record["member_cluster_ids"] = [
                    event_to_cluster.get(event_id) for event_id in record["member_event_ids"]
                ]
            decorated.append(record)
        cluster.split_records = tuple(decorated)


def cluster_window(
    events: Iterable[Event],
    topology: Topology,
    window: int,
    *,
    window_width: float | None = None,
    threshold: float | None = None,
) -> list[Cluster]:
    width = topology.window_width if window_width is None else window_width
    limit = topology.similarity_threshold if threshold is None else threshold
    ordered = sorted(list(events), key=lambda event: event.canonical_key)
    if not ordered:
        return []
    seeds = agglomerate_window(ordered, topology, limit, window=window)
    outcomes, _ = split_seeds(seeds, topology, limit)
    outcomes = sorted(
        outcomes,
        key=lambda outcome: min(event.canonical_key for event in outcome.members),
    )
    clusters = []
    for ordinal, outcome in enumerate(outcomes):
        cluster_id = f"W{window:04d}-C{ordinal:02d}"
        clusters.append(
            _build_cluster(
                window,
                cluster_id,
                outcome.origin_seed_id,
                outcome.members,
                outcome.split_records,
                topology,
            )
        )
    _decorate_split_records(clusters)
    return clusters


def cluster_all_events(
    events: Iterable[Event],
    topology: Topology,
    *,
    window_width: float | None = None,
    threshold: float | None = None,
) -> tuple[list[Cluster], dict[int, list[Cluster]]]:
    width = topology.window_width if window_width is None else window_width
    grouped: dict[int, list[Event]] = defaultdict(list)
    for event in sorted(list(events), key=lambda item: item.canonical_key):
        grouped[window_index(event.event_time, width)].append(event)
    windows: dict[int, list[Cluster]] = {}
    clusters: list[Cluster] = []
    for window, window_events in sorted(grouped.items()):
        window_clusters = cluster_window(
            window_events,
            topology,
            window,
            window_width=width,
            threshold=threshold,
        )
        windows[window] = window_clusters
        clusters.extend(window_clusters)
    return clusters, windows


def _snapshot_windows(windows: dict[int, list[Cluster]]) -> dict[int, list[dict[str, Any]]]:
    return {index: [cluster_snapshot(cluster) for cluster in clusters] for index, clusters in windows.items()}


def _mapping(clusters: Iterable[Cluster]) -> dict[str, str]:
    return {
        event.event_id: cluster.cluster_id for cluster in clusters for event in cluster.members
    }


def _window_diff(before: list[Cluster], after: list[Cluster], added_event_id: str) -> dict[str, Any]:
    before_by_id = {cluster.cluster_id: cluster for cluster in before}
    after_by_id = {cluster.cluster_id: cluster for cluster in after}
    before_mapping = _mapping(before)
    after_mapping = _mapping(after)
    created = sorted(set(after_by_id) - set(before_by_id))
    dissolved = sorted(set(before_by_id) - set(after_by_id))
    changed = []
    for cluster_id in sorted(set(before_by_id) & set(after_by_id)):
        left = before_by_id[cluster_id]
        right = after_by_id[cluster_id]
        if snapshot_fingerprint(left) != snapshot_fingerprint(right):
            changed.append(
                {
                    "cluster_id": cluster_id,
                    "member_event_ids_before": sorted(
                        event.event_id for event in left.members
                    ),
                    "member_event_ids_after": sorted(
                        event.event_id for event in right.members
                    ),
                    "aggregate_before": aggregate_essentials(left.aggregate),
                    "aggregate_after": aggregate_essentials(right.aggregate),
                }
            )
    created_details = [
        {
            "cluster_id": cluster_id,
            "member_event_ids": sorted(
                event.event_id for event in after_by_id[cluster_id].members
            ),
            "aggregate": aggregate_essentials(after_by_id[cluster_id].aggregate),
        }
        for cluster_id in created
    ]
    dissolved_details = [
        {
            "cluster_id": cluster_id,
            "member_event_ids": sorted(
                event.event_id for event in before_by_id[cluster_id].members
            ),
            "aggregate": aggregate_essentials(before_by_id[cluster_id].aggregate),
        }
        for cluster_id in dissolved
    ]
    changed_membership = sorted(
        event_id
        for event_id in set(before_mapping) | set(after_mapping)
        if before_mapping.get(event_id) != after_mapping.get(event_id)
    )
    if added_event_id in after_mapping and added_event_id not in changed_membership:
        changed_membership.append(added_event_id)
        changed_membership.sort()
    affected = sorted(
        set(changed_membership)
        | {
            event_id
            for cluster_id in created
            for event_id in (event.event_id for event in after_by_id[cluster_id].members)
        }
        | {
            event_id
            for cluster_id in dissolved
            for event_id in (event.event_id for event in before_by_id[cluster_id].members)
        }
        | {
            event_id
            for item in changed
            for event_id in set(item["member_event_ids_before"])
            | set(item["member_event_ids_after"])
        }
    )
    return {
        "created_cluster_ids": created,
        "dissolved_cluster_ids": dissolved,
        "created_clusters": created_details,
        "dissolved_clusters": dissolved_details,
        "changed_clusters": changed,
        "affected_event_ids": affected,
        "added_event_id": added_event_id,
        "before_cluster_ids": sorted(before_by_id),
        "after_cluster_ids": sorted(after_by_id),
    }


def process_incremental(
    events: Iterable[Event],
    topology: Topology,
    *,
    window_width: float | None = None,
    threshold: float | None = None,
    verify_batch: bool = True,
) -> dict[str, Any]:
    width = topology.window_width if window_width is None else window_width
    limit = topology.similarity_threshold if threshold is None else threshold
    arrival_order = sorted(list(events), key=lambda event: (event.arrival_seq, event.event_id))
    window_events: dict[int, list[Event]] = defaultdict(list)
    windows: dict[int, list[Cluster]] = {}
    late_records: list[dict[str, Any]] = []
    max_window = -1

    def recompute(index: int) -> list[Cluster]:
        return cluster_window(
            window_events.get(index, []),
            topology,
            index,
            window_width=width,
            threshold=threshold,
        )

    for event in arrival_order:
        index = window_index(event.event_time, width)
        already_processed = index in windows
        late = index < max_window or already_processed
        if late:
            for pending in sorted(window_events):
                if pending != index and pending not in windows:
                    windows[pending] = recompute(pending)
            before_all = _snapshot_windows({key: value for key, value in windows.items()})
            before_window = list(windows.get(index, []))
            window_events[index].append(event)
            after_window = recompute(index)
            windows[index] = after_window
            unaffected_checks = []
            for window_id, before_snapshot in before_all.items():
                if window_id == index:
                    continue
                after_snapshot = [
                    cluster_snapshot(cluster) for cluster in windows.get(window_id, [])
                ]
                unaffected_checks.append(
                    {
                        "window_index": window_id,
                        "unchanged": before_snapshot == after_snapshot,
                        "cluster_count_before": len(before_snapshot),
                        "cluster_count_after": len(after_snapshot),
                        "cluster_ids_before": [
                            item["cluster_id"] for item in before_snapshot
                        ],
                        "cluster_ids_after": [
                            item["cluster_id"] for item in after_snapshot
                        ],
                        "fingerprint_before": _snapshot_digest(before_snapshot),
                        "fingerprint_after": _snapshot_digest(after_snapshot),
                    }
                )
            late_records.append(
                {
                    "event_id": event.event_id,
                    "arrival_seq": event.arrival_seq,
                    "event_time": round(event.event_time, 6),
                    "window_index": index,
                    "detected_after_window_index": max_window,
                    "diff": _window_diff(before_window, after_window, event.event_id),
                    "unaffected_windows": unaffected_checks,
                    "unaffected_clusters_unchanged": all(
                        item["unchanged"] for item in unaffected_checks
                    ),
                }
            )
        else:
            window_events[index].append(event)
            max_window = max(max_window, index)
            for pending in sorted(window_events):
                if pending < index and pending not in windows:
                    windows[pending] = recompute(pending)

    for pending in sorted(window_events):
        if pending not in windows:
            windows[pending] = recompute(pending)

    clusters = [cluster for index in sorted(windows) for cluster in windows[index]]
    consistency: dict[str, Any] = {"checked": False, "matches_batch": None}
    if verify_batch:
        batch_clusters, _ = cluster_all_events(
            events, topology, window_width=width, threshold=threshold
        )
        batch_serialized = [cluster_snapshot(cluster) for cluster in batch_clusters]
        incremental_serialized = [cluster_snapshot(cluster) for cluster in clusters]
        consistency = {
            "checked": True,
            "matches_batch": batch_serialized == incremental_serialized,
            "incremental_cluster_count": len(clusters),
            "batch_cluster_count": len(batch_clusters),
        }

    return {
        "clusters": clusters,
        "windows": windows,
        "late_records": late_records,
        "consistency": consistency,
    }


def verification_report(clusters: Iterable[Cluster], topology: Topology) -> dict[str, Any]:
    aggregate_findings = []
    propagation_findings = []
    for cluster in clusters:
        mismatches = verify_aggregate(cluster.aggregate, cluster.members, topology)
        if mismatches:
            aggregate_findings.append(
                {"cluster_id": cluster.cluster_id, "mismatches": mismatches}
            )
        path_findings = verify_propagation(cluster.propagation, cluster.members, topology)
        if path_findings:
            propagation_findings.append(
                {"cluster_id": cluster.cluster_id, "findings": path_findings}
            )
    return {
        "aggregate_consistent": not aggregate_findings,
        "propagation_consistent": not propagation_findings,
        "aggregate_findings": aggregate_findings,
        "propagation_findings": propagation_findings,
    }


def finalize_result(
    incremental: dict[str, Any],
    topology: Topology,
    *,
    event_count: int,
    seed: int,
    variant: str,
    window_width: float | None = None,
    threshold: float | None = None,
) -> dict[str, Any]:
    clusters: list[Cluster] = incremental["clusters"]
    cluster_dicts = [cluster.to_dict() for cluster in clusters]
    timeline = build_timeline(cluster_dicts)
    timeline_index = cluster_lane_indexes(timeline)
    split_records = [
        record
        for cluster in clusters
        for record in cluster.split_records
        if "basis" in record
    ]
    verification = verification_report(clusters, topology)
    compression_ratio = event_count / len(clusters) if clusters else 0.0
    width = topology.window_width if window_width is None else window_width
    limit = topology.similarity_threshold if threshold is None else threshold
    return {
        "meta": {
            "seed": seed,
            "variant": variant,
            "window_width": width,
            "similarity_threshold": limit,
            "event_count": event_count,
            "cluster_count": len(clusters),
            "compression_ratio": round(compression_ratio, 6),
            "compression_percent": round(100.0 * (1.0 - len(clusters) / event_count), 6)
            if event_count
            else 0.0,
            "event_types": sorted({event.event_type for cluster in clusters for event in cluster.members}),
            "deterministic": True,
        },
        "clusters": cluster_dicts,
        "timeline": timeline,
        "timeline_index": timeline_index,
        "splits": split_records,
        "late_records": incremental["late_records"],
        "incremental_consistency": incremental["consistency"],
        "verification": verification,
    }


def mapping_payload(clusters: Iterable[Cluster]) -> dict[str, Any]:
    mapping = {
        event.event_id: cluster.cluster_id for cluster in clusters for event in cluster.members
    }
    return {
        "event_to_cluster": dict(sorted(mapping.items())),
        "cluster_to_events": {
            cluster.cluster_id: sorted(
                (event.event_id for event in cluster.members),
            )
            for cluster in clusters
        },
        "cluster_to_arrival_order": {
            cluster.cluster_id: [
                {
                    "event_id": event.event_id,
                    "arrival_seq": event.arrival_seq,
                }
                for event in sorted(cluster.members, key=lambda item: (item.arrival_seq, item.event_id))
            ]
            for cluster in clusters
        },
    }


def cluster_essential_map(clusters: Iterable[Cluster]) -> dict[str, dict[str, Any]]:
    return {
        cluster.cluster_id: aggregate_essentials(cluster.aggregate)
        for cluster in clusters
    }
