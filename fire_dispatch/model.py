"""Domain model and stable serialisation helpers."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple


VEHICLE_TYPES: Tuple[str, ...] = ("pump", "ladder", "water_tanker", "supply")
SUPPORT_VEHICLE_TYPES: Tuple[str, ...] = ("pump", "ladder")
WATER_VEHICLE_TYPES: Tuple[str, ...] = ("water_tanker", "supply")
CREW_REQUIREMENTS: Dict[str, int] = {
    "primary": 4,
    "support": 3,
    "water": 2,
}
DEADLINE_BY_LEVEL: Dict[int, int] = {1: 6, 2: 10, 3: 15}
CONFLICT_PRIORITY: Tuple[str, ...] = (
    "vehicle_shortage",
    "personnel_shortage",
    "distance_exceeded",
)
CONFLICT_LABELS: Dict[str, str] = {
    "vehicle_shortage": "车辆不足",
    "personnel_shortage": "人员不足",
    "distance_exceeded": "距离超限",
}


def _copy_vehicles(vehicles: Dict[str, int]) -> Dict[str, int]:
    return {vehicle_type: int(vehicles.get(vehicle_type, 0)) for vehicle_type in VEHICLE_TYPES}


@dataclass
class Station:
    station_id: str
    name: str
    district: str
    vehicles: Dict[str, int]
    personnel: int

    def clone(self) -> "Station":
        return Station(
            station_id=self.station_id,
            name=self.name,
            district=self.district,
            vehicles=_copy_vehicles(self.vehicles),
            personnel=int(self.personnel),
        )

    def total_vehicles(self) -> int:
        return sum(self.vehicles.values())

    def to_dict(self) -> Dict[str, Any]:
        return {
            "station_id": self.station_id,
            "name": self.name,
            "district": self.district,
            "vehicles": _copy_vehicles(self.vehicles),
            "total_vehicles": self.total_vehicles(),
            "personnel": self.personnel,
        }


@dataclass(frozen=True)
class Incident:
    incident_id: str
    kind: str
    district: str
    grid: str
    received_at: int
    level: int
    trapped: bool
    primary_vehicle_type: str
    required_support: int
    required_water: int
    duration_minutes: int
    batch: int

    @property
    def deadline_minutes(self) -> int:
        return DEADLINE_BY_LEVEL[self.level]

    @property
    def ends_at(self) -> int:
        return self.received_at + self.duration_minutes

    def to_dict(self) -> Dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "kind": self.kind,
            "district": self.district,
            "grid": self.grid,
            "received_at": self.received_at,
            "level": self.level,
            "deadline_minutes": self.deadline_minutes,
            "trapped": self.trapped,
            "primary_vehicle_type": self.primary_vehicle_type,
            "required_support_vehicles": self.required_support,
            "required_water_groups": self.required_water,
            "duration_minutes": self.duration_minutes,
            "ends_at": self.ends_at,
            "batch": self.batch,
        }


@dataclass(frozen=True)
class Event:
    event_id: str
    at: int
    kind: str
    batch: int
    data: Dict[str, Any]

    def card(self) -> Tuple[int, int, str]:
        phase = 0 if self.kind == "incident_arrival" else 1
        return (self.at, phase, self.event_id)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "event_id": self.event_id,
            "at": self.at,
            "kind": self.kind,
            "batch": self.batch,
            "data": dict(self.data),
        }


@dataclass(frozen=True)
class Candidate:
    station_id: str
    travel_minutes: int
    basis: Tuple[str, ...]
    current_vehicle_counts: Dict[str, int]

    def to_dict(self) -> Dict[str, Any]:
        return {
            "station_id": self.station_id,
            "travel_minutes": self.travel_minutes,
            "basis": list(self.basis),
            "basis_labels": [
                "辖区匹配" if item == "district_match" else "时限可达" for item in self.basis
            ],
            "current_vehicle_counts": _copy_vehicles(self.current_vehicle_counts),
        }


@dataclass
class CandidateSet:
    incident_id: str
    primary: List[Candidate]
    reinforce: List[Candidate]
    water: List[Candidate]
    primary_filter: str
    reinforce_filter: str
    water_filter: str

    @property
    def primary_empty(self) -> bool:
        return not self.primary

    def to_dict(self) -> Dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "primary": {
                "filter": self.primary_filter,
                "empty": self.primary_empty,
                "empty_marker": "NO_PRIMARY_CANDIDATE" if self.primary_empty else None,
                "items": [item.to_dict() for item in self.primary],
            },
            "reinforce": {
                "filter": self.reinforce_filter,
                "empty": not self.reinforce,
                "items": [item.to_dict() for item in self.reinforce],
            },
            "water_supply": {
                "filter": self.water_filter,
                "empty": not self.water,
                "items": [item.to_dict() for item in self.water],
            },
        }


@dataclass
class Allocation:
    incident_id: str
    role: str
    ordinal: int
    station_id: str
    vehicle_type: str
    vehicles: int
    personnel: int
    start: int
    end: int
    travel_minutes: int
    arrive_at: int

    @property
    def allocation_id(self) -> str:
        return "%s:%s:%d" % (self.incident_id, self.role, self.ordinal)

    def overlaps(self, start: int, end: int) -> bool:
        return self.start < end and self.end > start

    def clone(self) -> "Allocation":
        return Allocation(
            incident_id=self.incident_id,
            role=self.role,
            ordinal=self.ordinal,
            station_id=self.station_id,
            vehicle_type=self.vehicle_type,
            vehicles=self.vehicles,
            personnel=self.personnel,
            start=self.start,
            end=self.end,
            travel_minutes=self.travel_minutes,
            arrive_at=self.arrive_at,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "allocation_id": self.allocation_id,
            "incident_id": self.incident_id,
            "role": self.role,
            "ordinal": self.ordinal,
            "station_id": self.station_id,
            "vehicle_type": self.vehicle_type,
            "vehicles": self.vehicles,
            "personnel": self.personnel,
            "start": self.start,
            "end": self.end,
            "travel_minutes": self.travel_minutes,
            "arrive_at": self.arrive_at,
        }


@dataclass
class IncidentPlan:
    incident_id: str
    primary: Optional[Allocation] = None
    supports: List[Allocation] = field(default_factory=list)
    water: List[Allocation] = field(default_factory=list)
    estimated_arrival_minutes: Optional[int] = None
    within_deadline: bool = False
    service_complete: bool = False
    primary_conflict: Optional[str] = None
    secondary_conflicts: List[str] = field(default_factory=list)
    conflict_evidence: List[Dict[str, Any]] = field(default_factory=list)

    def allocations(self) -> List[Allocation]:
        result: List[Allocation] = []
        if self.primary is not None:
            result.append(self.primary)
        result.extend(self.supports)
        result.extend(self.water)
        return result

    @property
    def primary_station_code(self) -> Optional[str]:
        return self.primary.station_id if self.primary is not None else None

    @property
    def support_station_order(self) -> List[str]:
        return [allocation.station_id for allocation in self.supports]

    @property
    def water_station_order(self) -> List[str]:
        return [allocation.station_id for allocation in self.water]

    def comparison_payload(self) -> Dict[str, Any]:
        return {
            "primary_station_code": self.primary_station_code,
            "support_station_order": self.support_station_order,
            "water_station_order": self.water_station_order,
            "estimated_arrival_minutes": self.estimated_arrival_minutes,
        }

    def to_dict(self) -> Dict[str, Any]:
        return {
            "incident_id": self.incident_id,
            "primary_station_code": self.primary_station_code,
            "primary": self.primary.to_dict() if self.primary is not None else None,
            "support_station_order": self.support_station_order,
            "supports": [allocation.to_dict() for allocation in self.supports],
            "water_station_order": self.water_station_order,
            "water_groups": [allocation.to_dict() for allocation in self.water],
            "estimated_arrival_minutes": self.estimated_arrival_minutes,
            "within_deadline": self.within_deadline,
            "service_complete": self.service_complete,
            "primary_conflict": self.primary_conflict,
            "primary_conflict_label": (
                CONFLICT_LABELS[self.primary_conflict]
                if self.primary_conflict is not None
                else None
            ),
            "secondary_conflicts": list(self.secondary_conflicts),
            "secondary_conflict_labels": [
                CONFLICT_LABELS[item] for item in self.secondary_conflicts
            ],
            "conflict_evidence": list(self.conflict_evidence),
        }

    def clone(self) -> "IncidentPlan":
        return IncidentPlan(
            incident_id=self.incident_id,
            primary=self.primary.clone() if self.primary is not None else None,
            supports=[allocation.clone() for allocation in self.supports],
            water=[allocation.clone() for allocation in self.water],
            estimated_arrival_minutes=self.estimated_arrival_minutes,
            within_deadline=self.within_deadline,
            service_complete=self.service_complete,
            primary_conflict=self.primary_conflict,
            secondary_conflicts=list(self.secondary_conflicts),
            conflict_evidence=[dict(item) for item in self.conflict_evidence],
        )


def clone_plans(plans: Dict[str, IncidentPlan]) -> Dict[str, IncidentPlan]:
    return {incident_id: plan.clone() for incident_id, plan in plans.items()}


def ordered_plans(
    plans: Dict[str, IncidentPlan], incident_order: Sequence[str]
) -> Iterable[IncidentPlan]:
    for incident_id in incident_order:
        if incident_id in plans:
            yield plans[incident_id]
