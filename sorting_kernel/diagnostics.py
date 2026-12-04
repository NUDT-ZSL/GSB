"""Throughput, utilization, SLA grouping, and bottleneck diagnosis."""

from __future__ import annotations

from collections import defaultdict
from fractions import Fraction
from typing import Any

from .model import format_time


def _num(value: Any) -> float:
    if value is None:
        return 0.0
    if isinstance(value, Fraction):
        return float(value)
    return float(value)


def _mean(values: list[Fraction]) -> Fraction | None:
    if not values:
        return None
    return sum(values, Fraction(0)) / len(values)


def build_diagnostics(result: Any) -> dict[str, Any]:
    scenario = result.scenario
    packages = result.packages
    intervals = result.congestion_intervals
    impacts = result.failure_impacts

    global_start = min(
        [package["release_time"] for package in packages] + [Fraction(0)]
    )
    global_end = max(
        [package["completion_time"] for package in packages if package.get("completion_time") is not None]
        + [event.end for event in scenario.events]
        + [Fraction(0)]
    )
    global_span = max(global_end - global_start, Fraction(1))

    edge_stats = _edge_statistics(scenario, packages, intervals, global_span)
    node_stats = _node_statistics(scenario, packages)
    device_stats = _device_statistics(scenario, packages, intervals, global_span)
    sla = _sla_statistics(packages)
    bottleneck = _bottleneck_diagnosis(
        scenario, packages, intervals, impacts, edge_stats, device_stats, sla
    )

    return {
        "time_span": {"start": global_start, "end": global_end, "duration": global_span},
        "throughput": {
            "edges": edge_stats,
            "nodes": node_stats,
            "devices": {device_id: stats for device_id, stats in device_stats.items()},
        },
        "device_utilization": device_stats,
        "sla": sla,
        "bottleneck_diagnosis": bottleneck,
        "impact_summary": _impact_summary(impacts),
    }


def _edge_statistics(
    scenario: Any,
    packages: list[dict[str, Any]],
    intervals: list[Any],
    global_span: Fraction,
) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    intervals_by_edge: dict[str, list[Any]] = defaultdict(list)
    for interval in intervals:
        if interval.resource_type == "edge":
            intervals_by_edge[interval.resource_id].append(interval)

    for edge in scenario.edge_list():
        legs = [
            leg
            for package in packages
            for leg in package.get("legs", [])
            if leg["edge_id"] == edge.id
        ]
        entries = len(legs)
        exits = sum(1 for leg in legs if leg.get("exit_time") is not None)
        total_wait = sum((leg.get("wait_before_entry") or Fraction(0)) for leg in legs)
        max_wait = max((leg.get("wait_before_entry") or Fraction(0) for leg in legs), default=Fraction(0))
        max_occupancy = _max_concurrent_intervals(
            [(leg["entry_time"], leg["exit_time"]) for leg in legs]
        )
        edge_intervals = intervals_by_edge.get(edge.id, [])
        congestion_duration = sum(
            (interval.duration or Fraction(0)) for interval in edge_intervals
        )
        peak_backlog = max((interval.peak_backlog for interval in edge_intervals), default=0)
        peak_queue = max((interval.peak_queue for interval in edge_intervals), default=0)
        avg_occupancy = _average_occupancy(
            [(leg["entry_time"], leg["exit_time"]) for leg in legs], global_span
        )
        stats[edge.id] = {
            "edge_id": edge.id,
            "from_node": edge.source,
            "to_node": edge.target,
            "length": edge.length,
            "speed": edge.speed,
            "travel_time": edge.travel_time,
            "capacity": edge.capacity,
            "entries": entries,
            "exits": exits,
            "throughput_per_time": entries / global_span if global_span else Fraction(0),
            "max_in_transit": max_occupancy,
            "average_in_transit": avg_occupancy,
            "max_occupancy_ratio": max_occupancy / edge.capacity,
            "total_entry_wait": total_wait,
            "max_entry_wait": max_wait,
            "congestion_count": len(edge_intervals),
            "congestion_duration": congestion_duration,
            "peak_backlog": peak_backlog,
            "peak_queue": peak_queue,
            "congestion_intervals": [interval.id for interval in edge_intervals],
        }
    return stats


def _node_statistics(scenario: Any, packages: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    for node in scenario.nodes.values():
        visits = [
            visit
            for package in packages
            for visit in package.get("node_visits", [])
            if visit["node_id"] == node.id
        ]
        package_ids = {
            package["id"]
            for package in packages
            for visit in package.get("node_visits", [])
            if visit["node_id"] == node.id
        }
        sorted_count = sum(
            1
            for package in packages
            for visit in package.get("node_visits", [])
            if visit["node_id"] == node.id and visit.get("sort_complete_time") is not None
        )
        stats[node.id] = {
            "node_id": node.id,
            "name": node.name,
            "kind": node.kind,
            "visit_count": len(visits),
            "package_count": len(package_ids),
            "sort_completed": sorted_count,
            "device_id": node.device.id if node.device else None,
        }
    return stats


def _device_statistics(
    scenario: Any,
    packages: list[dict[str, Any]],
    intervals: list[Any],
    global_span: Fraction,
) -> dict[str, dict[str, Any]]:
    stats: dict[str, dict[str, Any]] = {}
    intervals_by_device: dict[str, list[Any]] = defaultdict(list)
    for interval in intervals:
        if interval.resource_type == "device" and interval.device_id:
            intervals_by_device[interval.device_id].append(interval)

    for device in scenario.device_list():
        sort_visits: list[tuple[dict[str, Any], dict[str, Any]]] = []
        for package in packages:
            for visit in package.get("node_visits", []):
                if visit.get("device_id") == device.id and visit.get("sort_start_time") is not None:
                    sort_visits.append((package, visit))
        completed_visits = [
            (package, visit) for package, visit in sort_visits if visit.get("sort_complete_time") is not None
        ]
        busy_time = sum(
            (visit["sort_complete_time"] - visit["sort_start_time"] for _package, visit in completed_visits),
            Fraction(0),
        )
        queue_waits = [visit["queue_wait"] for _package, visit in completed_visits if visit.get("queue_wait") is not None]
        first_start = min((visit["sort_start_time"] for _package, visit in completed_visits), default=None)
        last_complete = max((visit["sort_complete_time"] for _package, visit in completed_visits), default=None)
        observation_span = (last_complete - first_start) if first_start is not None and last_complete is not None else Fraction(0)
        utilization = busy_time / observation_span if observation_span > 0 else Fraction(0)
        utilization_global = busy_time / global_span if global_span > 0 else Fraction(0)
        device_intervals = intervals_by_device.get(device.id, [])
        downtime = sum(
            (event.end - event.start for event in scenario.events if event.device_id == device.id),
            Fraction(0),
        )
        wait_by_priority: dict[int, list[Fraction]] = defaultdict(list)
        violation_by_priority: dict[int, int] = defaultdict(int)
        for package, visit in completed_visits:
            if visit.get("queue_wait") is not None:
                wait_by_priority[int(package["priority"])].append(visit["queue_wait"])
            if package.get("is_violation"):
                violation_by_priority[int(package["priority"])] += 1
        stats[device.id] = {
            "device_id": device.id,
            "node_id": device.node_id,
            "name": device.name,
            "rate": device.rate,
            "service_time": device.service_time,
            "capacity": device.capacity,
            "priority": device.priority,
            "queue_mode": device.queue_mode,
            "processed": len(completed_visits),
            "busy_time": busy_time,
            "observation_span": observation_span,
            "utilization": utilization,
            "utilization_percent": round(float(utilization * 100), 2),
            "utilization_global": utilization_global,
            "queue_peak": max((interval.peak_queue for interval in device_intervals), default=0),
            "backlog_peak": max((interval.peak_backlog for interval in device_intervals), default=0),
            "congestion_count": len(device_intervals),
            "congestion_duration": sum((interval.duration or Fraction(0)) for interval in device_intervals),
            "average_queue_wait": _mean(queue_waits),
            "max_queue_wait": max(queue_waits, default=Fraction(0)),
            "failure_or_maintenance_time": downtime,
            "queue_wait_by_priority": {
                str(priority): {"average": _mean(values), "max": max(values), "count": len(values)}
                for priority, values in sorted(wait_by_priority.items())
            },
            "violations_by_priority": dict(sorted(violation_by_priority.items())),
        }
    return stats


def _sla_statistics(packages: list[dict[str, Any]]) -> dict[str, Any]:
    violations = [
        {
            "package_id": package["id"],
            "destination": package["destination"],
            "priority": package["priority"],
            "arrival_time": package["arrival_time"],
            "deadline": package["deadline"],
            "completion_time": package["completion_time"],
            "delay": package["delay"],
            "final_device_id": package.get("final_device_id"),
            "alternative_device_id": package.get("alternative_device_id"),
            "final_node": package.get("final_node"),
        }
        for package in packages
        if package.get("is_violation")
    ]
    groups_map: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for package in packages:
        groups_map[(package["destination"], int(package["priority"]))].append(package)
    groups = []
    for (destination, priority), group_packages in sorted(groups_map.items(), key=lambda item: (item[0][0], item[0][1])):
        delays = [package["delay"] for package in group_packages if package.get("delay") is not None]
        violation_delays = [package["delay"] for package in group_packages if package.get("is_violation")]
        groups.append(
            {
                "destination": destination,
                "priority": priority,
                "total": len(group_packages),
                "violation_count": len(violation_delays),
                "violation_rate": len(violation_delays) / len(group_packages),
                "average_delay": _mean(violation_delays),
                "average_delay_all": _mean(delays),
                "max_delay": max(delays, default=None),
                "package_ids": [package["id"] for package in group_packages],
            }
        )
    return {
        "total_packages": len(packages),
        "violation_count": len(violations),
        "violation_rate": len(violations) / len(packages) if packages else 0,
        "violations": violations,
        "groups": groups,
    }


def _max_concurrent_intervals(intervals: list[tuple[Fraction, Fraction]]) -> int:
    if not intervals:
        return 0
    events: list[tuple[Fraction, int]] = []
    for start, end in intervals:
        events.append((start, 1))
        events.append((end, -1))
    events.sort(key=lambda item: (item[0], item[1]))
    current = peak = 0
    for _time, delta in events:
        current += delta
        peak = max(peak, current)
    return peak


def _average_occupancy(intervals: list[tuple[Fraction, Fraction]], span: Fraction) -> Fraction:
    if not intervals or span <= 0:
        return Fraction(0)
    busy_area = sum((end - start for start, end in intervals), Fraction(0))
    return busy_area / span


def _impact_summary(impacts: list[dict[str, Any]]) -> dict[str, Any]:
    by_event: dict[str, dict[str, Any]] = defaultdict(lambda: {"affected": 0, "rerouted": 0, "waited": 0, "other": 0})
    for impact in impacts:
        event_id = impact["event_id"]
        bucket = by_event[event_id]
        bucket["affected"] += 1
        decision = str(impact.get("decision") or "")
        if decision == "rerouted":
            bucket["rerouted"] += 1
        elif decision == "wait_for_recovery":
            bucket["waited"] += 1
        else:
            bucket["other"] += 1
    return dict(by_event)


def _bottleneck_diagnosis(
    scenario: Any,
    packages: list[dict[str, Any]],
    intervals: list[Any],
    impacts: list[dict[str, Any]],
    edge_stats: dict[str, dict[str, Any]],
    device_stats: dict[str, dict[str, Any]],
    sla: dict[str, Any],
) -> dict[str, Any]:
    ranked_edges = _rank_edges(edge_stats)
    ranked_devices = _rank_devices(device_stats)
    root_causes: list[dict[str, Any]] = []

    for edge in ranked_edges[:5]:
        if edge["congestion_count"] == 0 and edge["max_occupancy_ratio"] < 0.999:
            continue
        overlapping_faults = _edge_overlapping_faults(scenario, edge["edge_id"], intervals, impacts)
        causes: list[str] = []
        edge_interval_objects = [
            item for item in intervals if item.resource_type == "edge" and item.resource_id == edge["edge_id"]
        ]
        pre_fault_congestion = False
        if overlapping_faults:
            first_event_start = min(Fraction(item["start"]) for item in overlapping_faults)
            pre_fault_congestion = any(item.start_time < first_event_start for item in edge_interval_objects)
            causes.append("equipment_failure")
        if edge["max_occupancy_ratio"] >= 1 or edge["congestion_duration"] > 0:
            causes.append("capacity_shortage")
        if edge["total_entry_wait"] > 0 and not overlapping_faults:
            causes.append("capacity_shortage")
        if "capacity_shortage" in causes and (not overlapping_faults or pre_fault_congestion):
            primary = "capacity_shortage"
        elif overlapping_faults:
            primary = "equipment_failure"
        elif "priority_allocation" in causes:
            primary = "priority_allocation"
        else:
            primary = causes[0] if causes else "capacity_shortage"
        root_causes.append(
            {
                "resource_type": "edge",
                "resource_id": edge["edge_id"],
                "primary_cause": primary,
                "candidate_causes": causes or ["capacity_shortage"],
                "evidence": {
                    "congestion_intervals": edge["congestion_intervals"],
                    "congestion_duration": edge["congestion_duration"],
                    "peak_backlog": edge["peak_backlog"],
                    "capacity": edge["capacity"],
                    "max_occupancy_ratio": edge["max_occupancy_ratio"],
                    "total_entry_wait": edge["total_entry_wait"],
                    "overlapping_events": overlapping_faults,
                },
                "recommendation": _edge_recommendation(primary, edge, overlapping_faults),
            }
        )

    for device in ranked_devices[:5]:
        overlapping_faults = _device_overlapping_faults(scenario, device["device_id"], intervals)
        causes: list[str] = []
        if overlapping_faults:
            causes.append("equipment_failure")
        if _is_device_capacity_constrained(device):
            causes.append("capacity_shortage")
        priority_cause = _priority_cause(device, sla)
        if priority_cause:
            causes.append("priority_allocation")
        if not causes:
            continue
        device_interval_objects = [
            item for item in intervals
            if item.resource_type == "device" and item.device_id == device["device_id"]
        ]
        pre_fault_congestion = False
        if overlapping_faults:
            first_event_start = min(Fraction(item["start"]) for item in overlapping_faults)
            pre_fault_congestion = any(item.start_time < first_event_start for item in device_interval_objects)
        if "equipment_failure" in causes and not (
            "capacity_shortage" in causes and pre_fault_congestion
        ):
            primary = "equipment_failure"
        elif "capacity_shortage" in causes:
            primary = "capacity_shortage"
        elif "priority_allocation" in causes:
            primary = "priority_allocation"
        else:
            primary = causes[0]
        root_causes.append(
            {
                "resource_type": "device",
                "resource_id": device["device_id"],
                "node_id": device["node_id"],
                "primary_cause": primary,
                "candidate_causes": causes,
                "evidence": {
                    "utilization": device["utilization"],
                    "utilization_percent": device["utilization_percent"],
                    "queue_peak": device["queue_peak"],
                    "backlog_peak": device["backlog_peak"],
                    "capacity": device["capacity"],
                    "average_queue_wait": device["average_queue_wait"],
                    "max_queue_wait": device["max_queue_wait"],
                    "congestion_duration": device["congestion_duration"],
                    "downtime": device["failure_or_maintenance_time"],
                    "overlapping_events": overlapping_faults,
                    "priority_wait_by_priority": device["queue_wait_by_priority"],
                    "priority_violations": device["violations_by_priority"],
                },
                "recommendation": _device_recommendation(primary, device, priority_cause),
            }
        )

    root_causes.sort(key=lambda item: _cause_severity(item), reverse=True)
    primary_edge = next((item for item in root_causes if item["resource_type"] == "edge"), None)
    primary_device = next((item for item in root_causes if item["resource_type"] == "device"), None)
    summary = _compose_summary(root_causes, ranked_edges, ranked_devices, sla)
    return {
        "ranked_edges": ranked_edges,
        "ranked_devices": ranked_devices,
        "root_causes": root_causes,
        "primary_edge_bottleneck": primary_edge["resource_id"] if primary_edge else (ranked_edges[0]["edge_id"] if ranked_edges else None),
        "primary_device_bottleneck": primary_device["resource_id"] if primary_device else (ranked_devices[0]["device_id"] if ranked_devices else None),
        "summary": summary,
        "cause_legend": {
            "capacity_shortage": "处理/通过能力不足，扩容线路或分拣速率",
            "equipment_failure": "故障或维护窗口导致停机与改派",
            "priority_allocation": "严格优先级调度使低优先级包裹等待和违约集中",
        },
    }


def _rank_edges(edge_stats: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = list(edge_stats.values())
    for item in ranked:
        congestion_seconds = _num(item["congestion_duration"])
        wait_seconds = _num(item["total_entry_wait"])
        ratio = _num(item["max_occupancy_ratio"])
        item["bottleneck_score"] = round(
            congestion_seconds * 10 + wait_seconds * 0.2 + ratio * 20 + item["congestion_count"] * 5,
            6,
        )
    ranked.sort(key=lambda item: (-item["bottleneck_score"], item["edge_id"]))
    return ranked


def _rank_devices(device_stats: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    ranked = list(device_stats.values())
    for item in ranked:
        utilization = _num(item["utilization"])
        queue_ratio = item["backlog_peak"] / max(item["capacity"], 1)
        wait = _num(item["max_queue_wait"])
        congestion = _num(item["congestion_duration"])
        downtime = _num(item["failure_or_maintenance_time"])
        item["bottleneck_score"] = round(
            utilization * 40 + queue_ratio * 25 + wait * 0.5 + congestion * 5 + downtime * 8,
            6,
        )
    ranked.sort(key=lambda item: (-item["bottleneck_score"], item["device_id"]))
    return ranked


def _is_device_capacity_constrained(device: dict[str, Any]) -> bool:
    utilization = _num(device["utilization"])
    return (
        utilization >= 0.85
        or device["queue_peak"] >= device["capacity"]
        or _num(device["average_queue_wait"]) >= _num(device["service_time"]) * 2
        or device["congestion_count"] > 0
    )


def _priority_cause(device: dict[str, Any], sla: dict[str, Any]) -> bool:
    waits = device.get("queue_wait_by_priority", {})
    if len(waits) < 2:
        return False
    high = waits.get("1") or waits.get("2")
    low = waits.get("3") or waits.get("4") or waits.get("5")
    if not high or not low:
        return False
    high_avg = _num(high.get("average"))
    low_avg = _num(low.get("average"))
    low_violations = sum(
        count for priority, count in device.get("violations_by_priority", {}).items() if int(priority) >= 3
    )
    return low_avg > high_avg * 1.25 and low_violations > 0


def _edge_overlapping_faults(
    scenario: Any, edge_id: str, intervals: list[Any], impacts: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    edge = scenario.edges.get(edge_id)
    if edge is None:
        return []
    connected_device_ids = set()
    target_device = scenario.device_for_node(edge.target)
    if target_device:
        connected_device_ids.add(target_device.id)
    source_device = scenario.device_for_node(edge.source)
    if source_device:
        connected_device_ids.add(source_device.id)
    for device in scenario.device_list():
        for candidate_edge in scenario.edges.values():
            if candidate_edge.id == edge_id and candidate_edge.target == device.node_id:
                connected_device_ids.add(device.id)
    event_by_device = {
        event.id: event for event in scenario.events if event.device_id in connected_device_ids
    }
    result = []
    edge_intervals = [item for item in intervals if item.resource_type == "edge" and item.resource_id == edge_id]
    route_used_event_ids: set[str] = set()
    for impact in impacts:
        for decision in impact.get("decision_trace", []):
            if edge_id in (decision.get("route_edge_ids") or []):
                route_used_event_ids.add(impact["event_id"])
    relevant_event_ids = set(event_by_device) | route_used_event_ids
    for event_id in relevant_event_ids:
        event = next((item for item in scenario.events if item.id == event_id), None)
        if event is None:
            continue
        overlaps = any(
            interval.start_time < event.end and event.start < (interval.end_time or interval.start_time)
            for interval in edge_intervals
        )
        affected = [impact for impact in impacts if impact["event_id"] == event_id]
        route_used = event_id in route_used_event_ids
        if overlaps or affected or route_used:
            result.append(
                {
                    "event_id": event_id,
                    "device_id": event.device_id,
                    "start": event.start,
                    "end": event.end,
                    "affected_package_count": len(affected),
                    "route_used": route_used,
                    "interval_overlap": overlaps,
                }
            )
    return result


def _device_overlapping_faults(scenario: Any, device_id: str, intervals: list[Any]) -> list[dict[str, Any]]:
    result = []
    for event in scenario.events:
        if event.device_id != device_id:
            continue
        device_intervals = [
            interval for interval in intervals
            if interval.resource_type == "device" and interval.device_id == device_id
        ]
        overlaps_congestion = any(
            interval.start_time < event.end and event.start < (interval.end_time or interval.start_time)
            for interval in device_intervals
        )
        result.append(
            {
                "event_id": event.id,
                "start": event.start,
                "end": event.end,
                "type": event.type,
                "interval_overlap": overlaps_congestion,
            }
        )
    return result


def _congestion_mostly_overlaps_events(edge: dict[str, Any], scenario: Any) -> bool:
    # Without interval objects here, use reported overlap presence and duration
    # comparison through evidence supplied by caller is not available; keep a
    # conservative classification based on congestion count.
    return bool(edge.get("overlapping_events")) and edge.get("congestion_count", 0) <= 2


def _primary_cause(causes: list[str], *, fault_overlap: bool, edge: bool) -> str:
    if "equipment_failure" in causes and fault_overlap:
        return "equipment_failure"
    if edge and "capacity_shortage" in causes:
        return "capacity_shortage"
    if "capacity_shortage" in causes:
        return "capacity_shortage"
    if "priority_allocation" in causes:
        return "priority_allocation"
    return causes[0] if causes else "capacity_shortage"


def _cause_severity(item: dict[str, Any]) -> float:
    evidence = item["evidence"]
    score = 0.0
    score += _num(evidence.get("congestion_duration")) * 10
    score += _num(evidence.get("utilization")) * 40
    score += _num(evidence.get("total_entry_wait")) * 0.2
    score += len(evidence.get("overlapping_events", [])) * 20
    if item.get("primary_cause") == "equipment_failure":
        score += 30
    return score


def _edge_recommendation(primary: str, edge: dict[str, Any], faults: list[dict[str, Any]]) -> str:
    if primary == "equipment_failure":
        return f"优先恢复/绕行故障设备关联线路；核查 {edge['edge_id']} 的故障期改派路径。"
    return f"扩容边 {edge['edge_id']}（当前容量 {edge['capacity']}，峰值积压 {edge['peak_backlog']}）或调整上游到达节奏。"


def _device_recommendation(primary: str, device: dict[str, Any], priority_cause: bool) -> str:
    if primary == "equipment_failure":
        return f"按窗口恢复设备 {device['device_id']}，并校验替代分拣口负载与绕行边容量。"
    if primary == "priority_allocation" or priority_cause:
        return f"调整设备 {device['device_id']} 的优先级/队列策略，避免低优先级包裹长期等待。"
    return f"提高设备 {device['device_id']} 处理速率或增加分拣口；当前利用率 {device['utilization_percent']}%、队列峰值 {device['queue_peak']}。"


def _compose_summary(
    root_causes: list[dict[str, Any]],
    ranked_edges: list[dict[str, Any]],
    ranked_devices: list[dict[str, Any]],
    sla: dict[str, Any],
) -> str:
    parts: list[str] = []
    edge = ranked_edges[0] if ranked_edges else None
    device = ranked_devices[0] if ranked_devices else None
    if edge and edge.get("congestion_count"):
        parts.append(
            f"最突出线路段为 {edge['edge_id']}（{edge['from_node']}->{edge['to_node']}），"
            f"拥堵 {edge['congestion_count']} 段、累计 {format_time(edge['congestion_duration'])} 个逻辑时刻"
        )
    if device and device.get("processed"):
        parts.append(
            f"最突出分拣设备为 {device['device_id']}，利用率 {device['utilization_percent']}%，"
            f"排队峰值 {device['queue_peak']}"
        )
    if sla["violation_count"]:
        parts.append(f"承诺时效违约 {sla['violation_count']}/{sla['total_packages']} 件")
    causes = {item["primary_cause"] for item in root_causes}
    if causes:
        parts.append("根因判定：" + "、".join(sorted(causes, key=lambda value: ["capacity_shortage", "equipment_failure", "priority_allocation"].index(value))))
    return "；".join(parts) + "。" if parts else "未发现明显拥堵或时效风险。"


def diff_diagnostics(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    before_b = before.get("bottleneck_diagnosis", {})
    after_b = after.get("bottleneck_diagnosis", {})
    edge_changes = []
    before_edges = {item["edge_id"]: item for item in before_b.get("ranked_edges", [])}
    after_edges = {item["edge_id"]: item for item in after_b.get("ranked_edges", [])}
    for edge_id in sorted(set(before_edges) | set(after_edges)):
        old = before_edges.get(edge_id, {})
        new = after_edges.get(edge_id, {})
        changes = {}
        for field in ("bottleneck_score", "congestion_count", "congestion_duration", "peak_backlog", "max_entry_wait"):
            old_value = old.get(field)
            new_value = new.get(field)
            if old_value != new_value:
                changes[field] = {"before": old_value, "after": new_value}
        if changes:
            edge_changes.append({"edge_id": edge_id, "changes": changes})
    device_changes = []
    before_devices = {item["device_id"]: item for item in before_b.get("ranked_devices", [])}
    after_devices = {item["device_id"]: item for item in after_b.get("ranked_devices", [])}
    for device_id in sorted(set(before_devices) | set(after_devices)):
        old = before_devices.get(device_id, {})
        new = after_devices.get(device_id, {})
        changes = {}
        for field in (
            "bottleneck_score",
            "utilization",
            "utilization_percent",
            "queue_peak",
            "average_queue_wait",
            "max_queue_wait",
            "congestion_count",
            "queue_wait_by_priority",
            "violations_by_priority",
        ):
            if old.get(field) != new.get(field):
                changes[field] = {"before": old.get(field), "after": new.get(field)}
        if changes:
            device_changes.append({"device_id": device_id, "changes": changes})
    sla_before = before.get("sla", {})
    sla_after = after.get("sla", {})
    root_before = [
        {"resource_type": item["resource_type"], "resource_id": item["resource_id"], "primary_cause": item["primary_cause"]}
        for item in before_b.get("root_causes", [])
    ]
    root_after = [
        {"resource_type": item["resource_type"], "resource_id": item["resource_id"], "primary_cause": item["primary_cause"]}
        for item in after_b.get("root_causes", [])
    ]
    return {
        "summary_before": before_b.get("summary"),
        "summary_after": after_b.get("summary"),
        "primary_edge_before": before_b.get("primary_edge_bottleneck"),
        "primary_edge_after": after_b.get("primary_edge_bottleneck"),
        "primary_device_before": before_b.get("primary_device_bottleneck"),
        "primary_device_after": after_b.get("primary_device_bottleneck"),
        "sla_before": {"violation_count": sla_before.get("violation_count"), "violation_rate": sla_before.get("violation_rate")},
        "sla_after": {"violation_count": sla_after.get("violation_count"), "violation_rate": sla_after.get("violation_rate")},
        "edge_changes": edge_changes,
        "device_changes": device_changes,
        "root_cause_before": root_before,
        "root_cause_after": root_after,
        "changed": bool(edge_changes or device_changes or sla_before.get("violation_count") != sla_after.get("violation_count")),
    }
