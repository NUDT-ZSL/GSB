"""SLA accounting by supply office and priority, traceable to flow-time slots."""

from __future__ import annotations

from collections import defaultdict
from typing import Any

from .model import NormalizedProject
from .util import round6


def _empty_account() -> dict[str, Any]:
    return {
        "active_slots": 0,
        "compliant_slots": 0,
        "violation_slots": 0,
        "latency_over_slots": 0,
        "unavailable_slots": 0,
        "unreachable_slots": 0,
        "bandwidth_short_slots": 0,
        "path_use_slots": defaultdict(int),
        "path_allocated_mbps_slots": defaultdict(float),
        "violations": [],
    }


def _add_account(target: dict[str, Any], source: dict[str, Any]) -> None:
    for key in (
        "active_slots",
        "compliant_slots",
        "violation_slots",
        "latency_over_slots",
        "unavailable_slots",
        "unreachable_slots",
        "bandwidth_short_slots",
    ):
        target[key] += int(source.get(key, 0))
    if "path_use_slots" in source:
        for path_id, count in source.get("path_use_slots", {}).items():
            target["path_use_slots"][path_id] += int(count)
        for path_id, value in source.get("path_allocated_mbps_slots", {}).items():
            target["path_allocated_mbps_slots"][path_id] += float(value)
    else:
        for path_id, item in source.get("path_utilization", {}).items():
            target["path_use_slots"][path_id] += int(item.get("used_slots", 0))
            target["path_allocated_mbps_slots"][path_id] += float(
                item.get("allocated_mbps_slots", 0)
            )
    target["violations"].extend(source.get("violations", []))


def _finalize_account(account: dict[str, Any], tick_seconds: float) -> dict[str, Any]:
    active_slots = int(account["active_slots"])
    violation_slots = int(account["violation_slots"])
    available_slots = max(
        0,
        active_slots
        - int(account["unavailable_slots"])
        - int(account["unreachable_slots"]),
    )
    path_utilization = {}
    for path_id in sorted(account["path_use_slots"]):
        used_slots = int(account["path_use_slots"][path_id])
        allocated = float(account["path_allocated_mbps_slots"][path_id])
        path_utilization[path_id] = {
            "used_slots": used_slots,
            "used_seconds": round6(used_slots * tick_seconds),
            "allocated_mbps_slots": round6(allocated),
            "average_allocated_mbps": (
                round6(allocated / used_slots) if used_slots else 0.0
            ),
        }
    return {
        "active_slots": active_slots,
        "compliant_slots": int(account["compliant_slots"]),
        "violation_slots": violation_slots,
        "latency_over_slots": int(account["latency_over_slots"]),
        "unavailable_slots": int(account["unavailable_slots"]),
        "unreachable_slots": int(account["unreachable_slots"]),
        "bandwidth_short_slots": int(account["bandwidth_short_slots"]),
        "observed_seconds": round6(active_slots * tick_seconds),
        "violation_seconds": round6(violation_slots * tick_seconds),
        "latency_over_seconds": round6(
            int(account["latency_over_slots"]) * tick_seconds
        ),
        "unavailable_seconds": round6(
            int(account["unavailable_slots"]) * tick_seconds
        ),
        "unreachable_seconds": round6(
            int(account["unreachable_slots"]) * tick_seconds
        ),
        "availability_ratio": (
            round6(available_slots / active_slots) if active_slots else 1.0
        ),
        "compliance_ratio": (
            round6(int(account["compliant_slots"]) / active_slots)
            if active_slots
            else 1.0
        ),
        "sla_met": violation_slots == 0,
        "path_utilization": path_utilization,
        "violations": sorted(
            account["violations"],
            key=lambda item: (float(item["time"]), str(item.get("flow_id", ""))),
        ),
    }


def _group_summary(
    flow_accounts: dict[str, dict[str, Any]],
    flow_meta: dict[str, dict[str, Any]],
    tick_seconds: float,
) -> dict[str, Any]:
    account = _empty_account()
    active_flow_ids = []
    configured_flow_ids = []
    for flow_id in sorted(flow_accounts):
        configured_flow_ids.append(flow_id)
        source = flow_accounts[flow_id]
        if source["active_slots"] > 0:
            active_flow_ids.append(flow_id)
        _add_account(account, source)
    finalized = _finalize_account(account, tick_seconds)
    finalized["accounting_unit"] = "logical_time_slot"
    finalized["tick_seconds"] = round6(tick_seconds)
    finalized["flow_ids"] = active_flow_ids
    finalized["flow_count"] = len(active_flow_ids)
    finalized["configured_flow_ids"] = configured_flow_ids
    finalized["configured_flow_count"] = len(configured_flow_ids)
    finalized["flows"] = {
        flow_id: flow_accounts[flow_id] for flow_id in configured_flow_ids
    }
    finalized["flow_metadata"] = {
        flow_id: flow_meta[flow_id] for flow_id in configured_flow_ids
    }
    return finalized


def build_sla(
    project: NormalizedProject,
    health: dict[str, dict[str, Any]],
    flow_results: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    tick_seconds = float(project.policy["sla_tick_seconds"])
    times = [float(value) for value in project.times]
    time_index = {round6(value): index for index, value in enumerate(times)}
    flow_accounts: dict[str, dict[str, Any]] = {}
    flow_meta: dict[str, dict[str, Any]] = {}

    for flow_id in sorted(project.flows):
        flow = project.flows[flow_id]
        account = _empty_account()
        for entry in flow_results.get(flow_id, {}).get("per_time", []):
            if not entry.get("active"):
                continue
            account["active_slots"] += 1
            time_value = round6(float(entry["time"]))
            selected = entry.get("selected_path_id")
            violations = []
            if selected is None:
                account["unreachable_slots"] += 1
                violations.append(
                    {
                        "time": time_value,
                        "flow_id": flow_id,
                        "path_id": None,
                        "reason": "unreachable",
                        "latency_ms": None,
                        "max_latency_ms": round6(flow.max_latency_ms),
                        "path_state": "unknown",
                    }
                )
            else:
                index = time_index.get(time_value)
                snapshot = (
                    health[selected]["trajectory"][index]
                    if index is not None and selected in health
                    else {"state": "unknown", "metrics": None}
                )
                metrics = snapshot.get("metrics")
                latency_ok = bool(
                    metrics is not None
                    and float(metrics["latency_ms"]) <= float(flow.max_latency_ms)
                )
                state_ok = snapshot.get("state") == "available"
                allocated_ok = float(entry.get("allocated_mbps", 0)) + 1e-9 >= float(
                    flow.bandwidth_mbps
                )
                if not latency_ok:
                    account["latency_over_slots"] += 1
                    violations.append(
                        {
                            "time": time_value,
                            "flow_id": flow_id,
                            "path_id": selected,
                            "reason": "latency_limit_exceeded",
                            "latency_ms": (
                                None
                                if metrics is None
                                else round6(float(metrics["latency_ms"]))
                            ),
                            "max_latency_ms": round6(flow.max_latency_ms),
                            "path_state": snapshot.get("state"),
                        }
                    )
                if not state_ok:
                    account["unavailable_slots"] += 1
                    violations.append(
                        {
                            "time": time_value,
                            "flow_id": flow_id,
                            "path_id": selected,
                            "reason": "path_not_available",
                            "latency_ms": (
                                None
                                if metrics is None
                                else round6(float(metrics["latency_ms"]))
                            ),
                            "max_latency_ms": round6(flow.max_latency_ms),
                            "path_state": snapshot.get("state"),
                        }
                    )
                if not allocated_ok:
                    account["bandwidth_short_slots"] += 1
                    violations.append(
                        {
                            "time": time_value,
                            "flow_id": flow_id,
                            "path_id": selected,
                            "reason": "allocated_bandwidth_short",
                            "latency_ms": (
                                None
                                if metrics is None
                                else round6(float(metrics["latency_ms"]))
                            ),
                            "max_latency_ms": round6(flow.max_latency_ms),
                            "path_state": snapshot.get("state"),
                        }
                    )
                account["path_use_slots"][selected] += 1
                account["path_allocated_mbps_slots"][selected] += float(
                    entry.get("allocated_mbps", 0)
                )
            if violations:
                account["violation_slots"] += 1
                account["violations"].extend(violations)
            else:
                account["compliant_slots"] += 1
        flow_accounts[flow_id] = _finalize_account(account, tick_seconds)
        station = project.stations.get(str(flow.five_tuple.get("source_station_id")), {})
        flow_meta[flow_id] = {
            "supply_office_id": flow.supply_office_id,
            "priority": flow.priority,
            "flow_type": flow.flow_type,
            "source_station_id": flow.five_tuple.get("source_station_id"),
            "supply_office_name": station.get("supply_office_name")
            or station.get("office_name"),
        }

    combo_groups: dict[tuple[str, int], list[str]] = defaultdict(list)
    office_groups: dict[str, list[str]] = defaultdict(list)
    priority_groups: dict[int, list[str]] = defaultdict(list)
    for flow_id, account in flow_accounts.items():
        if account["active_slots"] <= 0:
            continue
        metadata = flow_meta[flow_id]
        office_id = str(metadata["supply_office_id"] or "UNASSIGNED")
        priority = int(metadata["priority"])
        combo_groups[(office_id, priority)].append(flow_id)
        office_groups[office_id].append(flow_id)
        priority_groups[priority].append(flow_id)

    def group_for(flow_ids: list[str]) -> dict[str, Any]:
        return _group_summary(
            {flow_id: flow_accounts[flow_id] for flow_id in flow_ids},
            {flow_id: flow_meta[flow_id] for flow_id in flow_ids},
            tick_seconds,
        )

    by_combo = {}
    for key in sorted(combo_groups, key=lambda item: (item[0], item[1])):
        office_id, priority = key
        group = group_for(combo_groups[key])
        group["supply_office_id"] = office_id
        group["priority"] = priority
        by_combo[f"{office_id}|P{priority}"] = group

    by_office = {}
    for office_id in sorted(office_groups):
        group = group_for(office_groups[office_id])
        group["supply_office_id"] = office_id
        by_office[office_id] = group

    by_priority = {}
    for priority in sorted(priority_groups):
        group = group_for(priority_groups[priority])
        group["priority"] = priority
        by_priority[f"P{priority}"] = group

    non_compliant = sorted(
        key for key, group in by_combo.items() if not group["sla_met"]
    )
    return {
        "accounting_unit": "logical_time_slot",
        "tick_seconds": round6(tick_seconds),
        "criteria": {
            "latency": "per-slot actual egress path latency <= flow max_latency_ms",
            "availability": "per-slot actual egress path state == available",
            "bandwidth": "per-slot allocated bandwidth >= flow bandwidth requirement",
            "violation": "a slot with any criterion unmet",
        },
        "by_supply_office_priority": by_combo,
        "by_supply_office": by_office,
        "by_priority": by_priority,
        "non_compliant_groups": non_compliant,
        "traceability": {
            "source": "flows.<flow_id>.per_time[*]",
            "flow_accounts": {
                flow_id: {
                    "priority": flow_meta[flow_id]["priority"],
                    "supply_office_id": flow_meta[flow_id]["supply_office_id"],
                    "active_slots": flow_accounts[flow_id]["active_slots"],
                    "violation_slots": flow_accounts[flow_id]["violation_slots"],
                    "violation_seconds": flow_accounts[flow_id][
                        "violation_seconds"
                    ],
                    "path_utilization": flow_accounts[flow_id]["path_utilization"],
                    "violations": flow_accounts[flow_id]["violations"],
                }
                for flow_id in sorted(flow_accounts)
            },
        },
    }
