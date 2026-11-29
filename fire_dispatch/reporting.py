"""Deterministic report assembly for the dispatch simulator."""

from __future__ import annotations

import hashlib
import json
from typing import Any, Dict, List, Sequence

from .candidates import build_candidate_sets
from .consistency import compare_plans
from .generator import SampleWorld, generate_sample
from .model import (
    CONFLICT_LABELS,
    CONFLICT_PRIORITY,
    IncidentPlan,
    Station,
)
from .occupancy import build_occupancy_curve
from .simulation import Simulation


def stable_json_bytes(value: Any) -> bytes:
    return (
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
    ).encode("utf-8")


def sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _station_accounting(
    world: SampleWorld, final_stations: Sequence[Station]
) -> Dict[str, Any]:
    initial = {station.station_id: station for station in world.initial_stations}
    final = {station.station_id: station for station in final_stations}
    vehicle_delta: Dict[str, Dict[str, int]] = {
        station_id: {
            vehicle_type: 0 for vehicle_type in initial[station_id].vehicles
        }
        for station_id in sorted(initial)
    }
    personnel_delta = {station_id: 0 for station_id in sorted(initial)}
    expected_vehicles = {
        station_id: {
            vehicle_type: initial[station_id].vehicles[vehicle_type]
            for vehicle_type in initial[station_id].vehicles
        }
        for station_id in sorted(initial)
    }
    expected_personnel = {
        station_id: initial[station_id].personnel for station_id in sorted(initial)
    }
    for event in world.events:
        if event.kind == "vehicle_change":
            station_id = str(event.data["station_id"])
            vehicle_type = str(event.data["vehicle_type"])
            delta = int(event.data["delta"])
            vehicle_delta[station_id][vehicle_type] += delta
            expected_vehicles[station_id][vehicle_type] = max(
                0, expected_vehicles[station_id][vehicle_type] + delta
            )
        elif event.kind == "personnel_change":
            station_id = str(event.data["station_id"])
            delta = int(event.data["delta"])
            personnel_delta[station_id] += delta
            expected_personnel[station_id] = max(
                8, expected_personnel[station_id] + delta
            )

    rows: List[Dict[str, Any]] = []
    conserved = True
    for station_id in sorted(initial):
        station_expected_vehicles = dict(expected_vehicles[station_id])
        station_expected_personnel = expected_personnel[station_id]
        actual_vehicles = dict(final[station_id].vehicles)
        actual_personnel = final[station_id].personnel
        row_conserved = (
            station_expected_vehicles == actual_vehicles
            and station_expected_personnel == actual_personnel
        )
        conserved = conserved and row_conserved
        rows.append(
            {
                "station_id": station_id,
                "initial_vehicles": dict(initial[station_id].vehicles),
                "vehicle_deltas": dict(vehicle_delta[station_id]),
                "expected_final_vehicles": station_expected_vehicles,
                "actual_final_vehicles": actual_vehicles,
                "initial_personnel": initial[station_id].personnel,
                "personnel_delta": personnel_delta[station_id],
                "expected_final_personnel": station_expected_personnel,
                "actual_final_personnel": actual_personnel,
                "conserved": row_conserved,
            }
        )
    return {"all_stations_conserved": conserved, "stations": rows}


def _conflicts(
    plans: Dict[str, IncidentPlan],
    incident_order: Sequence[str],
    incidents: Dict[str, Any],
) -> Dict[str, Any]:
    items: List[Dict[str, Any]] = []
    counts = {conflict_type: 0 for conflict_type in CONFLICT_PRIORITY}
    for incident_id in incident_order:
        plan = plans.get(incident_id)
        if plan is None or plan.primary_conflict is None:
            continue
        incident = incidents[incident_id]
        counts[plan.primary_conflict] += 1
        items.append(
            {
                "incident_id": incident_id,
                "grid": incident.grid,
                "level": incident.level,
                "deadline_minutes": incident.deadline_minutes,
                "estimated_arrival_minutes": plan.estimated_arrival_minutes,
                "within_deadline": plan.within_deadline,
                "service_complete": plan.service_complete,
                "primary_conflict": plan.primary_conflict,
                "primary_conflict_label": CONFLICT_LABELS[plan.primary_conflict],
                "secondary_conflicts": list(plan.secondary_conflicts),
                "secondary_conflict_labels": [
                    CONFLICT_LABELS[value] for value in plan.secondary_conflicts
                ],
                "priority_order": [
                    conflict_type
                    for conflict_type in CONFLICT_PRIORITY
                    if conflict_type == plan.primary_conflict
                    or conflict_type in plan.secondary_conflicts
                ],
                "evidence": list(plan.conflict_evidence),
                "reconstruction": {
                    "candidate_set": "candidates.json#/candidate_sets/%s" % incident_id,
                    "occupancy_curve": "occupancy_curve.json",
                    "station_ledger": "stations.json#/final_ledger",
                },
            }
        )
    return {
        "rule": "primary conflict priority: vehicle_shortage > personnel_shortage > distance_exceeded",
        "primary_priority": list(CONFLICT_PRIORITY),
        "counts": counts,
        "total": len(items),
        "items": items,
    }


def _validation(
    result: Dict[str, Any],
    world: SampleWorld,
    occupancy: Dict[str, Any],
    candidate_sets: Dict[str, Any],
    final_comparison: Dict[str, Any],
) -> Dict[str, Any]:
    incidents = {item["incident_id"]: item for item in result["incidents"]}
    plans = result["incremental_plans"]
    checks: List[Dict[str, Any]] = []

    def check(name: str, passed: bool, detail: str) -> None:
        checks.append({"name": name, "passed": bool(passed), "detail": detail})

    candidate_basis_ok = True
    candidate_travel_ok = True
    empty_markers_ok = True
    for incident_id, candidate_set in candidate_sets.items():
        primary_info = candidate_set["primary"]
        empty_markers_ok = empty_markers_ok and (
            primary_info["empty_marker"] == "NO_PRIMARY_CANDIDATE"
            if primary_info["empty"]
            else primary_info["empty_marker"] is None
        )
        for role in ("primary", "reinforce", "water_supply"):
            for item in candidate_set[role]["items"]:
                candidate_basis_ok = candidate_basis_ok and bool(item["basis"])
                expected = world.travel_minutes[item["station_id"]][
                    incidents[incident_id]["grid"]
                ]
                candidate_travel_ok = (
                    candidate_travel_ok and item["travel_minutes"] == expected
                )
    check("candidate_basis_present", candidate_basis_ok, "所有候选均记录筛选依据")
    check("candidate_travel_matches_matrix", candidate_travel_ok, "候选到场时长来自矩阵")
    check(
        "empty_primary_candidate_marked",
        empty_markers_ok,
        "空主战候选集使用 NO_PRIMARY_CANDIDATE 单独标记",
    )

    primary_travel_ok = True
    deadline_flag_ok = True
    service_flag_ok = True
    conflict_coverage_ok = True
    conflict_priority_ok = True
    unique_station_ok = True
    required_counts_ok = True
    allocation_station_ok = True
    for incident_id, plan in plans.items():
        incident = incidents[incident_id]
        if plan.primary is not None:
            expected = world.travel_minutes[plan.primary.station_id][incident["grid"]]
            primary_travel_ok = (
                primary_travel_ok
                and plan.primary.travel_minutes == expected
                and plan.estimated_arrival_minutes == expected
            )
        deadline_flag_ok = deadline_flag_ok and plan.within_deadline == (
            plan.primary is not None
            and plan.estimated_arrival_minutes is not None
            and plan.estimated_arrival_minutes <= incident["deadline_minutes"]
        )
        expected_complete = (
            plan.primary is not None
            and len(plan.supports) >= incident["required_support_vehicles"]
            and len(plan.water) >= incident["required_water_groups"]
        )
        service_flag_ok = service_flag_ok and plan.service_complete == expected_complete
        if not (plan.within_deadline and plan.service_complete):
            conflict_coverage_ok = conflict_coverage_ok and plan.primary_conflict is not None
        if plan.primary_conflict is not None:
            conflict_priority_ok = (
                conflict_priority_ok
                and plan.primary_conflict in CONFLICT_PRIORITY
                and all(
                    value in CONFLICT_PRIORITY
                    for value in plan.secondary_conflicts
                )
                and CONFLICT_PRIORITY.index(plan.primary_conflict)
                < min(
                    [
                        CONFLICT_PRIORITY.index(value)
                        for value in plan.secondary_conflicts
                    ]
                    or [len(CONFLICT_PRIORITY)]
                )
            )
        station_ids = [allocation.station_id for allocation in plan.allocations()]
        unique_station_ok = unique_station_ok and len(station_ids) == len(set(station_ids))
        required_counts_ok = required_counts_ok and (
            len(plan.supports) <= incident["required_support_vehicles"]
            and len(plan.water) <= incident["required_water_groups"]
        )
        allocation_station_ok = allocation_station_ok and all(
            allocation.station_id in world.travel_minutes for allocation in plan.allocations()
        )
    check("primary_travel_matches_matrix", primary_travel_ok, "主战及估计到场时长与矩阵一致")
    check("deadline_flag_consistent", deadline_flag_ok, "逐警情时限布尔值可复核")
    check("service_complete_flag_consistent", service_flag_ok, "服务完整标记可复核")
    check(
        "conflict_attribution_present",
        conflict_coverage_ok,
        "所有超时或未满编警情均有主归因",
    )
    check("conflict_priority_order", conflict_priority_ok, "多冲突按车辆、人员、距离排序")
    check("unique_station_per_incident", unique_station_ok, "同一警情各编组不重复占用同一站")
    check("no_over_allocation", required_counts_ok, "增援和供水不超过需求数量")
    check("allocation_station_exists", allocation_station_ok, "所有编组站点均存在于台账")

    outside_scope_ok = all(
        event["untouched_scope"]["outside_scope_unchanged"]
        for event in result["event_reports"]
    )
    check(
        "outside_scope_unchanged",
        outside_scope_ok,
        "逐事件证明受影响范围外编组字段完全未改动",
    )
    check(
        "occupancy_no_overload",
        occupancy["overload_count"] == 0,
        "占用曲线不存在车辆或人员超载",
    )
    check(
        "occupancy_trace_complete",
        occupancy["trace_complete"],
        "所有编组均出现在对应站点占用段",
    )
    check(
        "full_comparison_first_difference_valid",
        final_comparison["first_difference"]
        == (
            next(
                (
                    {
                        "incident_id": item["incident_id"],
                        "fields": item["differences"],
                    }
                    for item in final_comparison["comparisons"]
                    if not item["same"]
                ),
                None,
            )
        ),
        "首个差异警情与逐警情比较结果一致",
    )
    accounting = _station_accounting(world, list(result["_final_stations"]))
    check(
        "station_vehicle_personnel_conservation",
        accounting["all_stations_conserved"],
        "站点初始库存加事件增减等于最终台账",
    )

    passed = all(item["passed"] for item in checks)
    return {
        "passed": passed,
        "check_count": len(checks),
        "failed_count": sum(1 for item in checks if not item["passed"]),
        "checks": checks,
        "station_accounting": accounting,
    }


def _summary_markdown(
    seed: int,
    batches: int,
    world: SampleWorld,
    result: Dict[str, Any],
    occupancy: Dict[str, Any],
    conflicts: Dict[str, Any],
    final_comparison: Dict[str, Any],
    validation: Dict[str, Any],
) -> str:
    incident_count = len(result["incidents"])
    plan_count = len(result["incremental_plans"])
    service_complete = sum(
        1 for plan in result["incremental_plans"].values() if plan.service_complete
    )
    within = sum(
        1 for plan in result["incremental_plans"].values() if plan.within_deadline
    )
    lines = [
        "# 城市消防调度增量重排报告",
        "",
        "- 确定性种子：`%d`" % seed,
        "- 批次数：`%d`" % batches,
        "- 事件数：`%d`" % len(world.events),
        "- 警情数：`%d`" % incident_count,
        "- 编组方案数：`%d`" % plan_count,
        "- 主战时限满足警情数：`%d`" % within,
        "- 增援与供水完整警情数：`%d`" % service_complete,
        "- 约束冲突警情数：`%d`" % conflicts["total"],
        "",
        "## 增量与全量一致性",
        "",
        "- 逐警情比较字段：%s"
        % ", ".join("`%s`" % field for field in final_comparison["comparison_fields"]),
        "- 相同警情数：`%d`" % final_comparison["same_count"],
        "- 不一致警情数：`%d`" % final_comparison["divergent_count"],
        "- 首个差异：`%s`"
        % (
            "无"
            if final_comparison["first_difference"] is None
            else json.dumps(
                final_comparison["first_difference"],
                ensure_ascii=False,
                sort_keys=True,
            )
        ),
        "- 逐事件范围外未改动：`%s`"
        % (
            "是"
            if all(
                event["untouched_scope"]["outside_scope_unchanged"]
                for event in result["event_reports"]
            )
            else "否"
        ),
        "",
        "## 占用与守恒",
        "",
        "- 编组条数：`%d`" % occupancy["allocation_count"],
        "- 占用曲线超载段数：`%d`" % occupancy["overload_count"],
        "- 编组追踪完整：`%s`" % ("是" if occupancy["trace_complete"] else "否"),
        "- 站点车辆与人员守恒：`%s`"
        % (
            "是"
            if validation["station_accounting"]["all_stations_conserved"]
            else "否"
        ),
        "- 基础校验项：`%d` 通过 / `%d` 失败"
        % (
            validation["check_count"] - validation["failed_count"],
            validation["failed_count"],
        ),
        "",
        "## 输出文件",
        "",
        "`stations.json`、`events.json`、`incidents.json`、`candidates.json`、"
        "`dispatch_incremental.json`、`dispatch_full.json`、`conflicts.json`、"
        "`consistency_report.json`、`occupancy_curve.json`、`validation.json`。",
        "",
    ]
    return "\n".join(lines)


def build_outputs(seed: int, batches: int) -> Dict[str, Any]:
    world = generate_sample(seed, batches)
    simulation = Simulation(world)
    result = simulation.run()
    final_order = result["incident_order"]
    final_stations = [simulation.stations[key] for key in sorted(simulation.stations)]
    final_candidates_models = build_candidate_sets(
        list(simulation.incidents.values()),
        final_stations,
        world.travel_minutes,
    )
    final_candidate_payload = {
        incident_id: final_candidates_models[incident_id].to_dict()
        for incident_id in final_order
    }
    final_comparison = compare_plans(
        result["incremental_plans"], result["full_plans"], final_order
    )
    occupancy = build_occupancy_curve(
        result["incremental_plans"],
        final_order,
        final_stations,
        [event.at for event in world.events],
    )
    conflicts = _conflicts(
        result["incremental_plans"],
        final_order,
        simulation.incidents,
    )
    result["_final_stations"] = final_stations
    validation = _validation(
        result,
        world,
        occupancy,
        final_candidate_payload,
        final_comparison,
    )

    station_document = {
        "seed": seed,
        "batches": batches,
        "initial_ledger": [station.to_dict() for station in world.initial_stations],
        "final_ledger": [station.to_dict() for station in final_stations],
        "travel_minutes": world.travel_minutes,
    }
    event_document = {
        "seed": seed,
        "batches": batches,
        "event_count": len(world.events),
        "events": [event.to_dict() for event in world.events],
    }
    incident_document = {
        "seed": seed,
        "batches": batches,
        "incident_count": len(result["incidents"]),
        "incidents": result["incidents"],
    }
    candidate_document = {
        "seed": seed,
        "batches": batches,
        "incident_count": len(final_candidate_payload),
        "candidate_sets": final_candidate_payload,
    }
    incremental_document = {
        "seed": seed,
        "batches": batches,
        "logical_time": result["final_logical_time"],
        "plan_count": len(result["incremental_plans"]),
        "plans": [
            result["incremental_plans"][incident_id].to_dict()
            for incident_id in final_order
            if incident_id in result["incremental_plans"]
        ],
        "exchanges": result["exchanges"],
    }
    full_document = {
        "seed": seed,
        "batches": batches,
        "logical_time": result["final_logical_time"],
        "plan_count": len(result["full_plans"]),
        "plans": [
            result["full_plans"][incident_id].to_dict()
            for incident_id in final_order
            if incident_id in result["full_plans"]
        ],
    }
    consistency_document = {
        "seed": seed,
        "batches": batches,
        "event_count": len(result["event_reports"]),
        "final_plan_comparison": final_comparison,
        "events": result["event_reports"],
        "conclusion": {
            "final_all_same": final_comparison["all_same"],
            "final_first_difference": final_comparison["first_difference"],
            "outside_scope_unchanged_all_events": all(
                event["untouched_scope"]["outside_scope_unchanged"]
                for event in result["event_reports"]
            ),
        },
    }
    occupancy_document = {
        "seed": seed,
        "batches": batches,
        "logical_time": result["final_logical_time"],
        **occupancy,
    }
    conflict_document = {
        "seed": seed,
        "batches": batches,
        **conflicts,
    }
    summary = _summary_markdown(
        seed,
        batches,
        world,
        result,
        occupancy,
        conflicts,
        final_comparison,
        validation,
    )
    documents: Dict[str, Any] = {
        "stations.json": station_document,
        "events.json": event_document,
        "incidents.json": incident_document,
        "candidates.json": candidate_document,
        "dispatch_incremental.json": incremental_document,
        "dispatch_full.json": full_document,
        "conflicts.json": conflict_document,
        "consistency_report.json": consistency_document,
        "occupancy_curve.json": occupancy_document,
        "validation.json": validation,
    }
    documents["summary.md"] = summary + "\n"
    return documents


def serialised_documents(documents: Dict[str, Any]) -> Dict[str, bytes]:
    result: Dict[str, bytes] = {}
    for name, value in documents.items():
        if name.endswith(".md"):
            result[name] = str(value).encode("utf-8")
        else:
            result[name] = stable_json_bytes(value)
    return result


def make_manifest(serialised: Dict[str, bytes]) -> Dict[str, Any]:
    return {
        "algorithm": "sha256",
        "files": [
            {
                "name": name,
                "size": len(serialised[name]),
                "sha256": sha256_bytes(serialised[name]),
            }
            for name in sorted(serialised)
        ],
    }
