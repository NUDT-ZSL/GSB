"""Independent replay audits for memory, residency and baseline checks."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .catalog import Catalog


def recompute_memory_curve(
    allocations: list[dict[str, Any]],
    times: list[int],
    device_memory_bytes: int,
) -> dict[str, Any]:
    by_time: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for allocation in sorted(allocations, key=lambda item: item["seq"]):
        by_time[allocation["time"]].append(allocation)

    usage = 0
    cursor = 0
    peak_overall = 0
    peak_time = times[0] if times else 0
    rows = []
    for time in times:
        start = usage
        peak = usage
        events = by_time.get(time, [])
        for allocation in events:
            cursor += 1
            if allocation["seq"] != cursor:
                raise ValueError("分配记录序号不连续")
            usage += allocation["delta_bytes"]
            if usage < 0:
                raise ValueError(f"时刻 {time} 显存复算出现负值")
            if usage > peak:
                peak = usage
                if peak > peak_overall:
                    peak_overall = peak
                    peak_time = time
        rows.append(
            {
                "time": time,
                "start_bytes": start,
                "peak_bytes": peak,
                "post_release_bytes": usage,
                "over_limit": peak > device_memory_bytes,
                "allocation_count": len(events),
            }
        )
    return {
        "rows": rows,
        "final_usage_bytes": usage,
        "peak_bytes": peak_overall,
        "peak_time": peak_time,
        "allocation_count": len(allocations),
    }


def compare_recomputed_curve(
    recorded_curve: list[dict[str, Any]],
    recomputed: dict[str, Any],
) -> dict[str, Any]:
    recorded_by_time = {row["time"]: row for row in recorded_curve}
    mismatches = []
    for row in recomputed["rows"]:
        recorded = recorded_by_time.get(row["time"])
        if recorded is None:
            mismatches.append(
                {"time": row["time"], "reason": "missing_recorded_time"}
            )
            continue
        checks = {
            "start_bytes": recorded["start_bytes"] == row["start_bytes"],
            "peak_bytes": recorded["peak_bytes"] == row["peak_bytes"],
            "post_release_bytes": (
                recorded["post_release_bytes"] == row["post_release_bytes"]
            ),
            "over_limit": recorded["over_limit"] == row["over_limit"],
        }
        if not all(checks.values()):
            mismatches.append(
                {
                    "time": row["time"],
                    "checks": checks,
                    "recorded": recorded,
                    "recomputed": row,
                }
            )
    return {
        "status": "PASS" if not mismatches else "FAIL",
        "mismatches": mismatches,
        "recomputed_peak_bytes": recomputed["peak_bytes"],
        "recomputed_peak_time": recomputed["peak_time"],
        "recomputed_final_usage_bytes": recomputed["final_usage_bytes"],
    }


def rebuild_residency_from_records(
    catalog: Catalog,
    lifecycle: list[dict[str, Any]],
    event_log: list[dict[str, Any]],
    final_residency: list[dict[str, Any]],
) -> dict[str, Any]:
    """Replay load/reclaim records and every event's after-snapshot."""

    free_slots = set(range(catalog.shared_slot_capacity))
    resident: dict[str, dict[str, Any]] = {}
    errors: list[dict[str, Any]] = []
    transitions_by_event: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for record in sorted(lifecycle, key=lambda item: item["seq"]):
        transitions_by_event[record["event_seq"]].append(record)

    event_snapshot_mismatches = []
    checked_snapshots = 0
    for event in sorted(event_log, key=lambda item: item["event_seq"]):
        event_seq = event["event_seq"]
        for transition in transitions_by_event.get(event_seq, []):
            group_id = transition["group_id"]
            slot = transition["slot"]
            if transition["action"] == "load":
                if group_id in resident:
                    errors.append(
                        {
                            "event_seq": event_seq,
                            "reason": "duplicate_load",
                            "group_id": group_id,
                        }
                    )
                    continue
                if slot not in free_slots:
                    errors.append(
                        {
                            "event_seq": event_seq,
                            "reason": "slot_not_free",
                            "slot": slot,
                            "group_id": group_id,
                        }
                    )
                    continue
                free_slots.remove(slot)
                resident[group_id] = {
                    "slot": slot,
                    "parameter_bytes": transition["parameter_bytes"],
                    "ref_count": transition["ref_count"],
                }
            elif transition["action"] == "reclaim":
                if group_id not in resident:
                    errors.append(
                        {
                            "event_seq": event_seq,
                            "reason": "reclaim_missing_group",
                            "group_id": group_id,
                        }
                    )
                    continue
                if resident[group_id]["slot"] != slot:
                    errors.append(
                        {
                            "event_seq": event_seq,
                            "reason": "reclaim_slot_mismatch",
                            "group_id": group_id,
                            "expected_slot": resident[group_id]["slot"],
                            "recorded_slot": slot,
                        }
                    )
                free_slots.add(slot)
                del resident[group_id]
            else:
                errors.append(
                    {
                        "event_seq": event_seq,
                        "reason": "unknown_lifecycle_action",
                        "action": transition["action"],
                    }
                )

        active_versions = set(event["after"]["active_versions"])
        for group_id in resident:
            resident[group_id]["ref_count"] = catalog.active_ref_count(
                group_id, active_versions
            )
        expected_state = sorted(
            (
                {
                    "group_id": group_id,
                    "slot": entry["slot"],
                    "ref_count": entry["ref_count"],
                }
                for group_id, entry in resident.items()
            ),
            key=lambda item: item["group_id"],
        )
        actual_state = sorted(
            (
                {
                    "group_id": row["group_id"],
                    "slot": row["slot"],
                    "ref_count": row["ref_count"],
                }
                for row in event["after"]["resident_shared"]
            ),
            key=lambda item: item["group_id"],
        )
        checked_snapshots += 1
        if expected_state != actual_state:
            event_snapshot_mismatches.append(
                {
                    "event_seq": event_seq,
                    "event_id": event["event_id"],
                    "expected": expected_state,
                    "recorded": actual_state,
                }
            )

    final_rebuilt = sorted(
        (
            {
                "group_id": group_id,
                "slot": entry["slot"],
                "parameter_bytes": entry["parameter_bytes"],
                "ref_count": entry["ref_count"],
            }
            for group_id, entry in resident.items()
        ),
        key=lambda item: item["group_id"],
    )
    final_recorded = sorted(
        (
            {
                "group_id": row["group_id"],
                "slot": row["slot"],
                "parameter_bytes": row["parameter_bytes"],
                "ref_count": row["ref_count"],
            }
            for row in final_residency
        ),
        key=lambda item: item["group_id"],
    )
    final_match = final_rebuilt == final_recorded
    status = (
        "PASS"
        if not errors
        and not event_snapshot_mismatches
        and final_match
        else "FAIL"
    )
    return {
        "status": status,
        "lifecycle_record_count": len(lifecycle),
        "checked_snapshot_count": checked_snapshots,
        "replay_errors": errors,
        "event_snapshot_mismatches": event_snapshot_mismatches,
        "final_match": final_match,
        "rebuilt_final_residency": final_rebuilt,
        "recorded_final_residency": final_recorded,
    }


def audit_run(
    result: dict[str, Any], baseline_comparison: dict[str, Any]
) -> dict[str, Any]:
    catalog: Catalog = result["catalog"]
    times = [row["time"] for row in result["memory_curve"]]
    recomputed = recompute_memory_curve(
        result["allocations"], times, catalog.device_memory_bytes
    )
    curve_comparison = compare_recomputed_curve(
        result["memory_curve"], recomputed
    )
    residency_rebuild = rebuild_residency_from_records(
        catalog,
        result["shared_lifecycle"],
        result["event_log"],
        result["final_residency"],
    )

    peak_bytes = recomputed["peak_bytes"]
    peak_within_limit = peak_bytes <= catalog.device_memory_bytes
    slot_audit = result["slot_refcount_audit"]
    executed_ids = {
        record["request_id"] for record in result["execution_records"]
    }
    final_executed_ids = {
        request_id
        for request_id, decision in result[
            "final_decision_by_request"
        ].items()
        if decision["status"] == "EXECUTE"
    }
    execution_decision_match = executed_ids == final_executed_ids
    all_requests_final = len(result["final_decision_by_request"]) == len(
        result["requests"]
    )
    execution_outputs_complete = all(
        record.get("output_summary") is not None
        for record in result["execution_records"]
    )

    checks = {
        "allocation_curve_replay": curve_comparison["status"] == "PASS",
        "peak_within_device_limit": peak_within_limit,
        "residency_record_replay": residency_rebuild["status"] == "PASS",
        "slot_refcount_consistency": slot_audit["status"] == "PASS",
        "zero_reference_residue_absent": not slot_audit[
            "zero_ref_residents"
        ],
        "all_requests_have_final_decision": all_requests_final,
        "execution_records_match_final_decisions": execution_decision_match,
        "execution_outputs_complete": execution_outputs_complete,
        "baseline_selection_and_output_match": baseline_comparison[
            "all_match"
        ],
    }
    status = "PASS" if all(checks.values()) else "FAIL"
    return {
        "status": status,
        "checks": checks,
        "allocation_curve": {
            **curve_comparison,
            "peak_bytes": peak_bytes,
            "peak_time": recomputed["peak_time"],
            "device_memory_bytes": catalog.device_memory_bytes,
            "headroom_bytes": catalog.device_memory_bytes - peak_bytes,
        },
        "residency_rebuild": residency_rebuild,
        "slot_refcount_audit": slot_audit,
        "baseline": {
            "all_match": baseline_comparison["all_match"],
            "checked_request_count": baseline_comparison[
                "checked_request_count"
            ],
            "first_mismatch": baseline_comparison["first_mismatch"],
        },
        "allocation_signed_sum_bytes": sum(
            allocation["delta_bytes"] for allocation in result["allocations"]
        ),
        "final_memory_bytes": result["total_memory_bytes"],
    }
