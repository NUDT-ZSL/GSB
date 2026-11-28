"""Incremental parameter replanning and per-flow per-time consistency checks."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Iterable

from .errors import ProjectValidationError, issue
from .engine import compute_plan
from .model import (
    event_path_id,
    flow_candidate_path_ids,
    merge_thresholds,
    normalize_project,
    normalized_policy,
    raw_path_thresholds,
    record_id,
    records_from,
)
from .patch import apply_project_patch
from .planner import plan_project
from .util import canonical_json, clone, fingerprint, round6
from .validation import require_valid


CHOICE_FIELDS = (
    "active",
    "status",
    "reachable",
    "preferred_path_id",
    "primary_path_id",
    "selected_path_id",
    "backup_path_id",
    "planned_backup_path_id",
    "score",
    "weighted_score",
    "allocated_mbps",
    "switch",
    "switch_from_path_id",
    "switch_reason",
    "trigger_event_ids",
    "preferred_capacity_shortfall",
    "selection_basis",
    "backup",
    "first_hop_difference",
    "contention_resolution",
)

SELECTION_POLICY_KEYS = (
    "score_weights",
    "backup_rule",
    "stability_window",
    "flap_switch_threshold",
    "failback_enabled",
    "failback_stable_ticks",
    "balance_weight",
)


def _paths_by_id(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result = {}
    for record in records_from(project.get("paths") or project.get("candidate_paths"), ("id", "path_id")):
        identifier = record_id(record, "id", "path_id")
        if identifier is not None:
            result[str(identifier)] = record
    return result


def _flows_by_id(project: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result = {}
    for record in records_from(
        project.get("business_flows") or project.get("flows"), ("id", "flow_id")
    ):
        identifier = record_id(record, "id", "flow_id")
        if identifier is not None:
            result[str(identifier)] = record
    return result


def _changed_ids(
    old: dict[str, dict[str, Any]],
    new: dict[str, dict[str, Any]],
) -> list[str]:
    changed = []
    for identifier in sorted(set(old) | set(new)):
        if identifier not in old or identifier not in new:
            changed.append(identifier)
        elif canonical_json(old[identifier]) != canonical_json(new[identifier]):
            changed.append(identifier)
    return changed


def _global_structure_changed(old: dict[str, Any], new: dict[str, Any]) -> bool:
    keys = (
        "supply_offices",
        "operators",
        "stations",
        "devices",
    )
    return any(canonical_json(old.get(key)) != canonical_json(new.get(key)) for key in keys)


def _effective_threshold_map(project: dict[str, Any]) -> dict[str, Any]:
    from .model import complete_thresholds, default_health_thresholds

    defaults = default_health_thresholds(project)
    result = {}
    for path_id, record in _paths_by_id(project).items():
        thresholds, _ = complete_thresholds(
            merge_thresholds(defaults, raw_path_thresholds(record))
        )
        result[path_id] = thresholds
    return result


def _derived_times(project: dict[str, Any]) -> list[Any]:
    return [round6(float(value)) for value in normalize_project(project).times]


def expand_flow_dependencies(
    project: Any,
    seed_flow_ids: Iterable[str],
) -> tuple[set[str], list[str]]:
    """Close a flow set over candidate-path intersection and shared time range."""
    flows = project.flows
    flow_ids = set(seed_flow_ids) & set(flows)
    adjacency: dict[str, set[str]] = {flow_id: set() for flow_id in flows}
    path_users: dict[str, list[str]] = defaultdict(list)
    for flow_id, flow in flows.items():
        for path_id in dict.fromkeys(flow.candidate_path_ids):
            path_users[path_id].append(flow_id)
    for users in path_users.values():
        if len(users) < 2:
            continue
        for flow_id in users:
            adjacency[flow_id].update(other for other in users if other != flow_id)

    added = []
    queue = sorted(flow_ids)
    while queue:
        flow_id = queue.pop(0)
        for neighbour in sorted(adjacency.get(flow_id, ())):
            if neighbour in flow_ids:
                continue
            # Flows whose active ranges do not overlap can share a candidate
            # path without affecting each other's arbitration.
            current = flows[flow_id]
            candidate = flows[neighbour]
            if (
                float(candidate.start_time) <= float(current.end_time) + 1e-9
                and float(current.start_time) <= float(candidate.end_time) + 1e-9
            ):
                flow_ids.add(neighbour)
                added.append(neighbour)
                queue.append(neighbour)
    return flow_ids, sorted(set(added))


def derive_affected_flows(
    base_project: dict[str, Any],
    patched_project: dict[str, Any],
    patch: dict[str, Any],
) -> tuple[set[str], dict[str, Any]]:
    base_flows = _flows_by_id(base_project)
    patched_flows = _flows_by_id(patched_project)
    all_flow_ids = set(patched_flows)
    changed_flow_ids = _changed_ids(base_flows, patched_flows)
    changed_path_ids = _changed_ids(_paths_by_id(base_project), _paths_by_id(patched_project))

    old_effective = _effective_threshold_map(base_project)
    new_effective = _effective_threshold_map(patched_project)
    changed_path_ids.extend(
        path_id
        for path_id in sorted(set(old_effective) | set(new_effective))
        if canonical_json(old_effective.get(path_id))
        != canonical_json(new_effective.get(path_id))
    )
    changed_path_ids = sorted(set(changed_path_ids))

    old_events = records_from(
        base_project.get("events") or base_project.get("link_events"), ("id", "event_id")
    )
    new_events = records_from(
        patched_project.get("events") or patched_project.get("link_events"),
        ("id", "event_id"),
    )
    events_changed = canonical_json(old_events) != canonical_json(new_events)
    changed_event_path_ids = sorted(
        {
            str(event_path_id(record))
            for record in old_events + new_events
            if event_path_id(record) is not None
        }
    ) if events_changed else []

    old_policy = normalized_policy(base_project)
    new_policy = normalized_policy(patched_project)
    policy_selection_changed = any(
        canonical_json(old_policy.get(key)) != canonical_json(new_policy.get(key))
        for key in SELECTION_POLICY_KEYS
    )
    sla_only_change = (
        canonical_json(old_policy.get("sla_tick_seconds"))
        != canonical_json(new_policy.get("sla_tick_seconds"))
        and not policy_selection_changed
    )
    global_structure_changed = _global_structure_changed(base_project, patched_project)
    time_grid_changed = canonical_json(_derived_times(base_project)) != canonical_json(
        _derived_times(patched_project)
    )

    forced = patch.get("affected_flow_ids") or patch.get("force_affected_flow_ids") or []
    if not isinstance(forced, list):
        raise ProjectValidationError(
            [issue("E_PATCH_INVALID", "affected_flow_ids", "affected_flow_ids 必须是数组").as_dict()]
        )
    forced_flow_ids = {str(value) for value in forced}

    affected: set[str] = set()
    if policy_selection_changed or global_structure_changed or time_grid_changed:
        affected |= all_flow_ids
    for flow_id in changed_flow_ids:
        if flow_id in all_flow_ids:
            affected.add(flow_id)
    changed_path_set = set(changed_path_ids)
    changed_event_path_set = set(changed_event_path_ids)
    if changed_path_set or changed_event_path_set:
        for flow_id, flow in patched_flows.items():
            candidate_paths = {
                str(value) for value in flow_candidate_path_ids(flow)
            }
            if candidate_paths & (changed_path_set | changed_event_path_set):
                affected.add(flow_id)
    affected |= forced_flow_ids & all_flow_ids

    initial = set(affected)
    closed, closure_added = expand_flow_dependencies(
        normalize_project(patched_project), affected
    ) if affected else (set(), [])
    if all_flow_ids and (global_structure_changed or time_grid_changed):
        closed = set(all_flow_ids)

    sources = {
        "policy_selection_changed": policy_selection_changed,
        "sla_only_change": sla_only_change,
        "global_structure_changed": global_structure_changed,
        "time_grid_changed": time_grid_changed,
        "changed_path_ids": changed_path_ids,
        "changed_flow_ids": changed_flow_ids,
        "changed_event_path_ids": changed_event_path_ids,
        "forced_flow_ids": sorted(forced_flow_ids & all_flow_ids),
        "initial_affected_flow_ids": sorted(initial),
        "dependency_closure_added": closure_added,
    }
    return set(closed), sources


def _entry_map(flow_result: dict[str, Any]) -> dict[float, dict[str, Any]]:
    return {
        round(float(entry["time"]), 6): entry
        for entry in flow_result.get("per_time", [])
    }


def _switch_signature(flow_result: dict[str, Any]) -> Any:
    return [
        (
            round(float(record.get("time", 0)), 6),
            record.get("from_path_id"),
            record.get("to_path_id"),
            record.get("reason"),
            tuple(record.get("trigger_event_ids", [])),
        )
        for record in flow_result.get("switches", [])
    ]


def compare_plans(
    full_plan: dict[str, Any],
    incremental_plan: dict[str, Any],
    *,
    baseline_plan: dict[str, Any] | None = None,
    reused_flow_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    full_flows = full_plan.get("flows", {})
    incremental_flows = incremental_plan.get("flows", {})
    flow_ids = sorted(set(full_flows) | set(incremental_flows))
    mismatches = []
    compared_time_records = 0
    for flow_id in flow_ids:
        full_flow = full_flows.get(flow_id, {})
        inc_flow = incremental_flows.get(flow_id, {})
        full_entries = _entry_map(full_flow)
        inc_entries = _entry_map(inc_flow)
        for time_value in sorted(set(full_entries) | set(inc_entries)):
            compared_time_records += 1
            full_entry = full_entries.get(time_value)
            inc_entry = inc_entries.get(time_value)
            if full_entry is None or inc_entry is None:
                mismatches.append(
                    {
                        "flow_id": flow_id,
                        "time": time_value,
                        "field": "per_time",
                        "full": full_entry,
                        "incremental": inc_entry,
                    }
                )
                continue
            for field in CHOICE_FIELDS:
                if canonical_json(full_entry.get(field)) != canonical_json(
                    inc_entry.get(field)
                ):
                    mismatches.append(
                        {
                            "flow_id": flow_id,
                            "time": time_value,
                            "field": field,
                            "full": full_entry.get(field),
                            "incremental": inc_entry.get(field),
                        }
                    )
        full_switch_signature = _switch_signature(full_flow)
        incremental_switch_signature = _switch_signature(inc_flow)
        if full_switch_signature != incremental_switch_signature:
            first_switch_time = None
            for index in range(
                max(len(full_switch_signature), len(incremental_switch_signature))
            ):
                full_switch = (
                    full_switch_signature[index]
                    if index < len(full_switch_signature)
                    else None
                )
                inc_switch = (
                    incremental_switch_signature[index]
                    if index < len(incremental_switch_signature)
                    else None
                )
                if full_switch != inc_switch:
                    if full_switch is not None:
                        first_switch_time = full_switch[0]
                    elif inc_switch is not None:
                        first_switch_time = inc_switch[0]
                    break
            mismatches.append(
                {
                    "flow_id": flow_id,
                    "time": first_switch_time,
                    "field": "switches",
                    "full": full_switch_signature,
                    "incremental": incremental_switch_signature,
                }
            )
        if canonical_json(full_flow.get("flapping")) != canonical_json(
            inc_flow.get("flapping")
        ):
            mismatches.append(
                {
                    "flow_id": flow_id,
                    "time": None,
                    "field": "flapping",
                    "full": full_flow.get("flapping"),
                    "incremental": inc_flow.get("flapping"),
                }
            )
    mismatches.sort(
        key=lambda item: (
            str(item["flow_id"]),
            -1.0 if item["time"] is None else float(item["time"]),
            str(item["field"]),
        )
    )

    reused_ids = set(reused_flow_ids or [])
    reused_records_match_baseline = True
    baseline_reuse_mismatches = []
    if baseline_plan is not None:
        for flow_id in sorted(reused_ids):
            if canonical_json(baseline_plan.get("flows", {}).get(flow_id)) != canonical_json(
                incremental_flows.get(flow_id)
            ):
                reused_records_match_baseline = False
                baseline_reuse_mismatches.append(flow_id)

    first = mismatches[0] if mismatches else None
    return {
        "consistent": not mismatches,
        "status": "consistent" if not mismatches else "inconsistent",
        "first_mismatch": first,
        "first_inconsistency_time": None if first is None else first.get("time"),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "mismatch_flow_ids": sorted({item["flow_id"] for item in mismatches}),
        "compared_flow_count": len(flow_ids),
        "compared_flow_time_records": compared_time_records,
        "unaffected_flow_records_reused": reused_records_match_baseline,
        "unaffected_flow_reuse_mismatch_flow_ids": baseline_reuse_mismatches,
        "compared_fields": list(CHOICE_FIELDS) + ["switches", "flapping"],
    }


def _baseline_error() -> ProjectValidationError:
    return ProjectValidationError(
        [
            issue(
                "E_BASELINE_MISMATCH",
                "baseline_plan.project_fingerprint",
                "基线计划不是由当前原始工程生成",
            ).as_dict()
        ]
    )


def incremental_replan(
    base_project: dict[str, Any],
    patch: dict[str, Any],
    *,
    baseline_plan: dict[str, Any] | None = None,
) -> dict[str, Any]:
    require_valid(base_project)
    base_fingerprint = fingerprint(base_project)
    baseline = clone(baseline_plan) if baseline_plan is not None else plan_project(base_project)
    if baseline.get("project_fingerprint") != base_fingerprint:
        raise _baseline_error()

    patched_project = apply_project_patch(base_project, patch)
    require_valid(patched_project)
    patched_normalized = normalize_project(patched_project)
    affected, sources = derive_affected_flows(base_project, patched_project, patch)
    all_flow_ids = set(patched_normalized.flows)
    affected &= all_flow_ids
    baseline_times = [
        round(float(value), 6) for value in baseline.get("times", [])
    ]
    patched_times = [round(float(value), 6) for value in patched_normalized.times]
    if baseline_times != patched_times:
        affected = set(all_flow_ids)
        sources["time_grid_changed"] = True
        sources["time_grid_reason"] = "baseline_and_patched_logical_time_grids_differ"

    iterations = []
    full_plan = None
    incremental_plan = None
    comparison = None
    closure_iteration = 0
    while True:
        closure_iteration += 1
        reused = all_flow_ids - affected
        incremental_plan = compute_plan(
            patched_normalized,
            recompute_flow_ids=set(affected),
            baseline_plan=baseline,
        )
        full_plan = compute_plan(patched_normalized)
        comparison = compare_plans(
            full_plan,
            incremental_plan,
            baseline_plan=baseline,
            reused_flow_ids=reused,
        )
        iterations.append(
            {
                "iteration": closure_iteration,
                "recomputed_flow_ids": sorted(affected),
                "consistent": comparison["consistent"],
                "mismatch_flow_ids": comparison["mismatch_flow_ids"],
            }
        )
        if comparison["consistent"]:
            break
        expanded = set(affected) | set(comparison["mismatch_flow_ids"])
        expanded, _ = expand_flow_dependencies(patched_normalized, expanded)
        if expanded == affected:
            expanded = set(all_flow_ids)
        if expanded == affected or closure_iteration > len(all_flow_ids) + 2:
            break
        affected = expanded

    reused_ids = sorted(all_flow_ids - affected)
    comparison = compare_plans(
        full_plan,
        incremental_plan,
        baseline_plan=baseline,
        reused_flow_ids=reused_ids,
    )
    comparison.update(
        {
            "full_recompute_performed": True,
            "recomputed_flow_ids": sorted(affected),
            "reused_flow_ids": reused_ids,
            "closure_iterations": iterations,
            "closure_iteration_count": len(iterations),
            "confirmed_consistent": comparison["consistent"],
        }
    )
    sources["final_affected_flow_ids"] = sorted(affected)
    sources["reused_flow_ids"] = reused_ids
    sources["closure_expanded_flow_ids"] = sorted(
        affected - set(sources.get("initial_affected_flow_ids", []))
    )
    return {
        "schema_version": "1.0",
        "kind": "grid_metering_comm_incremental_result",
        "base_project_fingerprint": base_fingerprint,
        "patched_project_fingerprint": fingerprint(patched_project),
        "patch": clone(patch),
        "affected_flow_ids": sorted(affected),
        "reused_flow_ids": reused_ids,
        "affected_sources": sources,
        "plan": incremental_plan,
        "comparison": comparison,
        "full_recompute_summary": full_plan.get("summary", {}),
    }
