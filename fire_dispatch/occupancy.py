"""Station vehicle/personnel occupancy curve derived directly from allocations."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Sequence, Set

from .model import IncidentPlan, Station


RISK_RATIO = 0.8


def build_occupancy_curve(
    plans: Dict[str, IncidentPlan],
    incident_order: Sequence[str],
    stations: Sequence[Station],
    event_times: Iterable[int],
) -> Dict[str, Any]:
    allocations = []
    for incident_id in incident_order:
        plan = plans.get(incident_id)
        if plan is None:
            continue
        allocations.extend(plan.allocations())
    allocations.sort(key=lambda item: (item.start, item.end, item.allocation_id))

    boundaries: Set[int] = set(int(value) for value in event_times)
    for allocation in allocations:
        boundaries.add(allocation.start)
        boundaries.add(allocation.end)
    ordered_boundaries = sorted(boundaries)
    if not ordered_boundaries:
        ordered_boundaries = [0]
    segments = [
        (ordered_boundaries[index], ordered_boundaries[index + 1])
        for index in range(len(ordered_boundaries) - 1)
    ]
    if not segments:
        segments = [(ordered_boundaries[0], ordered_boundaries[0])]

    event_time_set = set(int(value) for value in event_times)
    station_payloads: List[Dict[str, Any]] = []
    allocation_ids_seen: Set[str] = set()
    overloads: List[Dict[str, Any]] = []
    for station in sorted(stations, key=lambda item: item.station_id):
        station_segments: List[Dict[str, Any]] = []
        peak_vehicles = 0
        peak_personnel = 0
        peak_vehicle_at = ordered_boundaries[0] if ordered_boundaries else 0
        peak_personnel_at = ordered_boundaries[0] if ordered_boundaries else 0
        risk_intervals: List[Dict[str, Any]] = []
        overload_intervals: List[Dict[str, Any]] = []
        station_allocation_ids: List[str] = []
        for start, end in segments:
            active = [
                allocation
                for allocation in allocations
                if allocation.station_id == station.station_id
                and allocation.start < end
                and allocation.end > start
            ]
            used_vehicles_by_type = {
                vehicle_type: 0 for vehicle_type in station.vehicles
            }
            used_personnel = 0
            for allocation in active:
                used_vehicles_by_type[allocation.vehicle_type] = (
                    used_vehicles_by_type.get(allocation.vehicle_type, 0)
                    + allocation.vehicles
                )
                used_personnel += allocation.personnel
                allocation_ids_seen.add(allocation.allocation_id)
                if allocation.allocation_id not in station_allocation_ids:
                    station_allocation_ids.append(allocation.allocation_id)
            used_vehicles = sum(used_vehicles_by_type.values())
            active_ids = sorted(allocation.allocation_id for allocation in active)
            record = {
                "start": start,
                "end": end,
                "event_boundary": start in event_time_set,
                "used_vehicles": used_vehicles,
                "used_vehicles_by_type": used_vehicles_by_type,
                "used_personnel": used_personnel,
                "vehicle_capacity": sum(station.vehicles.values()),
                "personnel_capacity": station.personnel,
                "allocation_ids": active_ids,
            }
            station_segments.append(record)
            if used_vehicles > peak_vehicles:
                peak_vehicles = used_vehicles
                peak_vehicle_at = start
            if used_personnel > peak_personnel:
                peak_personnel = used_personnel
                peak_personnel_at = start

            vehicle_ratio = (
                used_vehicles / float(sum(station.vehicles.values()))
                if sum(station.vehicles.values()) > 0
                else 0.0
            )
            personnel_ratio = (
                used_personnel / float(station.personnel)
                if station.personnel > 0
                else 0.0
            )
            max_ratio = max(vehicle_ratio, personnel_ratio)
            is_overload = (
                used_vehicles > sum(station.vehicles.values())
                or used_personnel > station.personnel
            )
            if is_overload:
                item = {
                    "station_id": station.station_id,
                    "start": start,
                    "end": end,
                    "used_vehicles": used_vehicles,
                    "vehicle_capacity": sum(station.vehicles.values()),
                    "used_personnel": used_personnel,
                    "personnel_capacity": station.personnel,
                    "allocation_ids": active_ids,
                }
                overload_intervals.append(item)
                overloads.append(item)
            elif max_ratio >= RISK_RATIO:
                risk_intervals.append(
                    {
                        "start": start,
                        "end": end,
                        "use_ratio": round(max_ratio, 4),
                        "used_vehicles": used_vehicles,
                        "vehicle_capacity": sum(station.vehicles.values()),
                        "used_personnel": used_personnel,
                        "personnel_capacity": station.personnel,
                        "allocation_ids": active_ids,
                    }
                )
        station_payloads.append(
            {
                "station_id": station.station_id,
                "name": station.name,
                "district": station.district,
                "vehicle_inventory": dict(station.vehicles),
                "personnel_inventory": station.personnel,
                "peak_used_vehicles": peak_vehicles,
                "peak_used_personnel": peak_personnel,
                "peak_vehicle_at": peak_vehicle_at,
                "peak_personnel_at": peak_personnel_at,
                "risk_ratio_threshold": RISK_RATIO,
                "risk_intervals": risk_intervals,
                "overload_intervals": overload_intervals,
                "allocation_ids": station_allocation_ids,
                "segments": station_segments,
            }
        )

    all_allocation_ids = sorted(allocation.allocation_id for allocation in allocations)
    missing_allocation_ids = sorted(set(all_allocation_ids) - allocation_ids_seen)
    station_ids = {station.station_id for station in stations}
    unknown_station_allocations = [
        allocation.allocation_id
        for allocation in allocations
        if allocation.station_id not in station_ids
    ]
    return {
        "boundary_times": ordered_boundaries,
        "event_times": sorted(event_time_set),
        "risk_ratio_threshold": RISK_RATIO,
        "stations": station_payloads,
        "allocation_count": len(allocations),
        "overload_count": len(overloads),
        "overload_intervals": overloads,
        "trace_complete": not missing_allocation_ids and not unknown_station_allocations,
        "missing_allocation_ids": missing_allocation_ids,
        "unknown_station_allocations": unknown_station_allocations,
    }
