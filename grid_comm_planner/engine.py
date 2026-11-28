"""Deterministic path planning, contention arbitration, switching and SLA."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .health import build_health
from .model import FlowModel, NormalizedProject
from .selection import (
    backup_candidates,
    base_eligibility,
    candidate_state_summary,
    current_capacity,
    first_hop_difference,
    snapshot_metrics,
)
from .util import clone, round6


EPSILON = 1e-9


def is_active(flow: FlowModel, time_value: float) -> bool:
    return float(flow.start_time) - EPSILON <= time_value <= float(flow.end_time) + EPSILON


def _flow_shell(flow: FlowModel) -> dict[str, Any]:
    return {
        "flow_id": flow.id,
        "priority": flow.priority,
        "flow_type": flow.flow_type,
        "supply_office_id": flow.supply_office_id,
        "five_tuple": clone(flow.five_tuple),
        "candidate_path_ids": list(flow.candidate_path_ids),
        "bandwidth_mbps": round6(flow.bandwidth_mbps),
        "max_latency_ms": round6(flow.max_latency_ms),
        "start_time": round6(flow.start_time),
        "end_time": round6(flow.end_time),
        "per_time": [],
        "switches": [],
        "unreachable": [],
        "flapping": {
            "is_flapping": False,
            "switch_times": [],
            "windows": [],
            "candidate_paths": [],
        },
    }


def _score_map(details: dict[str, dict[str, Any]], path_ids: Iterable[str]) -> dict[str, Any]:
    return {
        path_id: details[path_id]["weighted_score"]
        for path_id in path_ids
        if path_id in details
    }


def _candidate_order(
    *,
    preferred: str | None,
    previous_actual: str | None,
    previous_backup: str | None,
    base_eligible: list[str],
    details: dict[str, dict[str, Any]],
    failback: bool,
) -> list[str]:
    order: list[str] = []

    def append(path_id: str | None) -> None:
        if path_id and path_id in base_eligible and path_id not in order:
            order.append(path_id)

    if previous_actual is not None:
        if failback:
            append(preferred)
            append(previous_actual)
        elif previous_actual in base_eligible:
            append(previous_actual)
        else:
            append(previous_backup)
            append(preferred)
    else:
        append(preferred)

    alternatives = sorted(
        base_eligible,
        key=lambda path_id: (
            details[path_id]["balance_adjusted_cost"]
            if details[path_id].get("balance_adjusted_cost") is not None
            else float("inf"),
            details[path_id]["weighted_score"]
            if details[path_id].get("weighted_score") is not None
            else float("inf"),
            path_id,
        ),
    )
    for path_id in alternatives:
        append(path_id)
    return order


def _state_of(snapshot: dict[str, Any]) -> str:
    return str(snapshot.get("state", "unknown"))


def _selection_reason(
    *,
    previous_active: bool,
    previous_actual: str | None,
    selected: str | None,
    preferred: str | None,
    previous_backup: str | None,
    failback: bool,
    preferred_capacity_shortfall: bool,
    previous_snapshot: dict[str, Any] | None,
    base_eligible: list[str],
    anchor_primary: str | None,
) -> str:
    if selected is None:
        if not base_eligible:
            return "unreachable_no_available_candidate"
        return "unreachable_capacity_exhausted"
    if not previous_active:
        if preferred_capacity_shortfall and selected != preferred:
            return "initial_selection_contention_reroute"
        return "initial_selection"
    if previous_actual is None:
        return "route_restored"
    if selected == previous_actual:
        return "hold_current_path"
    if anchor_primary is not None and selected == anchor_primary:
        return "failback_primary_recovered"
    if failback:
        return "failback_primary_recovered"
    if previous_snapshot is not None and _state_of(previous_snapshot) == "down":
        if selected == previous_backup:
            return "backup_activation_after_primary_fault"
        return "primary_fault_reroute"
    if previous_snapshot is not None and _state_of(previous_snapshot) == "degraded":
        if selected == previous_backup:
            return "backup_activation_after_primary_degraded"
        return "primary_degraded_reroute"
    if preferred_capacity_shortfall and selected != preferred:
        return "contention_balance_reroute"
    if selected == preferred:
        return "preferred_primary_available"
    return "deterministic_reroute"


def _process_flow_at_time(
    project: NormalizedProject,
    flow: FlowModel,
    time_value: float,
    snapshots: dict[str, dict[str, Any]],
    loads_mbps: dict[str, float],
    runtime: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    details: dict[str, dict[str, Any]] = {}
    for path_id in dict.fromkeys(flow.candidate_path_ids):
        path = project.paths.get(path_id)
        if path is None:
            continue
        details[path_id] = candidate_state_summary(
            path_id,
            path,
            snapshots[path_id],
            flow,
            project.policy,
            allocated_before_mbps=loads_mbps.get(path_id, 0.0),
        )

    base_eligible = [
        path_id
        for path_id, detail in details.items()
        if detail["eligible"]
    ]
    base_eligible.sort(
        key=lambda path_id: (
            details[path_id]["weighted_score"]
            if details[path_id]["weighted_score"] is not None
            else float("inf"),
            path_id,
        )
    )
    score_map = _score_map(details, base_eligible)
    preferred = base_eligible[0] if base_eligible else None

    planned_backup = None
    if preferred is not None:
        planned_backups = backup_candidates(
            preferred,
            base_eligible,
            score_map,
            project.paths,
            project.policy,
        )
        planned_backup = planned_backups[0] if planned_backups else None

    previous_active = bool(runtime.get("last_active"))
    previous_actual = runtime.get("actual") if previous_active else None
    previous_backup = runtime.get("backup") if previous_active else None
    previous_snapshot = snapshots.get(previous_actual) if previous_actual else None

    preferred_capacity_shortfall = False
    preferred_detail = details.get(preferred) if preferred else None
    if preferred_detail is not None:
        preferred_capacity_shortfall = not preferred_detail["capacity_eligible"]

    recovery_count = int(runtime.get("recovery_count", 0))
    anchor_primary = runtime.get("anchor_primary")
    if previous_actual is None or preferred is None or previous_actual == preferred:
        recovery_count = 0
    elif (
        preferred == anchor_primary
        and preferred_detail is not None
        and preferred_detail["capacity_eligible"]
    ):
        recovery_count += 1
    else:
        recovery_count = 0

    failback = bool(
        previous_actual is not None
        and preferred is not None
        and preferred == anchor_primary
        and previous_actual != preferred
        and project.policy["failback_enabled"]
        and recovery_count >= project.policy["failback_stable_ticks"]
        and preferred_detail is not None
        and preferred_detail["capacity_eligible"]
    )

    order = _candidate_order(
        preferred=preferred,
        previous_actual=previous_actual,
        previous_backup=previous_backup,
        base_eligible=base_eligible,
        details=details,
        failback=failback,
    )
    selected = None
    selected_detail = None
    for path_id in order:
        detail = details[path_id]
        if detail["capacity_eligible"]:
            selected = path_id
            selected_detail = detail
            break

    if selected is not None:
        loads_mbps[selected] = loads_mbps.get(selected, 0.0) + float(flow.bandwidth_mbps)

    actual_backup = None
    backup_detail = None
    if selected is not None:
        backups = backup_candidates(
            selected,
            base_eligible,
            score_map,
            project.paths,
            project.policy,
        )
        actual_backup = backups[0] if backups else None
        if actual_backup is not None:
            backup_detail = details.get(actual_backup)

    primary_path = project.paths.get(selected) if selected else None
    backup_path = project.paths.get(actual_backup) if actual_backup else None
    hop_diff = first_hop_difference(
        primary_path,
        backup_path,
        backup_rule=project.policy["backup_rule"],
    )
    reason = _selection_reason(
        previous_active=previous_active,
        previous_actual=previous_actual,
        selected=selected,
        preferred=preferred,
        previous_backup=previous_backup,
        failback=failback,
        preferred_capacity_shortfall=preferred_capacity_shortfall,
        previous_snapshot=previous_snapshot,
        base_eligible=base_eligible,
        anchor_primary=anchor_primary,
    )

    trigger_event_ids = set()
    for path_id in (previous_actual, preferred, selected, actual_backup):
        if path_id and path_id in snapshots:
            trigger_event_ids.update(snapshots[path_id].get("event_ids", []))
    trigger_event_ids = sorted(trigger_event_ids)

    state_changed = previous_active and selected != previous_actual
    switch_record = None
    if state_changed:
        switch_record = {
            "time": round6(time_value),
            "flow_id": flow.id,
            "priority": flow.priority,
            "from_path_id": previous_actual,
            "to_path_id": selected,
            "reason": reason,
            "trigger_event_ids": trigger_event_ids,
        }

    unreachable_record = None
    if selected is None and (not previous_active or previous_actual is not None):
        unreachable_record = {
            "time": round6(time_value),
            "flow_id": flow.id,
            "priority": flow.priority,
            "from_path_id": previous_actual,
            "reason": reason,
            "trigger_event_ids": trigger_event_ids,
            "candidate_path_ids": list(flow.candidate_path_ids),
        }

    contention_resolution = None
    if preferred is not None and preferred_capacity_shortfall:
        contention_resolution = {
            "contended_path_id": preferred,
            "requested_mbps": round6(flow.bandwidth_mbps),
            "remaining_before_mbps": preferred_detail["remaining_before_mbps"]
            if preferred_detail
            else 0,
            "resolution": (
                "rerouted" if selected not in (None, preferred) else "unreachable"
            ),
            "to_path_id": selected,
            "rule": "priority_then_flow_id_then_path_score",
        }

    candidate_scores = sorted(
        details.values(),
        key=lambda detail: (
            detail["weighted_score"] is None,
            detail["weighted_score"]
            if detail["weighted_score"] is not None
            else float("inf"),
            detail["path_id"],
        ),
    )
    selected_score = selected_detail["weighted_score"] if selected_detail else None
    entry = {
        "time": round6(time_value),
        "active": True,
        "status": (
            "allocated"
            if selected is not None
            else "unreachable"
        ),
        "reachable": selected is not None,
        "preferred_path_id": preferred,
        "primary_path_id": selected,
        "selected_path_id": selected,
        "backup_path_id": actual_backup,
        "planned_backup_path_id": planned_backup,
        "score": selected_score,
        "weighted_score": selected_score,
        "allocated_mbps": round6(flow.bandwidth_mbps) if selected is not None else 0,
        "selection_basis": {
            "orientation": "lower_is_better",
            "formula": "weighted_latency_loss_bandwidth_cost",
            "weights": project.policy["score_weights"],
            "tie_break": "weighted_score_then_path_id",
            "preferred_path_id": preferred,
            "selected_path_id": selected,
            "reason": reason,
            "candidate_paths": candidate_scores,
        },
        "backup": {
            "path_id": actual_backup,
            "planned_for_preferred_path_id": planned_backup,
            "currently_capacity_feasible": bool(
                backup_detail is not None and backup_detail["capacity_eligible"]
            ),
            "available_bandwidth_mbps": (
                None
                if backup_detail is None
                else backup_detail["metrics"]["available_bandwidth_mbps"]
                if backup_detail["metrics"]
                else None
            ),
            "rule": project.policy["backup_rule"],
        },
        "first_hop_difference": hop_diff,
        "switch": state_changed,
        "switch_from_path_id": previous_actual if state_changed else None,
        "switch_reason": reason,
        "trigger_event_ids": trigger_event_ids,
        "preferred_capacity_shortfall": preferred_capacity_shortfall,
        "contention_resolution": contention_resolution,
    }
    runtime["recovery_count"] = recovery_count
    if anchor_primary is None:
        anchor_primary = preferred or selected
    elif not previous_active:
        anchor_primary = preferred or selected
    runtime["anchor_primary"] = anchor_primary
    runtime["last_active"] = True
    runtime["actual"] = selected
    runtime["backup"] = actual_backup
    runtime["previous_snapshot"] = snapshots.get(selected) if selected else None
    return entry, {
        "switch": switch_record,
        "unreachable": unreachable_record,
        "preferred": preferred,
        "selected": selected,
        "backup": actual_backup,
    }


def _inactive_entry(time_value: float) -> dict[str, Any]:
    return {
        "time": round6(time_value),
        "active": False,
        "status": "inactive",
        "reachable": False,
        "preferred_path_id": None,
        "primary_path_id": None,
        "selected_path_id": None,
        "backup_path_id": None,
        "planned_backup_path_id": None,
        "score": None,
        "weighted_score": None,
        "allocated_mbps": 0,
        "switch": False,
        "switch_reason": None,
    }


def _build_path_load_entry(
    path_id: str,
    project: NormalizedProject,
    snapshot: dict[str, Any],
    allocated: float,
    flow_ids: list[str],
) -> dict[str, Any]:
    path = project.paths[path_id]
    metrics = snapshot_metrics(snapshot)
    capacity = current_capacity(path, snapshot)
    remaining = max(0.0, capacity - allocated)
    return {
        "state": snapshot.get("state", "unknown"),
        "operator_id": path.operator_id,
        "first_hop": path.first_hop,
        "capacity_mbps": round6(capacity),
        "measured_available_bandwidth_mbps": (
            None
            if metrics is None
            else round6(float(metrics["available_bandwidth_mbps"]))
        ),
        "allocated_mbps": round6(allocated),
        "remaining_mbps": round6(remaining),
        "utilization": round6(allocated / capacity) if capacity > 0 else 0.0,
        "flow_ids": sorted(flow_ids),
    }


def _build_contention_records(
    time_value: float,
    active_flow_ids: list[str],
    entries: dict[str, dict[str, Any]],
    project: NormalizedProject,
    time_loads: dict[str, dict[str, Any]],
) -> list[dict[str, Any]]:
    grouped: dict[str, list[str]] = defaultdict(list)
    for flow_id in active_flow_ids:
        preferred = entries[flow_id].get("preferred_path_id")
        if preferred:
            grouped[preferred].append(flow_id)
    records = []
    for path_id in sorted(grouped):
        flow_ids = grouped[path_id]
        if len(flow_ids) < 2:
            continue
        shortfall_flows = [
            flow_id
            for flow_id in flow_ids
            if entries[flow_id].get("preferred_capacity_shortfall")
        ]
        if not shortfall_flows:
            continue
        flow_ids = sorted(
            flow_ids,
            key=lambda flow_id: (
                project.flows[flow_id].priority,
                flow_id,
            ),
        )
        requested = sum(
            float(project.flows[flow_id].bandwidth_mbps) for flow_id in flow_ids
        )
        allocated = sum(
            float(project.flows[flow_id].bandwidth_mbps)
            for flow_id in flow_ids
            if entries[flow_id].get("selected_path_id") == path_id
        )
        load = time_loads[path_id]
        arbitration = []
        rerouted = []
        unreachable = []
        for flow_id in flow_ids:
            entry = entries[flow_id]
            selected = entry.get("selected_path_id")
            if selected == path_id:
                decision = "allocated_on_preferred"
            elif selected is None:
                decision = "unreachable"
                unreachable.append(
                    {
                        "flow_id": flow_id,
                        "priority": project.flows[flow_id].priority,
                        "reason": entry.get("switch_reason"),
                    }
                )
            else:
                decision = "rerouted"
                rerouted.append(
                    {
                        "flow_id": flow_id,
                        "priority": project.flows[flow_id].priority,
                        "to_path_id": selected,
                    }
                )
            arbitration.append(
                {
                    "flow_id": flow_id,
                    "priority": project.flows[flow_id].priority,
                    "requested_mbps": round6(project.flows[flow_id].bandwidth_mbps),
                    "decision": decision,
                    "selected_path_id": selected,
                }
            )
        records.append(
            {
                "time": round6(time_value),
                "path_id": path_id,
                "capacity_mbps": load["capacity_mbps"],
                "state": load["state"],
                "requested_mbps": round6(requested),
                "allocated_on_preferred_mbps": round6(allocated),
                "remaining_mbps": load["remaining_mbps"],
                "contender_flow_ids": flow_ids,
                "arbitration_order": arbitration,
                "rerouted": rerouted,
                "unreachable": unreachable,
                "rule": "priority_ascending_then_flow_id_ascending_then_balance_alternative",
            }
        )
    return records


def _flapping_summary(
    project: NormalizedProject,
    flow: FlowModel,
    flow_result: dict[str, Any],
) -> dict[str, Any]:
    switch_records = flow_result.get("switches", [])
    path_switch_times = sorted(
        float(record["time"])
        for record in switch_records
        if record.get("from_path_id") is not None
        and record.get("to_path_id") is not None
    )
    window = float(project.policy["stability_window"])
    threshold = int(project.policy["flap_switch_threshold"])
    windows = []
    max_switches = 0
    for start in path_switch_times:
        times = [value for value in path_switch_times if start - EPSILON <= value <= start + window + EPSILON]
        max_switches = max(max_switches, len(times))
        if len(times) >= threshold:
            windows.append(
                {
                    "window_start": round6(start),
                    "window_end": round6(start + window),
                    "switch_times": [round6(value) for value in times],
                    "switch_count": len(times),
                }
            )
    active_entries = [
        entry for entry in flow_result.get("per_time", []) if entry.get("active")
    ]
    candidate_paths = []
    if active_entries:
        latest = active_entries[-1]
        for candidate in latest.get("selection_basis", {}).get("candidate_paths", []):
            candidate_paths.append(
                {
                    "path_id": candidate["path_id"],
                    "state": candidate["state"],
                    "first_hop": candidate["first_hop"],
                    "weighted_score": candidate["weighted_score"],
                    "eligible": candidate["eligible"],
                    "capacity_eligible": candidate["capacity_eligible"],
                    "reason": candidate["reason"],
                }
            )
    return {
        "is_flapping": bool(windows),
        "window": round6(window),
        "switch_threshold": threshold,
        "switch_times": [round6(value) for value in path_switch_times],
        "max_switches_in_window": max_switches,
        "windows": windows,
        "candidate_paths": candidate_paths,
        "explanation": (
            "稳定窗口内切换次数达到频繁切换阈值"
            if windows
            else "稳定窗口内切换次数未达到频繁切换阈值"
        ),
    }


def _selection_overview(flow_result: dict[str, Any]) -> dict[str, Any]:
    active_entries = [
        entry for entry in flow_result.get("per_time", []) if entry.get("active")
    ]
    if not active_entries:
        return {
            "initial": None,
            "latest": None,
            "distinct_primary_path_ids": [],
            "switch_count": len(flow_result.get("switches", [])),
        }

    def concise(entry: dict[str, Any]) -> dict[str, Any]:
        return {
            "time": entry["time"],
            "preferred_path_id": entry.get("preferred_path_id"),
            "primary_path_id": entry.get("primary_path_id"),
            "backup_path_id": entry.get("backup_path_id"),
            "planned_backup_path_id": entry.get("planned_backup_path_id"),
            "reachable": entry.get("reachable"),
            "weighted_score": entry.get("weighted_score"),
            "first_hop_difference": clone(entry.get("first_hop_difference")),
            "candidate_paths": clone(
                entry.get("selection_basis", {}).get("candidate_paths", [])
            ),
        }

    return {
        "initial": concise(active_entries[0]),
        "latest": concise(active_entries[-1]),
        "distinct_primary_path_ids": sorted(
            {
                entry["primary_path_id"]
                for entry in active_entries
                if entry.get("primary_path_id") is not None
            }
        ),
        "switch_count": len(flow_result.get("switches", [])),
    }


def _event_impacts(
    project: NormalizedProject,
    time_value: float,
    current_entries: dict[str, dict[str, Any]],
    before_runtime: dict[str, dict[str, Any]],
    active_flow_ids: list[str],
) -> list[dict[str, Any]]:
    events = [
        event
        for event in project.events
        if abs(float(event.time) - float(time_value)) <= EPSILON
    ]
    impacts = []
    for event in sorted(events, key=lambda item: (item.id, item.index)):
        affected = set()
        active_affected = set()
        switched = []
        unreachable = []
        active_set = set(active_flow_ids)
        for flow_id in sorted(project.flows):
            flow = project.flows[flow_id]
            if float(flow.end_time) + EPSILON < float(time_value):
                continue
            entry = current_entries.get(flow_id, {})
            before = before_runtime.get(flow_id, {})
            related = (
                event.path_id in flow.candidate_path_ids
                or before.get("actual") == event.path_id
                or before.get("backup") == event.path_id
                or entry.get("selected_path_id") == event.path_id
                or entry.get("backup_path_id") == event.path_id
                or entry.get("preferred_path_id") == event.path_id
            )
            if not related:
                continue
            affected.add(flow_id)
            if flow_id not in active_set:
                continue
            active_affected.add(flow_id)
            if before.get("last_active") and entry.get("selected_path_id") != before.get("actual"):
                switched.append(flow_id)
            if entry.get("selected_path_id") is None:
                unreachable.append(flow_id)
        impacts.append(
            {
                "time": round6(time_value),
                "event_id": event.id,
                "type": event.kind,
                "path_id": event.path_id,
                "reason": event.reason,
                "affected_flow_ids": sorted(affected),
                "active_affected_flow_ids": sorted(active_affected),
                "switched_flow_ids": sorted(switched),
                "unreachable_flow_ids": sorted(unreachable),
            }
        )
    return impacts


def _collect_switches(flow_results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    records = []
    for flow_id in sorted(flow_results):
        records.extend(clone(flow_results[flow_id].get("switches", [])))
    return sorted(
        records,
        key=lambda record: (
            float(record["time"]),
            str(record["flow_id"]),
            "" if record.get("to_path_id") is None else str(record.get("to_path_id")),
        ),
    )


def _collect_unreachable(flow_results: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    records = []
    for flow_id in sorted(flow_results):
        records.extend(clone(flow_results[flow_id].get("unreachable", [])))
    return sorted(
        records,
        key=lambda record: (float(record["time"]), str(record["flow_id"])),
    )


def _summary(
    project: NormalizedProject,
    health: dict[str, dict[str, Any]],
    flow_results: dict[str, dict[str, Any]],
    path_loads: list[dict[str, Any]],
    contention_records: list[dict[str, Any]],
) -> dict[str, Any]:
    state_totals = {"available": 0, "degraded": 0, "down": 0, "unknown": 0}
    transition_count = 0
    for item in health.values():
        transition_count += len(item["sample_transitions"])
        for entry in item["trajectory"]:
            state_totals[entry["state"]] = state_totals.get(entry["state"], 0) + 1
    switch_count = sum(len(result.get("switches", [])) for result in flow_results.values())
    unreachable_count = sum(
        len(result.get("unreachable", [])) for result in flow_results.values()
    )
    flapping_flow_ids = sorted(
        flow_id
        for flow_id, result in flow_results.items()
        if result.get("flapping", {}).get("is_flapping")
    )
    peak_total_load = 0.0
    peak_utilization = 0.0
    for load in path_loads:
        total = sum(item["allocated_mbps"] for item in load["paths"].values())
        peak_total_load = max(peak_total_load, total)
        peak_utilization = max(
            peak_utilization,
            max(
                (item["utilization"] for item in load["paths"].values()),
                default=0.0,
            ),
        )
    return {
        "path_count": len(project.paths),
        "flow_count": len(project.flows),
        "logical_time_count": len(project.times),
        "path_state_time_counts": state_totals,
        "sample_transition_count": transition_count,
        "switch_count": switch_count,
        "unreachable_event_count": unreachable_count,
        "contention_record_count": len(contention_records),
        "flapping_flow_count": len(flapping_flow_ids),
        "flapping_flow_ids": flapping_flow_ids,
        "peak_total_allocated_mbps": round6(peak_total_load),
        "peak_path_utilization": round6(peak_utilization),
    }


def compute_plan(
    project: NormalizedProject,
    *,
    recompute_flow_ids: set[str] | None = None,
    baseline_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Compute a plan.

    ``recompute_flow_ids`` enables incremental execution.  Flows outside that
    set reuse their prior per-time records, while their prior allocations are
    loaded as fixed demands for the recomputed flows.
    """
    all_flow_ids = set(project.flows)
    if recompute_flow_ids is None:
        recompute_flow_ids = set(all_flow_ids)
    recompute_flow_ids &= all_flow_ids
    if baseline_plan is None:
        recompute_flow_ids = set(all_flow_ids)
    else:
        baseline_flow_ids = set(baseline_plan.get("flows", {}))
        recompute_flow_ids |= all_flow_ids - baseline_flow_ids
        if [round6(float(value)) for value in baseline_plan.get("times", [])] != [
            round6(float(value)) for value in project.times
        ]:
            recompute_flow_ids = set(all_flow_ids)
    reused_flow_ids = all_flow_ids - recompute_flow_ids

    health = build_health(project)
    times = [float(value) for value in project.times]
    snapshots_by_index = {
        time_index: {
            path_id: health[path_id]["trajectory"][time_index]
            for path_id in health
        }
        for time_index in range(len(times))
    }

    flow_results: dict[str, dict[str, Any]] = {}
    for flow_id in sorted(all_flow_ids):
        if flow_id in reused_flow_ids and baseline_plan is not None:
            flow_results[flow_id] = clone(baseline_plan["flows"][flow_id])
        else:
            flow_results[flow_id] = _flow_shell(project.flows[flow_id])

    runtime: dict[str, dict[str, Any]] = {
        flow_id: {
            "actual": None,
            "backup": None,
            "last_active": False,
            "recovery_count": 0,
            "previous_snapshot": None,
            "anchor_primary": None,
        }
        for flow_id in all_flow_ids
    }
    baseline_entries: dict[str, dict[float, dict[str, Any]]] = {}
    if baseline_plan is not None:
        for flow_id in reused_flow_ids:
            baseline_entries[flow_id] = {
                round6(float(entry["time"])): entry
                for entry in baseline_plan["flows"].get(flow_id, {}).get("per_time", [])
            }

    path_load_output: list[dict[str, Any]] = []
    contention_records: list[dict[str, Any]] = []
    event_impacts: list[dict[str, Any]] = []

    for time_index, time_value in enumerate(times):
        snapshots = snapshots_by_index[time_index]
        loads_mbps = {path_id: 0.0 for path_id in project.paths}
        assigned_flow_ids: dict[str, list[str]] = {
            path_id: [] for path_id in project.paths
        }
        active_flows = [
            flow
            for flow in project.flow_order()
            if is_active(flow, time_value)
        ]
        active_flow_ids = [flow.id for flow in active_flows]
        before_runtime = {
            flow_id: clone(runtime[flow_id]) for flow_id in all_flow_ids
        }
        current_entries: dict[str, dict[str, Any]] = {}

        for flow_id in sorted(reused_flow_ids):
            entry = baseline_entries.get(flow_id, {}).get(round6(time_value))
            if entry is None:
                entry = _inactive_entry(time_value)
            current_entries[flow_id] = entry
            if entry.get("active") and entry.get("selected_path_id") in loads_mbps:
                path_id = entry["selected_path_id"]
                loads_mbps[path_id] += float(project.flows[flow_id].bandwidth_mbps)
                assigned_flow_ids[path_id].append(flow_id)
                runtime[flow_id].update(
                    {
                        "actual": path_id,
                        "backup": entry.get("backup_path_id"),
                        "last_active": True,
                        "recovery_count": 0,
                        "anchor_primary": None,
                    }
                )
            else:
                runtime[flow_id].update(
                    {
                        "actual": None,
                        "backup": None,
                        "last_active": False,
                        "recovery_count": 0,
                        "anchor_primary": None,
                    }
                )

        for flow in active_flows:
            if flow.id not in recompute_flow_ids:
                continue
            entry, decision = _process_flow_at_time(
                project,
                flow,
                time_value,
                snapshots,
                loads_mbps,
                runtime[flow.id],
            )
            current_entries[flow.id] = entry
            if entry["selected_path_id"] is not None:
                assigned_flow_ids[entry["selected_path_id"]].append(flow.id)
            if decision["switch"] is not None:
                flow_results[flow.id]["switches"].append(decision["switch"])
            if decision["unreachable"] is not None:
                flow_results[flow.id]["unreachable"].append(decision["unreachable"])

        for flow in active_flows:
            if flow.id in current_entries:
                if flow.id in recompute_flow_ids:
                    flow_results[flow.id]["per_time"].append(current_entries[flow.id])
                continue
            # An affected flow did not enter the allocation loop only if it was
            # added after runtime initialization.
            current_entries[flow.id] = _inactive_entry(time_value)

        for flow_id in recompute_flow_ids:
            if flow_id in active_flow_ids:
                continue
            flow_results[flow_id]["per_time"].append(_inactive_entry(time_value))
            runtime[flow_id].update(
                {
                    "actual": None,
                    "backup": None,
                    "last_active": False,
                    "recovery_count": 0,
                    "previous_snapshot": None,
                    "anchor_primary": None,
                }
            )

        time_loads = {
            path_id: _build_path_load_entry(
                path_id,
                project,
                snapshots[path_id],
                loads_mbps[path_id],
                assigned_flow_ids[path_id],
            )
            for path_id in sorted(project.paths)
        }
        path_load_output.append(
            {
                "time": round6(time_value),
                "paths": time_loads,
                "total_allocated_mbps": round6(sum(loads_mbps.values())),
            }
        )
        contention_records.extend(
            _build_contention_records(
                time_value,
                active_flow_ids,
                current_entries,
                project,
                time_loads,
            )
        )
        event_impacts.extend(
            _event_impacts(
                project,
                time_value,
                current_entries,
                before_runtime,
                active_flow_ids,
            )
        )

    for flow_id, flow in project.flows.items():
        if flow_id in recompute_flow_ids:
            flow_results[flow_id]["flapping"] = _flapping_summary(
                project, flow, flow_results[flow_id]
            )
        elif "flapping" not in flow_results[flow_id]:
            flow_results[flow_id]["flapping"] = _flapping_summary(
                project, flow, flow_results[flow_id]
            )
        flow_results[flow_id]["selection_overview"] = _selection_overview(
            flow_results[flow_id]
        )

    from .sla import build_sla  # Avoid a cycle at module import time.

    sla = build_sla(project, health, flow_results)
    switches = _collect_switches(flow_results)
    unreachable = _collect_unreachable(flow_results)
    flapping_flow_ids = sorted(
        flow_id
        for flow_id, result in flow_results.items()
        if result.get("flapping", {}).get("is_flapping")
    )
    summary = _summary(
        project,
        health,
        flow_results,
        path_load_output,
        contention_records,
    )
    summary.update(
        {
            "recomputed_flow_ids": sorted(recompute_flow_ids),
            "reused_flow_ids": sorted(reused_flow_ids),
            "flapping_flow_ids": flapping_flow_ids,
        }
    )
    return {
        "schema_version": "1.0",
        "kind": "grid_metering_comm_plan",
        "project_fingerprint": project.project_fingerprint,
        "times": [round6(value) for value in project.times],
        "policy": project.policy,
        "aggregation": project.policy["aggregation"],
        "path_status": health,
        "flows": flow_results,
        "switches": switches,
        "unreachable_events": unreachable,
        "contention_records": contention_records,
        "event_impacts": event_impacts,
        "path_loads": path_load_output,
        "sla": sla,
        "flapping_flows": flapping_flow_ids,
        "summary": summary,
    }
