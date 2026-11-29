"""End-to-end scenario execution and report assembly."""

from __future__ import annotations

from typing import Any, Iterable

from .audit import audit_run
from .baseline import build_baseline, compare_execution_to_baseline
from .generator import generate_scenario
from .scheduler import Simulator


def _execute_prepared(
    raw_catalog: dict[str, Any],
    catalog: Any,
    requests: list[Any],
    normalized_events: list[dict[str, Any]],
    seed: int,
    time_horizon: int,
) -> dict[str, Any]:
    simulator = Simulator(
        catalog,
        requests,
        normalized_events,
        seed=seed,
    )
    result = simulator.run()
    baseline = build_baseline(catalog, requests)
    comparison = compare_execution_to_baseline(
        catalog, baseline, result["execution_records"]
    )
    audit = audit_run(result, comparison)

    final_status_counts: dict[str, int] = {}
    for decision in result["final_decision_by_request"].values():
        final_status_counts[decision["status"]] = (
            final_status_counts.get(decision["status"], 0) + 1
        )
    attempt_status_counts: dict[str, int] = {}
    for decision in result["decisions"]:
        attempt_status_counts[decision["status"]] = (
            attempt_status_counts.get(decision["status"], 0) + 1
        )
    peak_row = max(
        result["memory_curve"],
        key=lambda item: (item["peak_bytes"], -item["time"]),
    )

    model_graph = catalog.normalized_graph()
    report = {
        "schema_version": 1,
        "run_meta": {
            "seed": seed,
            "request_count": len(requests),
            "time_horizon": time_horizon,
            "device_memory_bytes": catalog.device_memory_bytes,
            "shared_slot_capacity": catalog.shared_slot_capacity,
            "reference_input_length": catalog.reference_input_length,
            "events": normalized_events,
        },
        "model_graph": model_graph,
        "summary": {
            "audit_status": audit["status"],
            "baseline_all_match": comparison["all_match"],
            "first_mismatch": comparison["first_mismatch"],
            "final_status_counts": dict(sorted(final_status_counts.items())),
            "attempt_status_counts": dict(
                sorted(attempt_status_counts.items())
            ),
            "peak_bytes": peak_row["peak_bytes"],
            "peak_time": peak_row["time"],
            "device_memory_bytes": catalog.device_memory_bytes,
            "peak_headroom_bytes": catalog.device_memory_bytes
            - peak_row["peak_bytes"],
            "version_switch_count": len(result["version_switches"]),
            "reclaimed_group_count": sum(
                len(switch["reclaimed"])
                for switch in result["version_switches"]
            ),
            "final_resident_group_ids": sorted(
                row["group_id"] for row in result["final_residency"]
            ),
        },
        "requests": [request.as_dict() for request in requests],
        "events": normalized_events,
        "decisions": result["decisions"],
        "executions": result["execution_records"],
        "memory_curve": result["memory_curve"],
        "allocations": result["allocations"],
        "shared_lifecycle": result["shared_lifecycle"],
        "version_switches": result["version_switches"],
        "snapshots": result["event_log"],
        "baseline": baseline,
        "consistency_report": comparison,
        "audit": audit,
        "final_residency": result["final_residency"],
        "active_version_by_domain": result["active_version_by_domain"],
    }
    return {
        "raw_catalog": raw_catalog,
        "catalog": catalog,
        "requests": requests,
        "events": normalized_events,
        "simulator_result": result,
        "baseline": baseline,
        "consistency_report": comparison,
        "audit": audit,
        "report": report,
    }


def execute_scenario(
    seed: int,
    request_count: int = 36,
    time_horizon: int = 10,
    device_memory_bytes: int | None = None,
    shared_slot_capacity: int = 5,
    events: Iterable[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    raw_catalog, catalog, requests, normalized_events = generate_scenario(
        seed=seed,
        request_count=request_count,
        time_horizon=time_horizon,
        device_memory_bytes=device_memory_bytes,
        shared_slot_capacity=shared_slot_capacity,
        events=events,
    )
    return _execute_prepared(
        raw_catalog,
        catalog,
        requests,
        normalized_events,
        seed,
        time_horizon,
    )


def execute_custom(
    raw_catalog: dict[str, Any],
    catalog: Any,
    requests: list[Any],
    events: Iterable[dict[str, Any]] | None,
    seed: int,
) -> dict[str, Any]:
    from .generator import validate_events

    normalized_events = validate_events(events or [], catalog)
    time_horizon = max(
        [request.arrival_time for request in requests]
        + [event["time"] for event in normalized_events]
        + [0]
    )
    return _execute_prepared(
        raw_catalog,
        catalog,
        requests,
        normalized_events,
        seed,
        time_horizon,
    )
