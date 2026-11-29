"""Candidate-set construction with explicit filtering evidence."""

from __future__ import annotations

from typing import Dict, Iterable, List, Sequence, Tuple

from .model import (
    SUPPORT_VEHICLE_TYPES,
    WATER_VEHICLE_TYPES,
    Candidate,
    CandidateSet,
    Incident,
    Station,
)


def _basis(station: Station, incident: Incident, travel: int) -> Tuple[str, ...]:
    result: List[str] = []
    if station.district == incident.district:
        result.append("district_match")
    if travel <= incident.deadline_minutes:
        result.append("within_deadline")
    return tuple(result)


def _has_any(station: Station, vehicle_types: Iterable[str]) -> bool:
    return any(station.vehicles[vehicle_type] > 0 for vehicle_type in vehicle_types)


def _items(
    incident: Incident,
    stations: Sequence[Station],
    travel_matrix: Dict[str, Dict[str, int]],
    vehicle_types: Iterable[str],
) -> List[Candidate]:
    result: List[Candidate] = []
    allowed_types = tuple(vehicle_types)
    for station in stations:
        if not _has_any(station, allowed_types):
            continue
        travel = int(travel_matrix[station.station_id][incident.grid])
        basis = _basis(station, incident, travel)
        if not basis:
            continue
        result.append(
            Candidate(
                station_id=station.station_id,
                travel_minutes=travel,
                basis=basis,
                current_vehicle_counts=dict(station.vehicles),
            )
        )
    result.sort(key=lambda item: (item.travel_minutes, item.station_id))
    return result


def build_candidate_sets(
    incidents: Sequence[Incident],
    stations: Sequence[Station],
    travel_matrix: Dict[str, Dict[str, int]],
) -> Dict[str, CandidateSet]:
    result: Dict[str, CandidateSet] = {}
    ordered_stations = sorted(stations, key=lambda station: station.station_id)
    primary_filter = (
        "station has required primary vehicle AND "
        "(district_match OR travel_minutes <= level deadline)"
    )
    reinforce_filter = (
        "station has pump/ladder vehicle AND "
        "(district_match OR travel_minutes <= level deadline)"
    )
    water_filter = (
        "station has water_tanker/supply vehicle AND "
        "(district_match OR travel_minutes <= level deadline)"
    )
    for incident in sorted(incidents, key=lambda item: item.incident_id):
        primary = _items(
            incident,
            ordered_stations,
            travel_matrix,
            (incident.primary_vehicle_type,),
        )
        reinforce = _items(
            incident,
            ordered_stations,
            travel_matrix,
            SUPPORT_VEHICLE_TYPES,
        )
        water = _items(
            incident,
            ordered_stations,
            travel_matrix,
            WATER_VEHICLE_TYPES,
        )
        result[incident.incident_id] = CandidateSet(
            incident_id=incident.incident_id,
            primary=primary,
            reinforce=reinforce,
            water=water,
            primary_filter=primary_filter,
            reinforce_filter=reinforce_filter,
            water_filter=water_filter,
        )
    return result
