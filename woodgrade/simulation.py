from __future__ import annotations

import bisect
import heapq
from collections import defaultdict
from typing import Any


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def control_event_type(event: dict[str, Any]) -> str:
    return event.get("type", event.get("event_type", ""))


def control_event_target(event: dict[str, Any]) -> str:
    return event.get("target", event.get("node", ""))


def control_event_id(event: dict[str, Any], index: int) -> str:
    return event.get("id", f"CE{index + 1:04d}")


def detection_event_count(event: dict[str, Any]) -> int:
    value = event.get("count", 1)
    return int(value) if isinstance(value, int) and not isinstance(value, bool) else 0


def detection_event_time(event: dict[str, Any]) -> float:
    return float(event.get("time", 0))


def build_graph_index(raw: dict[str, Any]) -> dict[str, Any]:
    nodes = raw["graph"]["nodes"]
    edges = raw["graph"]["edges"]
    node_by_id = {node["id"]: node for node in nodes}
    adjacency: dict[str, list[str]] = {node["id"]: [] for node in nodes}
    for edge in sorted(edges, key=lambda item: (item["source"], item["target"], item["id"])):
        adjacency[edge["source"]].append(edge["target"])
    for node_id in adjacency:
        adjacency[node_id].sort()
    return {
        "node_by_id": node_by_id,
        "adjacency": adjacency,
        "service_ids": {node["id"] for node in nodes if node["type"] == "service"},
        "section_ids": {node["id"] for node in nodes if node["type"] == "section"},
        "link_ids": {node["id"] for node in nodes if node["type"] == "link"},
    }


def propagate_failures(
    active_faults: set[str],
    graph_index: dict[str, Any],
) -> dict[str, tuple[int, str]]:
    adjacency = graph_index["adjacency"]
    best: dict[str, tuple[int, str]] = {}
    queue: list[tuple[int, str, str]] = []
    for source in sorted(active_faults):
        heapq.heappush(queue, (0, source, source))
    while queue:
        depth, origin, node_id = heapq.heappop(queue)
        if node_id in best:
            continue
        best[node_id] = (depth, origin)
        for target in adjacency.get(node_id, []):
            heapq.heappush(queue, (depth + 1, origin, target))
    return best


def ordered_control_events(raw: dict[str, Any]) -> list[dict[str, Any]]:
    indexed = []
    for index, event in enumerate(raw["control_events"]):
        indexed.append(
            {
                "index": index,
                "event": event,
                "time": float(event.get("time", 0)),
            }
        )
    indexed.sort(key=lambda item: (item["time"], item["index"]))
    return indexed


def assign_detection_windows(raw: dict[str, Any]) -> tuple[list[dict[str, Any]], list[list[dict[str, Any]]]]:
    controls = ordered_control_events(raw)
    detections = []
    for index, event in enumerate(raw["detection_events"]):
        detections.append(
            {
                "index": index,
                "event": event,
                "time": detection_event_time(event),
                "id": event.get("id", f"DE{index + 1:04d}"),
            }
        )
    detections.sort(key=lambda item: (item["time"], str(item["id"]), item["index"]))
    windows: list[list[dict[str, Any]]] = [[] for _ in controls]
    if not controls:
        return controls, windows
    control_times = [item["time"] for item in controls]
    for detection in detections:
        index = bisect.bisect_right(control_times, detection["time"]) - 1
        if index < 0:
            index = 0
        windows[index].append(detection["event"])
    return controls, windows


def _section_losses(
    window_events: list[dict[str, Any]],
    failed_services: set[str],
    failed_sections: set[str],
    sections: list[dict[str, Any]],
) -> tuple[dict[str, Any], float, int]:
    demand = defaultdict(int)
    blocked = defaultdict(int)
    blocked_by_service = defaultdict(int)
    for event in window_events:
        section_id = event["section"]
        count = detection_event_count(event)
        demand[section_id] += count
        if section_id in failed_sections or event["service"] in failed_services:
            blocked[section_id] += count
            blocked_by_service[event["service"]] += count
    weight_sum = sum(float(section["weight"]) for section in sections)
    total_window_events = sum(demand.values())
    weighted_sum = 0.0
    section_rows: dict[str, dict[str, Any]] = {}
    for section in sections:
        section_id = section["id"]
        total = demand[section_id]
        blocked_total = blocked[section_id]
        loss = (blocked_total / total) if total else 0.0
        detection_share = (total / total_window_events) if total_window_events else 0.0
        normalized_weight = float(section["weight"]) / weight_sum if weight_sum else 0.0
        contribution = normalized_weight * detection_share * loss
        weighted_sum += contribution
        section_rows[section_id] = {
            "demand": total,
            "blocked": blocked_total,
            "delivered": total - blocked_total,
            "available": section_id not in failed_sections,
            "detection_event_share": round(detection_share, 9),
            "availability_loss": round(loss, 9),
            "weighted_loss_contribution": round(contribution, 9),
        }
    total_loss = weighted_sum
    affected = []
    for section in sections:
        section_id = section["id"]
        row = section_rows[section_id]
        available = section_id not in failed_sections
        if not available or row["blocked"] > 0:
            affected.append(
                {
                    "id": section_id,
                    "name": section.get("name", section_id),
                    "available": available,
                    "weight": float(section["weight"]),
                    **row,
                }
            )
    return (
        {
            "sections": section_rows,
            "affected_sections": affected,
            "blocked_by_service": dict(sorted(blocked_by_service.items())),
        },
        total_loss,
        sum(blocked.values()),
    )


def simulate_events(raw: dict[str, Any]) -> dict[str, Any]:
    graph_index = build_graph_index(raw)
    node_by_id = graph_index["node_by_id"]
    service_ids = graph_index["service_ids"]
    sections = list(raw["ledger"]["sections"])
    controls, windows = assign_detection_windows(raw)

    active_faults: set[str] = set()
    events: list[dict[str, Any]] = []
    cumulative_blocked = 0
    cumulative_processed = 0
    all_failed_services: set[str] = set()
    all_affected_sections: set[str] = set()

    for position, control in enumerate(controls):
        event = control["event"]
        event_type = control_event_type(event)
        target = control_event_target(event)
        if event_type == "fault":
            active_faults.add(target)
        elif event_type == "recovery":
            active_faults.discard(target)

        reachable = propagate_failures(active_faults, graph_index)
        failed_services = {
            node_id: {
                "depth": depth,
                "source": source,
            }
            for node_id, (depth, source) in reachable.items()
            if node_id in service_ids
        }
        failed_sections = {node_id for node_id in reachable if node_id in graph_index["section_ids"]}
        window_events = windows[position] if position < len(windows) else []
        loss_payload, total_loss, window_blocked = _section_losses(
            window_events,
            set(failed_services),
            failed_sections,
            sections,
        )
        window_processed = sum(detection_event_count(item) for item in window_events)
        cumulative_blocked += window_blocked
        cumulative_processed += window_processed
        all_failed_services.update(failed_services)
        all_affected_sections.update(
            item["id"] for item in loss_payload["affected_sections"]
        )

        snapshot = {
            "event_index": position,
            "source_index": control["index"],
            "event_id": control_event_id(event, control["index"]),
            "time": control["time"],
            "event_type": event_type,
            "target": target,
            "active_faults": sorted(active_faults),
            "affected_nodes": sorted(reachable),
            "failed_service_ids": sorted(failed_services),
            "failed_service_count": len(failed_services),
            "failed_services": {
                service_id: {
                    "depth": detail["depth"],
                    "source": detail["source"],
                }
                for service_id, detail in sorted(failed_services.items())
            },
            "failed_sections": sorted(failed_sections),
            "detection_window": {
                "processed": window_processed,
                "blocked": window_blocked,
                "delivered": window_processed - window_blocked,
                "cumulative_processed": cumulative_processed,
                "cumulative_blocked": cumulative_blocked,
            },
            "weighted_availability_loss": round(total_loss, 9),
            "section_availability": loss_payload["sections"],
            "affected_sections": loss_payload["affected_sections"],
            "blocked_detections_by_service": loss_payload["blocked_by_service"],
        }
        events.append(snapshot)

    max_loss_event = max(events, key=lambda item: item["weighted_availability_loss"], default=None)
    max_failure_event = max(events, key=lambda item: item["failed_service_count"], default=None)
    summary = {
        "event_count": len(events),
        "detection_event_count": len(raw["detection_events"]),
        "processed_detection_count": cumulative_processed,
        "blocked_detection_count": cumulative_blocked,
        "final_active_faults": sorted(active_faults),
        "all_failed_service_ids": sorted(all_failed_services),
        "all_affected_section_ids": sorted(all_affected_sections),
        "max_weighted_availability_loss": max_loss_event["weighted_availability_loss"]
        if max_loss_event
        else 0.0,
        "max_loss_event_index": max_loss_event["event_index"] if max_loss_event else None,
        "max_failed_service_count": max_failure_event["failed_service_count"]
        if max_failure_event
        else 0,
    }
    return {
        "schema": "woodgrade-simulation-v1",
        "weights": {
            section["id"]: float(section["weight"])
            for section in sorted(sections, key=lambda item: item["id"])
        },
        "events": events,
        "summary": summary,
    }
