from __future__ import annotations

from collections import defaultdict
from typing import Any


def _independent_windows(raw: dict[str, Any]) -> list[list[dict[str, Any]]]:
    controls = list(enumerate(raw["control_events"]))
    controls.sort(key=lambda item: (float(item[1].get("time", 0)), item[0]))
    windows = [[] for _ in controls]
    if not controls:
        return windows
    detections = list(enumerate(raw["detection_events"]))
    detections.sort(
        key=lambda item: (
            float(item[1].get("time", 0)),
            str(item[1].get("id", "")),
            item[0],
        )
    )
    for _, event in detections:
        event_time = float(event.get("time", 0))
        chosen = 0
        found = False
        for index, (_, control) in enumerate(controls):
            if float(control.get("time", 0)) <= event_time:
                chosen = index
                found = True
            else:
                break
        if not found:
            chosen = 0
        windows[chosen].append(event)
    return windows


def _baseline_reachability(
    active_faults: set[str],
    nodes: list[dict[str, Any]],
    edges: list[dict[str, Any]],
) -> dict[str, tuple[int, str]]:
    distances = {source: (0, source) for source in sorted(active_faults)}
    ordered_edges = sorted(
        edges, key=lambda edge: (edge["source"], edge["target"], edge["id"])
    )
    for _ in range(len(nodes) + 1):
        changed = False
        for edge in ordered_edges:
            source = edge["source"]
            target = edge["target"]
            if source not in distances:
                continue
            depth, origin = distances[source]
            candidate = (depth + 1, origin)
            if target not in distances or candidate < distances[target]:
                distances[target] = candidate
                changed = True
        if not changed:
            break
    return distances


def _baseline_loss(
    window: list[dict[str, Any]],
    failed_services: set[str],
    failed_sections: set[str],
    sections: list[dict[str, Any]],
) -> tuple[dict[str, float], float, int]:
    demand: dict[str, int] = defaultdict(int)
    blocked: dict[str, int] = defaultdict(int)
    for event in window:
        count = int(event.get("count", 1))
        section_id = event["section"]
        demand[section_id] += count
        if section_id in failed_sections or event["service"] in failed_services:
            blocked[section_id] += count
    denominator = sum(float(section["weight"]) for section in sections)
    total_window_events = sum(demand.values())
    numerator = 0.0
    per_section: dict[str, float] = {}
    for section in sections:
        section_id = section["id"]
        total = demand[section_id]
        loss = blocked[section_id] / total if total else 0.0
        per_section[section_id] = loss
        detection_share = (total / total_window_events) if total_window_events else 0.0
        normalized_weight = float(section["weight"]) / denominator if denominator else 0.0
        numerator += normalized_weight * detection_share * loss
    weighted = numerator
    return per_section, weighted, sum(blocked.values())


def verify_with_full_recompute(
    raw: dict[str, Any],
    simulation: dict[str, Any],
    tolerance: float = 1e-8,
) -> dict[str, Any]:
    nodes = list(raw["graph"]["nodes"])
    edges = list(raw["graph"]["edges"])
    sections = list(raw["ledger"]["sections"])
    service_ids = {node["id"] for node in nodes if node["type"] == "service"}
    section_ids = {node["id"] for node in nodes if node["type"] == "section"}
    windows = _independent_windows(raw)
    controls = list(enumerate(raw["control_events"]))
    controls.sort(key=lambda item: (float(item[1].get("time", 0)), item[0]))
    active: set[str] = set()
    differences: list[dict[str, Any]] = []
    service_checks: list[dict[str, Any]] = []
    section_checks: list[dict[str, Any]] = []
    event_checks: list[dict[str, Any]] = []
    compared_service_cells = 0
    compared_section_cells = 0

    for position, ((source_index, event), window) in enumerate(zip(controls, windows)):
        event_type = event.get("type", event.get("event_type", ""))
        target = event.get("target", event.get("node", ""))
        if event_type == "fault":
            active.add(target)
        elif event_type == "recovery":
            active.discard(target)
        reachable = _baseline_reachability(active, nodes, edges)
        failed_services = {
            node_id: values for node_id, values in reachable.items() if node_id in service_ids
        }
        failed_sections = {node_id for node_id in reachable if node_id in section_ids}
        per_section, weighted_loss, blocked_count = _baseline_loss(
            window,
            set(failed_services),
            failed_sections,
            sections,
        )

        primary = simulation["events"][position]
        primary_services = {
            service_id: (detail["depth"], detail["source"])
            for service_id, detail in primary["failed_services"].items()
        }
        primary_section_loss = {
            section_id: row["availability_loss"]
            for section_id, row in primary["section_availability"].items()
        }
        all_services = sorted(service_ids)
        for service_id in all_services:
            primary_detail = primary_services.get(service_id)
            baseline_detail = failed_services.get(service_id)
            failed_match = (primary_detail is not None) == (baseline_detail is not None)
            depth_match = primary_detail is None and baseline_detail is None
            source_match = primary_detail is None and baseline_detail is None
            if primary_detail is not None and baseline_detail is not None:
                depth_match = primary_detail[0] == baseline_detail[0]
                source_match = primary_detail[1] == baseline_detail[1]
            match = failed_match and depth_match and source_match
            checked = {
                "event_index": position,
                "event_id": primary["event_id"],
                "service_id": service_id,
                "primary_failed": primary_detail is not None,
                "baseline_failed": baseline_detail is not None,
                "primary_depth": primary_detail[0] if primary_detail else None,
                "baseline_depth": baseline_detail[0] if baseline_detail else None,
                "primary_source": primary_detail[1] if primary_detail else None,
                "baseline_source": baseline_detail[1] if baseline_detail else None,
                "depth_match": depth_match,
                "source_match": source_match,
                "match": match,
            }
            service_checks.append(checked)
            compared_service_cells += 1
            if not match:
                differences.append(
                    {
                        "event_index": position,
                        "event_id": primary["event_id"],
                        "field": f"service:{service_id}",
                        "primary": {
                            "failed": primary_detail is not None,
                            "depth": primary_detail[0] if primary_detail else None,
                            "source": primary_detail[1] if primary_detail else None,
                        },
                        "baseline": {
                            "failed": baseline_detail is not None,
                            "depth": baseline_detail[0] if baseline_detail else None,
                            "source": baseline_detail[1] if baseline_detail else None,
                        },
                    }
                )

        for section in sections:
            section_id = section["id"]
            primary_loss = primary_section_loss[section_id]
            baseline_loss = per_section[section_id]
            match = abs(primary_loss - baseline_loss) <= tolerance
            section_checks.append(
                {
                    "event_index": position,
                    "event_id": primary["event_id"],
                    "section_id": section_id,
                    "primary_availability_loss": round(primary_loss, 9),
                    "baseline_availability_loss": round(baseline_loss, 9),
                    "match": match,
                }
            )
            compared_section_cells += 1
            if not match:
                differences.append(
                    {
                        "event_index": position,
                        "event_id": primary["event_id"],
                        "field": f"section_loss:{section_id}",
                        "primary": round(primary_loss, 9),
                        "baseline": round(baseline_loss, 9),
                    }
                )

        primary_set = set(primary_services)
        baseline_set = set(failed_services)
        if primary_set != baseline_set:
            differences.append(
                {
                    "event_index": position,
                    "event_id": primary["event_id"],
                    "field": "failed_service_ids",
                    "primary": sorted(primary_set),
                    "baseline": sorted(baseline_set),
                }
            )
        if abs(primary["weighted_availability_loss"] - weighted_loss) > tolerance:
            differences.append(
                {
                    "event_index": position,
                    "event_id": primary["event_id"],
                    "field": "weighted_availability_loss",
                    "primary": round(primary["weighted_availability_loss"], 9),
                    "baseline": round(weighted_loss, 9),
                }
            )
        if primary["detection_window"]["blocked"] != blocked_count:
            differences.append(
                {
                    "event_index": position,
                    "event_id": primary["event_id"],
                    "field": "blocked_detection_count",
                    "primary": primary["detection_window"]["blocked"],
                    "baseline": blocked_count,
                }
            )
        event_checks.append(
            {
                "event_index": position,
                "event_id": primary["event_id"],
                "failed_service_set_match": primary_set == baseline_set,
                "weighted_loss_match": abs(
                    primary["weighted_availability_loss"] - weighted_loss
                )
                <= tolerance,
                "blocked_detection_match": primary["detection_window"]["blocked"]
                == blocked_count,
            }
        )

    return {
        "schema": "woodgrade-verification-v1",
        "method": "independent relation relaxation over raw graph and raw event windows",
        "consistent": not differences,
        "difference_count": len(differences),
        "differences": differences,
        "checked_events": len(simulation["events"]),
        "checked_service_cells": compared_service_cells,
        "checked_section_cells": compared_section_cells,
        "event_checks": event_checks,
        "service_checks": service_checks,
        "section_checks": section_checks,
    }
