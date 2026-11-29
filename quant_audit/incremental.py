"""Event-scoped calibration assignment and incremental/full comparison."""

from __future__ import annotations

from typing import Any

from .io_utils import first_difference


def initial_calibration_by_section(
    calibration_sets: list[dict[str, Any]],
) -> dict[str, str]:
    grouped: dict[str, list[dict[str, Any]]] = {}
    for calibration_set in calibration_sets:
        grouped.setdefault(calibration_set["section_id"], []).append(calibration_set)
    initial = {}
    for section_id, sets in grouped.items():
        sets_sorted = sorted(
            sets,
            key=lambda item: (
                item.get("valid_from_tick", 0),
                item.get("version", 1),
                item["calibration_set_id"],
            ),
        )
        initial[section_id] = sets_sorted[0]["calibration_set_id"]
    return initial


def full_assignments(
    requests: list[dict[str, Any]],
    calibration_sets: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> dict[str, str | None]:
    initial = initial_calibration_by_section(calibration_sets)
    ordered_events = sorted(
        events, key=lambda item: (item["tick"], item["event_id"])
    )
    assignments: dict[str, str | None] = {}
    for request in requests:
        selected = initial.get(request["section_id"])
        for event in ordered_events:
            if event["tick"] > request["arrival_tick"]:
                break
            if event["section_id"] != request["section_id"]:
                continue
            if event["kind"] == "medium_batch_switch":
                if request["medium_batch"] == event["new_medium_batch"]:
                    selected = event["calibration_set_id"]
            elif event["kind"] == "calibration_update":
                if request["medium_batch"] == event["medium_batch"]:
                    selected = event["calibration_set_id"]
        assignments[request["request_id"]] = selected
    return assignments


def baseline_assignments(
    requests: list[dict[str, Any]],
    calibration_sets: list[dict[str, Any]],
) -> dict[str, str | None]:
    initial = initial_calibration_by_section(calibration_sets)
    return {
        request["request_id"]: initial.get(request["section_id"])
        for request in requests
    }


def event_closure(
    event: dict[str, Any],
    requests: list[dict[str, Any]],
) -> list[str]:
    affected = []
    for request in requests:
        if request["section_id"] != event["section_id"]:
            continue
        if request["arrival_tick"] < event["tick"]:
            continue
        if event["kind"] == "medium_batch_switch":
            if request["medium_batch"] != event["new_medium_batch"]:
                continue
        elif event["kind"] == "calibration_update":
            if request["medium_batch"] != event["medium_batch"]:
                continue
        affected.append(request["request_id"])
    return sorted(affected)


def incremental_assignments(
    requests: list[dict[str, Any]],
    calibration_sets: list[dict[str, Any]],
    events: list[dict[str, Any]],
) -> tuple[
    dict[str, str | None],
    list[dict[str, Any]],
    set[str],
]:
    assignments = baseline_assignments(requests, calibration_sets)
    request_by_id = {request["request_id"]: request for request in requests}
    event_runs = []
    recomputed: set[str] = set()
    for event in sorted(events, key=lambda item: (item["tick"], item["event_id"])):
        closure = event_closure(event, requests)
        for request_id in closure:
            assignments[request_id] = event["calibration_set_id"]
        recomputed.update(closure)
        event_runs.append(
            {
                "event_id": event["event_id"],
                "kind": event["kind"],
                "tick": event["tick"],
                "section_id": event["section_id"],
                "calibration_set_id": event["calibration_set_id"],
                "affected_request_count": len(closure),
                "affected_request_ids": closure,
                "affected_batches": sorted(
                    {
                        request_by_id[request_id]["medium_batch"]
                        for request_id in closure
                    }
                ),
                "closure_rule": (
                    "same section, arrival_tick >= event.tick, "
                    + (
                        "and medium_batch == new_medium_batch"
                        if event["kind"] == "medium_batch_switch"
                        else "and medium_batch == event.medium_batch"
                    )
                ),
            }
        )
    return assignments, event_runs, recomputed


def compare_result_maps(
    incremental: dict[str, dict[str, Any]],
    full: dict[str, dict[str, Any]],
    request_order: list[str],
) -> dict[str, Any]:
    matches = 0
    for request_id in request_order:
        left = incremental.get(request_id)
        right = full.get(request_id)
        if left is None or right is None:
            return {
                "consistent": False,
                "compared_request_count": len(request_order),
                "matched_request_count": matches,
                "first_mismatch": {
                    "request_id": request_id,
                    "cause": "request result missing from one path",
                },
            }
        diff = first_difference(left, right)
        if diff is not None:
            return {
                "consistent": False,
                "compared_request_count": len(request_order),
                "matched_request_count": matches,
                "first_mismatch": {
                    "request_id": request_id,
                    "cause": (
                        f"field {diff['path']} differs: "
                        f"incremental={diff['left']!r}, full={diff['right']!r}"
                    ),
                    "field": diff["path"],
                    "incremental_value": diff["left"],
                    "full_value": diff["right"],
                },
            }
        matches += 1
    return {
        "consistent": True,
        "compared_request_count": len(request_order),
        "matched_request_count": matches,
        "first_mismatch": None,
    }


def build_incremental_report(
    requests: list[dict[str, Any]],
    events: list[dict[str, Any]],
    event_runs: list[dict[str, Any]],
    incremental_results: dict[str, dict[str, Any]],
    full_results: dict[str, dict[str, Any]],
    recomputed: set[str],
) -> dict[str, Any]:
    request_order = sorted(request["request_id"] for request in requests)
    full_order = sorted(request["request_id"] for request in requests)
    final_comparison = compare_result_maps(
        incremental_results, full_results, full_order
    )
    per_event = []
    for event_run in event_runs:
        closure = event_run["affected_request_ids"]
        comparison = event_run.get("comparison_at_event")
        if comparison is None:
            comparison = compare_result_maps(
                incremental_results, full_results, closure
            )
        per_event.append({**event_run, "comparison_to_full": comparison})
    return {
        "mode": "baseline_inference_then_event_closure_recompute",
        "event_count": len(events),
        "events_received": sorted(
            [
                {
                    "event_id": event["event_id"],
                    "kind": event["kind"],
                    "tick": event["tick"],
                    "section_id": event["section_id"],
                    "calibration_set_id": event["calibration_set_id"],
                }
                for event in events
            ],
            key=lambda item: (item["tick"], item["event_id"]),
        ),
        "baseline_inference_count": len(requests),
        "event_runs": per_event,
        "incremental_recomputed_request_count": len(recomputed),
        "reused_request_count": len(requests) - len(recomputed),
        "full_inference_count": len(requests),
        "request_order_compared": request_order,
        "final_comparison": final_comparison,
        "consistent": final_comparison["consistent"],
        "first_mismatch": final_comparison["first_mismatch"],
    }

