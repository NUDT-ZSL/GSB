"""Deterministic, logical-time event engine."""

from __future__ import annotations

import heapq
from typing import Any

from .business import map_business_impact


def _event_time_key(value: Any) -> tuple[int, Any]:
    if isinstance(value, bool):
        return (1, str(value))
    if isinstance(value, (int, float)):
        return (0, float(value))
    try:
        return (0, float(value))
    except (TypeError, ValueError):
        return (1, str(value))


def sorted_events(events: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        events,
        key=lambda event: (
            _event_time_key(event["logical_time"]),
            event["event_id"],
            event.get("ordinal", 0),
        ),
    )


def _active_edge_state(
    scenario: dict[str, Any],
    edge_losses: dict[str, dict[str, Any]],
    plan: dict[str, Any] | None,
) -> dict[str, dict[str, Any]]:
    effective: dict[str, dict[str, Any]] = {}
    plan_type = (plan or {}).get("type", "baseline")
    plan_target = (plan or {}).get("target")
    rate_limit_ratio = float(
        (plan or {}).get("ratio", scenario["policy"].get("rate_limit_ratio", 0.35))
    )

    for edge_id, edge in scenario["edges"].items():
        loss_info = edge_losses.get(edge_id)
        loss = float(loss_info["capacity_loss_ratio"]) if loss_info else 0.0
        effective_capacity = edge["capacity"] * (1.0 - loss)
        effective_load = edge["current_load"]
        rate_limit_cap = None
        rate_limited = False
        if plan_type == "rate_limit" and edge["target"] == plan_target:
            rate_limited = True
            rate_limit_cap = edge["capacity"] * rate_limit_ratio
            effective_load = min(effective_load, rate_limit_cap)
        blocked = effective_capacity < effective_load
        effective[edge_id] = {
            "edge_id": edge_id,
            "source": edge["source"],
            "target": edge["target"],
            "capacity_loss_ratio": round(loss, 6),
            "effective_capacity": round(effective_capacity, 6),
            "effective_load": round(effective_load, 6),
            "rate_limited": rate_limited,
            "rate_limit_cap": round(rate_limit_cap, 6) if rate_limit_cap is not None else None,
            "blocked": blocked,
            "fault_event_id": loss_info["event_id"] if loss_info else None,
        }
    return effective


def _reachability(
    scenario: dict[str, Any],
    service_faults: dict[str, str],
    effective_edges: dict[str, dict[str, Any]],
    plan: dict[str, Any] | None,
) -> tuple[dict[str, dict[str, Any]], dict[str, dict[str, Any]]]:
    isolation_target = (plan or {}).get("target") if (plan or {}).get("type") == "isolation" else None
    heap: list[tuple[int, tuple[str, ...], str, str]] = []
    direct_reasons: dict[str, dict[str, Any]] = {
        service_id: {"type": "service", "event_id": event_id}
        for service_id, event_id in service_faults.items()
    }

    for service_id, event_id in service_faults.items():
        heapq.heappush(heap, (0, (service_id,), service_id, f"service:{event_id}"))
    for edge in effective_edges.values():
        if not edge["blocked"]:
            continue
        target = edge["target"]
        direct_reasons.setdefault(
            target,
            {
                "type": "edge",
                "edge_id": edge["edge_id"],
                "event_id": edge["fault_event_id"],
            },
        )
        heapq.heappush(
            heap,
            (
                1,
                (edge["source"], target),
                target,
                f"edge:{edge['edge_id']}",
            ),
        )

    paths: dict[str, dict[str, Any]] = {}
    while heap:
        depth, path, service_id, reason = heapq.heappop(heap)
        if service_id in paths:
            continue
        paths[service_id] = {
            "path": list(path),
            "depth": depth,
            "direct": service_id in direct_reasons,
            "reason": reason,
        }
        if service_id == isolation_target:
            continue
        for edge_id in scenario["outgoing"].get(service_id, []):
            target = scenario["edges"][edge_id]["target"]
            heapq.heappush(
                heap,
                (depth + 1, path + (target,), target, f"propagate:{edge_id}"),
            )

    for service_id, reason in direct_reasons.items():
        if service_id not in paths:
            paths[service_id] = {
                "path": [service_id],
                "depth": 0,
                "direct": True,
                "reason": f"service:{reason.get('event_id', '')}",
            }
    return paths, direct_reasons


def _classify(
    affected: list[str],
    direct_reasons: dict[str, dict[str, Any]],
    previous_affected: set[str],
    ever_affected: set[str],
) -> dict[str, Any]:
    affected_set = set(affected)
    direct = affected_set.intersection(direct_reasons)
    return {
        "affected_services": sorted(affected_set),
        "affected_count": len(affected_set),
        "newly_affected_services": sorted(affected_set - previous_affected),
        "recovered_services": sorted(previous_affected - affected_set),
        "still_failed_services": sorted(direct),
        "unreachable_due_to_upstream": sorted(affected_set - direct),
        "ever_affected_services": sorted(ever_affected),
    }


def simulate(
    scenario: dict[str, Any],
    plan: dict[str, Any] | None = None,
    *,
    include_trace: bool = True,
) -> dict[str, Any]:
    """Replay every event for one baseline or mitigation plan.

    An active service failure is a root node. An active edge failure applies
    its capacity loss; the edge breaks when effective capacity is below the
    effective offered load. A broken edge makes its target service the first
    affected service on the path ``[source, target]``.
    """

    service_faults: dict[str, str] = {}
    edge_losses: dict[str, dict[str, Any]] = {}
    previous_affected: set[str] = set()
    ever_affected: set[str] = set()
    failure_timetable: dict[str, dict[str, Any]] = {}
    trace: list[dict[str, Any]] = []
    recovery_checks: list[dict[str, Any]] = []
    final: dict[str, Any] = {}

    for ordinal, event in enumerate(sorted_events(scenario["events"]), start=1):
        target = event["target"]
        applied = False
        state_change = ""
        if event["kind"] == "failure" and event["active"]:
            if target["type"] == "service":
                service_faults[target["id"]] = event["event_id"]
                state_change = f"service {target['id']} failed"
            else:
                edge_losses[target["id"]] = {
                    "event_id": event["event_id"],
                    "capacity_loss_ratio": event["capacity_loss_ratio"],
                }
                state_change = (
                    f"edge {target['id']} loss {event['capacity_loss_ratio']:.3f}"
                )
            applied = True
        elif event["kind"] == "recovery":
            if target["type"] == "service":
                applied = service_faults.pop(target["id"], None) is not None
                state_change = f"service {target['id']} recovered"
            else:
                applied = edge_losses.pop(target["id"], None) is not None
                state_change = f"edge {target['id']} restored"

        effective_edges = _active_edge_state(scenario, edge_losses, plan)
        paths, direct_reasons = _reachability(
            scenario,
            service_faults,
            effective_edges,
            plan,
        )
        affected = sorted(paths)
        ever_affected.update(affected)
        business = map_business_impact(scenario, affected)
        classification = _classify(affected, direct_reasons, previous_affected, ever_affected)
        for service_id in affected:
            if service_id not in failure_timetable:
                failure_timetable[service_id] = {
                    "event_id": event["event_id"],
                    "logical_time": event["logical_time"],
                    "ordinal": ordinal,
                    "path": paths[service_id]["path"],
                    "depth": paths[service_id]["depth"],
                }

        event_result = {
            "ordinal": ordinal,
            "event_id": event["event_id"],
            "logical_time": event["logical_time"],
            "kind": event["kind"],
            "target": target,
            "active": event["active"],
            "applied": applied,
            "state_change": state_change,
            "affected_services": affected,
            "affected_count": len(affected),
            "direct_fault_services": sorted(direct_reasons),
            "direct_fault_reasons": dict(sorted(direct_reasons.items())),
            "first_failure_paths": dict(sorted(paths.items())),
            "newly_affected_services": classification["newly_affected_services"],
            "recovered_services": classification["recovered_services"],
            "still_failed_services": classification["still_failed_services"],
            "unreachable_due_to_upstream": classification[
                "unreachable_due_to_upstream"
            ],
            "blocked_edges": sorted(
                edge_id for edge_id, edge in effective_edges.items() if edge["blocked"]
            ),
            "stage_summary": business["stage_summary"],
            "station_summary": business["station_summary"],
            "affected_station_count": business["affected_station_count"],
            "affected_stations": business["affected_stations"],
            "total_stage_availability_loss": business["total_stage_availability_loss"],
        }
        if include_trace:
            trace.append(event_result)
        if event["kind"] == "recovery":
            recovery_checks.append(
                {
                    "event_id": event["event_id"],
                    "logical_time": event["logical_time"],
                    "recovered_services": classification["recovered_services"],
                    "still_failed_services": classification["still_failed_services"],
                    "unreachable_due_to_upstream": classification[
                        "unreachable_due_to_upstream"
                    ],
                    "affected_services": affected,
                }
            )

        previous_affected = set(affected)
        final = {
            "affected_services": affected,
            "affected_count": len(affected),
            "direct_fault_services": sorted(direct_reasons),
            "first_failure_paths": dict(sorted(paths.items())),
            "stage_summary": business["stage_summary"],
            "station_summary": business["station_summary"],
            "affected_station_count": business["affected_station_count"],
            "affected_stations": business["affected_stations"],
            "total_stage_availability_loss": business["total_stage_availability_loss"],
            "blocked_edges": sorted(
                edge_id for edge_id, edge in effective_edges.items() if edge["blocked"]
            ),
            "direct_fault_reasons": dict(sorted(direct_reasons.items())),
            "event_id": scenario["events"][-1]["event_id"] if scenario["events"] else None,
        }

    if not scenario["events"]:
        business = map_business_impact(scenario, [])
        final = {
            "affected_services": [],
            "affected_count": 0,
            "direct_fault_services": [],
            "first_failure_paths": {},
            "stage_summary": business["stage_summary"],
            "station_summary": business["station_summary"],
            "affected_station_count": 0,
            "affected_stations": [],
            "total_stage_availability_loss": business["total_stage_availability_loss"],
            "blocked_edges": [],
            "direct_fault_reasons": {},
            "event_id": None,
        }

    final_affected = set(final["affected_services"])
    final_direct = set(final["direct_fault_services"])
    recovery_state = {
        "recovered_services": sorted(ever_affected - final_affected),
        "still_failed_services": sorted(final_direct),
        "unreachable_due_to_upstream": sorted(final_affected - final_direct),
        "affected_services": sorted(final_affected),
        "direct_fault_reasons": final["direct_fault_reasons"],
    }

    result = {
        "scenario_id": scenario["scenario_id"],
        "input_fingerprint": scenario["input_fingerprint"],
        "plan": plan or {"type": "baseline"},
        "event_count": len(scenario["events"]),
        "affected_services": final["affected_services"],
        "affected_count": final["affected_count"],
        "direct_fault_services": final["direct_fault_services"],
        "first_failure_paths": final["first_failure_paths"],
        "blocked_edges": final["blocked_edges"],
        "stage_summary": final["stage_summary"],
        "station_summary": final["station_summary"],
        "affected_station_count": final["affected_station_count"],
        "affected_stations": final["affected_stations"],
        "total_stage_availability_loss": final["total_stage_availability_loss"],
        "failure_timetable": dict(sorted(failure_timetable.items())),
        "recovery_checks": recovery_checks,
        "recovery_state": recovery_state,
    }
    if include_trace:
        result["trace"] = trace
    return result
