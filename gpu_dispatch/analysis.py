"""Result assembly, violation attribution and conservation checks."""

from __future__ import annotations

from typing import Any

import numpy as np

from . import (
    CATEGORY_INSTANCE,
    CATEGORY_MEMORY,
    CATEGORY_PREEMPTION,
    BUSINESS_CODE_NO_FIT,
)
from .engine import SchedulerEngine


def _resource_integrity(engine: SchedulerEngine) -> dict[str, Any]:
    current_round = int(engine.state["current_round"])
    memory_caps = np.asarray(
        [int(instance["memory_capacity"]) for instance in engine.bundle["instances"]],
        dtype=np.int64,
    )
    compute_caps = np.asarray(
        [int(instance["compute_capacity"]) for instance in engine.bundle["instances"]],
        dtype=np.int64,
    )
    memory_slice = engine.memory_curve[:, :current_round]
    compute_slice = engine.compute_curve[:, :current_round]
    memory_over = np.argwhere(memory_slice > memory_caps[:, None])
    compute_over = np.argwhere(compute_slice > compute_caps[:, None])

    curve_mismatches: list[dict[str, Any]] = []
    for row in engine.state["curves"]:
        round_index = int(row["round"])
        for instance_row in row["instances"]:
            index = engine.instance_index[instance_row["instance_id"]]
            if int(engine.memory_curve[index, round_index]) != int(instance_row["memory_used"]):
                curve_mismatches.append(
                    {"round": round_index, "instance_id": instance_row["instance_id"], "field": "memory"}
                )
            if int(engine.compute_curve[index, round_index]) != int(instance_row["compute_used"]):
                curve_mismatches.append(
                    {"round": round_index, "instance_id": instance_row["instance_id"], "field": "compute"}
                )

    return {
        "ok": not memory_over.size and not compute_over.size and not curve_mismatches,
        "memory_capacity_violations": [
            {"instance_index": int(row[0]), "round": int(row[1])} for row in memory_over
        ],
        "compute_capacity_violations": [
            {"instance_index": int(row[0]), "round": int(row[1])} for row in compute_over
        ],
        "curve_matrix_mismatches": curve_mismatches,
        "checked_rounds": current_round,
    }


def build_conservation(engine: SchedulerEngine) -> dict[str, Any]:
    state = engine.state
    request_balance: list[dict[str, Any]] = []
    request_ok = True
    for request_id, request in engine.requests_by_id.items():
        assignments = [
            segment
            for segment in state["assignments"]
            if segment["request_id"] == request_id
        ]
        executed_slots = sum(int(segment["executed_slots"]) for segment in assignments)
        runtime = state["runtime"][request_id]
        remaining = int(runtime["remaining"])
        balanced = executed_slots + remaining == int(request["compute"])
        request_ok = request_ok and balanced
        request_balance.append(
            {
                "request_id": request_id,
                "initial_compute": int(request["compute"]),
                "executed_slots": executed_slots,
                "remaining": remaining,
                "assignment_count": len(assignments),
                "balanced": bool(balanced),
            }
        )

    instance_balance: list[dict[str, Any]] = []
    instance_ok = True
    current_round = int(state["current_round"])
    for instance in engine.bundle["instances"]:
        instance_id = instance["instance_id"]
        index = engine.instance_index[instance_id]
        curve_compute = int(engine.compute_curve[index, :current_round].sum())
        assignment_compute = sum(
            int(segment["executed_slots"])
            for segment in state["assignments"]
            if segment["instance_id"] == instance_id
        )
        curve_memory_slot_sum = int(engine.memory_curve[index, :current_round].sum())
        assignment_memory_slot_sum = sum(
            int(segment["memory_required"]) * int(segment["executed_slots"])
            for segment in state["assignments"]
            if segment["instance_id"] == instance_id
        )
        balanced = curve_compute == assignment_compute
        memory_balanced = curve_memory_slot_sum == assignment_memory_slot_sum
        instance_ok = instance_ok and balanced and memory_balanced
        instance_balance.append(
            {
                "instance_id": instance_id,
                "curve_compute_slot_units": curve_compute,
                "assignment_compute_slot_units": assignment_compute,
                "curve_memory_slot_units": curve_memory_slot_sum,
                "assignment_memory_slot_units": assignment_memory_slot_sum,
                "compute_balanced": bool(balanced),
                "memory_balanced": bool(memory_balanced),
                "memory_peak": int(engine.memory_curve[index, :current_round].max(initial=0)),
                "compute_peak": int(engine.compute_curve[index, :current_round].max(initial=0)),
                "memory_capacity": int(instance["memory_capacity"]),
                "compute_capacity": int(instance["compute_capacity"]),
            }
        )

    preemption_work_carried = sum(
        int(item["remaining_amount"]) for item in state["preemptions"]
    )
    recovery_work_observed = sum(
        int(item["remaining_at_recovery"]) for item in state["recoveries"]
    )
    integrity = _resource_integrity(engine)
    ok = request_ok and instance_ok and integrity["ok"]
    return {
        "ok": bool(ok),
        "request_work_balance": request_balance,
        "instance_allocation_balance": instance_balance,
        "preemption_remaining_work_total": preemption_work_carried,
        "recovery_remaining_work_total": recovery_work_observed,
        "resource_integrity": integrity,
        "rule": "executed slots + carried/remaining work must equal original compute",
    }


def _attribution_for_completed(
    engine: SchedulerEngine,
    request: dict[str, Any],
    completion: dict[str, Any],
) -> tuple[str, dict[str, Any]]:
    request_id = request["request_id"]
    recovery_records = [
        record
        for record in engine.state["recoveries"]
        if record["request_id"] == request_id
    ]
    negative_recoveries = [
        record for record in recovery_records if record["slack_at_recovery"] < 0
    ]
    if negative_recoveries:
        return CATEGORY_PREEMPTION, {
            "evidence_code": "RECOVERY_SLACK_NEGATIVE",
            "rule": "slack_at_recovery = deadline - recovery_round - remaining_work",
            "negative_recoveries": [
                {
                    "recovery_id": record["recovery_id"],
                    "preemption_id": record["preemption_id"],
                    "recovery_round": record["recovery_round"],
                    "instance_id": record["instance_id"],
                    "wait_before_recovery": record["wait_before_recovery"],
                    "remaining_at_recovery": record["remaining_at_recovery"],
                    "slack_at_recovery": record["slack_at_recovery"],
                }
                for record in negative_recoveries
            ],
            "preemption_ids": [
                item["preemption_id"]
                for item in engine.state["preemptions"]
                if item["request_id"] == request_id
            ],
        }

    runtime = engine.state["runtime"][request_id]
    first_start = runtime.get("first_start_round")
    queue_wait = None if first_start is None else int(first_start - request["arrival"])
    preemptions = [
        item
        for item in engine.state["preemptions"]
        if item["request_id"] == request_id
    ]
    return CATEGORY_INSTANCE, {
        "evidence_code": "GPU_INSTANCE_CAPACITY_CONTENTION",
        "rule": "Feasible version/memory matches exist, but shared compute/memory slots delayed execution",
        "arrival_round": request["arrival"],
        "first_start_round": first_start,
        "queue_wait_rounds": queue_wait,
        "completion_time": completion["completion_time"],
        "required_compute_slots": request["compute"],
        "preemption_count": len(preemptions),
        "preemption_ids": [item["preemption_id"] for item in preemptions],
        "feasible_instance_ids": engine.feasible_map.get(request_id, []),
    }


def build_violations(engine: SchedulerEngine) -> list[dict[str, Any]]:
    state = engine.state
    no_fit_by_id = {item["request_id"]: item for item in engine.bundle.get("no_fit", [])}
    violations: list[dict[str, Any]] = []

    for request_id, no_fit in no_fit_by_id.items():
        request = engine.requests_by_id[request_id]
        violations.append(
            {
                "request_id": request_id,
                "model_type": request["model_type"],
                "model_version": request["model_version"],
                "arrival": request["arrival"],
                "compute": request["compute"],
                "deadline": request["deadline"],
                "slack": request["slack"],
                "completion_time": None,
                "overdue_amount": None,
                "late": True,
                "scheduled": False,
                "reason_code": BUSINESS_CODE_NO_FIT,
                "category": no_fit["category"],
                "evidence": {
                    "evidence_code": no_fit["evidence_code"],
                    "detail": no_fit["evidence"],
                    "candidate_instance_ids": no_fit.get("candidate_instance_ids", []),
                    "memory_required": no_fit.get("memory_required", request["memory_required"]),
                    "largest_compatible_memory": no_fit.get("largest_compatible_memory"),
                },
            }
        )

    for request in engine.bundle["requests"]:
        request_id = request["request_id"]
        if request_id in no_fit_by_id:
            continue
        runtime = state["runtime"][request_id]
        completion = state["completions"].get(request_id)
        if completion is None:
            if state.get("finished") and runtime["status"] != "COMPLETED":
                violations.append(
                    {
                        "request_id": request_id,
                        "model_type": request["model_type"],
                        "model_version": request["model_version"],
                        "arrival": request["arrival"],
                        "compute": request["compute"],
                        "deadline": request["deadline"],
                        "slack": request["slack"],
                        "completion_time": None,
                        "overdue_amount": None,
                        "late": True,
                        "scheduled": False,
                        "reason_code": "UNFINISHED_AT_HORIZON",
                        "category": CATEGORY_INSTANCE,
                        "evidence": {
                            "evidence_code": "NO_COMPLETION_BEFORE_SIMULATION_HORIZON",
                            "horizon": state["horizon"],
                            "runtime_status": runtime["status"],
                        },
                    }
                )
            continue

        completion_time = int(completion["completion_time"])
        overdue = completion_time - int(request["deadline"])
        if overdue <= 0:
            continue
        category, evidence = _attribution_for_completed(engine, request, completion)
        violations.append(
            {
                "request_id": request_id,
                "model_type": request["model_type"],
                "model_version": request["model_version"],
                "arrival": request["arrival"],
                "compute": request["compute"],
                "deadline": request["deadline"],
                "slack": request["slack"],
                "completion_time": completion_time,
                "overdue_amount": int(overdue),
                "late": True,
                "scheduled": True,
                "reason_code": "DEADLINE_MISSED",
                "category": category,
                "evidence": evidence,
            }
        )

    # Quantified overdue records are strictly descending.  Unschedulable
    # E_NOFIT records have no completion/overdue scalar; keep them after the
    # ranked overdue list and also expose them in the separate no_fit section.
    unresolved = [item for item in violations if item["overdue_amount"] is None]
    overdue_items = [item for item in violations if item["overdue_amount"] is not None]
    unresolved.sort(key=lambda item: item["request_id"])
    overdue_items.sort(key=lambda item: (-int(item["overdue_amount"]), item["request_id"]))
    return overdue_items + unresolved


def build_result(engine: SchedulerEngine, *, run_id: str | None = None) -> dict[str, Any]:
    state = engine.state
    violations = build_violations(engine)
    conservation = build_conservation(engine)
    completions = [
        state["completions"][request_id]
        for request_id in sorted(state["completions"], key=lambda rid: (
            int(state["completions"][rid]["completion_time"]), rid
        ))
    ]
    category_counts = {
        CATEGORY_INSTANCE: 0,
        CATEGORY_MEMORY: 0,
        CATEGORY_PREEMPTION: 0,
    }
    for violation in violations:
        category_counts[violation["category"]] = category_counts.get(violation["category"], 0) + 1

    return {
        "meta": {
            "kernel": "gpu-dispatch-kernel",
            "schema_version": 1,
            "run_id": run_id or state.get("run_id", "in-memory"),
            "seed": engine.bundle.get("seed", 20261205),
            "time_convention": "integer slots; slot t is [t,t+1); completion at endpoint",
            "slack_formula": "deadline - arrival - compute",
            "memory_formula": "model_memory_coefficient * compute",
            "all_completed": bool(state.get("finished")),
            "stop_reason": state.get("stop_reason"),
            "committed_rounds": int(state["current_round"]),
        },
        "summary": {
            "raw_request_count": engine.bundle.get("raw_count", len(engine.bundle["requests"])),
            "merged_request_count": engine.bundle.get("merged_count", len(engine.bundle["requests"])),
            "valid_request_count": len(engine.requests_by_id),
            "diagnostic_count": len(engine.bundle.get("diagnostics", [])),
            "no_fit_count": len(engine.bundle.get("no_fit", [])),
            "completed_count": len(state["completions"]),
            "preemption_count": len(state["preemptions"]),
            "recovery_count": len(state["recoveries"]),
            "violation_count": len(violations),
            "violation_category_counts": category_counts,
            "conservation_ok": conservation["ok"],
            "resource_integrity_ok": conservation["resource_integrity"]["ok"],
        },
        "diagnostics": engine.bundle.get("diagnostics", []),
        "slack_order": [
            {
                "order": request["slack_order"],
                "request_id": request["request_id"],
                "model_type": request["model_type"],
                "model_label": request.get("model_label"),
                "model_version": request["model_version"],
                "arrival": request["arrival"],
                "compute": request["compute"],
                "deadline": request["deadline"],
                "slack": request["slack"],
                "memory_required": request["memory_required"],
                "preemptible": request["preemptible"],
            }
            for request in engine.bundle["requests"]
        ],
        "instances": engine.bundle["instances"],
        "feasibility_matches": engine.bundle["feasibility"],
        "no_fit": engine.bundle.get("no_fit", []),
        "assignments": state["assignments"],
        "occupancy_curve": state["curves"],
        "preemptions": state["preemptions"],
        "recoveries": state["recoveries"],
        "completions": completions,
        "violations": violations,
        "conservation": conservation,
        "request_runtime": state["runtime"],
    }


def canonical_comparison_payload(result: dict[str, Any]) -> dict[str, Any]:
    """Fields that must remain identical for full vs resumed execution."""
    keys = [
        "slack_order",
        "feasibility_matches",
        "no_fit",
        "assignments",
        "occupancy_curve",
        "preemptions",
        "recoveries",
        "completions",
        "violations",
        "conservation",
    ]
    return {key: result.get(key) for key in keys}
