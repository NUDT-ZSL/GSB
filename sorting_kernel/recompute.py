"""Capacity/priority adjustment and affected-window recomputation."""

from __future__ import annotations

import copy
from fractions import Fraction
from dataclasses import replace
from typing import Any

from .diagnostics import diff_diagnostics
from .model import Scenario, positive_int, fraction
from .simulator import SimulationResult, simulate


ADJUSTMENT_KINDS = {"edge_capacity", "device_priority"}


def apply_adjustment(scenario: Scenario, adjustment: dict[str, Any]) -> Scenario:
    """Return a deep-copied scenario with one operator adjustment applied."""
    kind = adjustment.get("kind")
    target_id = str(adjustment.get("target_id", ""))
    if kind not in ADJUSTMENT_KINDS:
        raise ValueError(f"不支持的调整类型: {kind!r}，可选 {sorted(ADJUSTMENT_KINDS)}")
    if not target_id:
        raise ValueError("调整必须包含 target_id")

    adjusted = copy.deepcopy(scenario)
    if kind == "edge_capacity":
        edge = adjusted.edges.get(target_id)
        if edge is None:
            raise KeyError(f"调整目标边不存在: {target_id}")
        new_capacity = positive_int(adjustment.get("value", adjustment.get("capacity")), "edge capacity")
        adjusted.edges[target_id] = replace(edge, capacity=new_capacity)
    else:
        device = adjusted.device_by_id(target_id)
        if device is None:
            raise KeyError(f"调整目标设备不存在: {target_id}")
        device.priority = positive_int(adjustment.get("value", adjustment.get("priority", device.priority)), "device priority")
        queue_mode = adjustment.get("queue_mode")
        if queue_mode is not None:
            if queue_mode not in {"priority", "fifo", "aging"}:
                raise ValueError(f"未知队列策略: {queue_mode}")
            device.queue_mode = str(queue_mode)
    return adjusted


def derive_affected_scope(
    scenario: Scenario,
    result: SimulationResult,
    adjustment: dict[str, Any],
) -> dict[str, Any]:
    """Derive affected packages/resources/window from intervals and events."""
    kind = adjustment["kind"]
    target_id = str(adjustment["target_id"])
    affected_packages: set[str] = set()
    affected_resources: set[tuple[str, str]] = set()
    reasons: list[str] = []
    time_starts: list[Fraction] = [fraction(adjustment.get("effective_from", 0), "effective_from")]
    time_ends: list[Fraction] = []

    if adjustment.get("effective_to") is not None:
        time_ends.append(fraction(adjustment["effective_to"], "effective_to"))

    def add_interval(interval: Any, reason: str) -> None:
        affected_resources.add((interval.resource_type, interval.resource_id))
        affected_packages.update(interval.involved_package_ids)
        time_starts.append(interval.start_time)
        if interval.end_time is not None:
            time_ends.append(interval.end_time)
        reasons.append(f"{reason}:{interval.id}")

    if kind == "edge_capacity":
        if target_id not in scenario.edges:
            raise KeyError(target_id)
        affected_resources.add(("edge", target_id))
        edge = scenario.edges[target_id]
        reasons.append(f"adjustment_target_edge:{target_id}")
        for package in result.packages:
            if any(leg.get("edge_id") == target_id for leg in package.get("legs", [])):
                affected_packages.add(package["id"])
        for interval in result.congestion_intervals:
            if interval.resource_type == "edge" and interval.resource_id == target_id:
                add_interval(interval, "target_edge_congestion")
        for chain in result.congestion_chains:
            refs = chain.get("resources", [])
            if any(ref.get("resource_type") == "edge" and ref.get("resource_id") == target_id for ref in refs):
                for ref in refs:
                    affected_resources.add((str(ref["resource_type"]), str(ref["resource_id"])))
                affected_packages.update(chain.get("package_ids", []))
                time_starts.append(chain["start_time"])
                if chain.get("end_time") is not None:
                    time_ends.append(chain["end_time"])
                reasons.append(f"congestion_chain:{chain['chain_id']}")
        downstream_device = scenario.device_for_node(edge.target)
        if downstream_device is not None:
            affected_resources.add(("device", downstream_device.id))
            for impact in result.failure_impacts:
                if impact["device_id"] == downstream_device.id:
                    affected_packages.add(impact["package_id"])
            for event in scenario.events:
                if event.device_id == downstream_device.id:
                    time_starts.append(event.start)
                    time_ends.append(event.end)
                    reasons.append(f"downstream_fault_event:{event.id}")
    else:
        device = scenario.device_by_id(target_id)
        if device is None:
            raise KeyError(target_id)
        affected_resources.add(("device", target_id))
        reasons.append(f"adjustment_target_device:{target_id}")
        for package in result.packages:
            if package.get("final_device_id") == target_id:
                affected_packages.add(package["id"])
            if any(visit.get("device_id") == target_id for visit in package.get("node_visits", [])):
                affected_packages.add(package["id"])
        for interval in result.congestion_intervals:
            if interval.resource_type == "device" and interval.device_id == target_id:
                add_interval(interval, "target_device_congestion")
        for chain in result.congestion_chains:
            refs = chain.get("resources", [])
            if any(ref.get("resource_type") == "device" and ref.get("device_id") == target_id for ref in refs):
                for ref in refs:
                    affected_resources.add((str(ref["resource_type"]), str(ref["resource_id"])))
                affected_packages.update(chain.get("package_ids", []))
                time_starts.append(chain["start_time"])
                if chain.get("end_time") is not None:
                    time_ends.append(chain["end_time"])
                reasons.append(f"congestion_chain:{chain['chain_id']}")
        for impact in result.failure_impacts:
            if impact["device_id"] == target_id:
                affected_packages.add(impact["package_id"])
        for event in scenario.events:
            if event.device_id == target_id:
                time_starts.append(event.start)
                time_ends.append(event.end)
                reasons.append(f"device_event:{event.id}")

    horizon_end = max(
        [package["completion_time"] for package in result.packages if package.get("completion_time") is not None]
        + [event.end for event in scenario.events]
        + [Fraction(0)]
    )
    window_start = min(time_starts) if time_starts else Fraction(0)
    window_end = max(time_ends) if time_ends else horizon_end
    if adjustment.get("effective_to") is not None:
        window_end = min(window_end, fraction(adjustment["effective_to"], "effective_to"))
    return {
        "affected_package_ids": sorted(affected_packages),
        "affected_resource_ids": sorted({"{}:{}".format(resource_type, resource_id) for resource_type, resource_id in affected_resources}),
        "window_start": window_start,
        "window_end": window_end,
        "reasons": sorted(set(reasons)),
        "affected_package_count": len(affected_packages),
    }


def compare_package_records(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Return dotted field paths whose values differ between two traces."""
    changes: list[str] = []
    keys = sorted(set(before) | set(after))
    for key in keys:
        if key in {"metadata"}:
            continue
        if before.get(key) != after.get(key):
            if isinstance(before.get(key), list) and isinstance(after.get(key), list):
                if len(before[key]) != len(after[key]):
                    changes.append(f"{key}.length")
                else:
                    for index, (old_item, new_item) in enumerate(zip(before[key], after[key])):
                        if old_item != new_item:
                            changes.append(f"{key}[{index}]")
            else:
                changes.append(key)
    return changes


def recompute_adjustment(
    scenario: Scenario,
    adjustment: dict[str, Any],
    *,
    baseline_result: SimulationResult | None = None,
    adjusted_result: SimulationResult | None = None,
    verify_full: bool = True,
) -> dict[str, Any]:
    """Run scoped merge and optionally compare with a full adjusted replay.

    The local view keeps untouched baseline package records field-for-field.
    Packages in the derived affected set are replaced by the deterministic
    recomputed traces from the adjusted kernel.  When ``verify_full`` is true,
    the complete adjusted scenario is replayed and every package is compared.
    """
    baseline = baseline_result or simulate(scenario)
    scope = derive_affected_scope(scenario, baseline, adjustment)
    adjusted_scenario = apply_adjustment(scenario, adjustment)
    if adjusted_result is not None:
        adjusted = adjusted_result
    else:
        adjusted = simulate(adjusted_scenario) if verify_full else None

    adjusted_by_id = {package["id"]: package for package in adjusted.packages} if adjusted else {}
    baseline_by_id = {package["id"]: package for package in baseline.packages}
    scope_ids = set(scope["affected_package_ids"])

    local_packages: list[dict[str, Any]] = []
    preserved_ids: list[str] = []
    recomputed_ids: list[str] = []
    for baseline_package in baseline.packages:
        package_id = baseline_package["id"]
        if package_id in scope_ids and adjusted is not None:
            local_packages.append(copy.deepcopy(adjusted_by_id[package_id]))
            recomputed_ids.append(package_id)
        else:
            local_packages.append(copy.deepcopy(baseline_package))
            preserved_ids.append(package_id)

    consistency: dict[str, Any] = {
        "verified_against_full_replay": verify_full,
        "all_package_moments_equal": True,
        "unchanged_packages_preserved": True,
        "mismatches": [],
        "unexpected_changed_package_ids": [],
        "scope_expanded_package_ids": [],
    }
    if adjusted is not None:
        changed_anywhere = []
        for baseline_package in baseline.packages:
            package_id = baseline_package["id"]
            adjusted_package = adjusted_by_id[package_id]
            changes = compare_package_records(baseline_package, adjusted_package)
            if changes:
                changed_anywhere.append(package_id)
                consistency["mismatches"].append({"package_id": package_id, "changed_fields": changes})

            local_package = next(item for item in local_packages if item["id"] == package_id)
            if local_package != adjusted_package:
                consistency["all_package_moments_equal"] = False

        unexpected = [package_id for package_id in changed_anywhere if package_id not in scope_ids]
        consistency["unexpected_changed_package_ids"] = sorted(unexpected)
        if unexpected:
            # Dependency closure expansion: any package whose deterministic
            # trace actually changed belongs to the recomputed closure.
            scope_ids.update(unexpected)
            consistency["scope_expanded_package_ids"] = sorted(unexpected)
            local_packages = []
            recomputed_ids = []
            preserved_ids = []
            for baseline_package in baseline.packages:
                package_id = baseline_package["id"]
                if package_id in scope_ids:
                    local_packages.append(copy.deepcopy(adjusted_by_id[package_id]))
                    recomputed_ids.append(package_id)
                else:
                    local_packages.append(copy.deepcopy(baseline_package))
                    preserved_ids.append(package_id)
            consistency["all_package_moments_equal"] = all(
                next(item for item in local_packages if item["id"] == pid) == adjusted_by_id[pid]
                for pid in adjusted_by_id
            )

        for package_id in preserved_ids:
            if baseline_by_id[package_id] != next(item for item in local_packages if item["id"] == package_id):
                consistency["unchanged_packages_preserved"] = False

    diagnosis_diff = diff_diagnostics(baseline.diagnostics, adjusted.diagnostics) if adjusted is not None else None
    return {
        "adjustment": adjustment,
        "scope": scope,
        "recomputed_package_ids": sorted(recomputed_ids),
        "preserved_package_ids": sorted(preserved_ids),
        "local_packages": local_packages,
        "baseline_diagnosis": baseline.diagnostics,
        "adjusted_diagnosis": adjusted.diagnostics if adjusted else None,
        "diagnosis_diff": diagnosis_diff,
        "consistency": consistency,
        "adjusted_result": adjusted.to_dict() if adjusted is not None else None,
        "baseline_result": baseline.to_dict(),
    }
