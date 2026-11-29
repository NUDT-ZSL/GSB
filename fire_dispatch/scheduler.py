"""Deterministic primary/reinforcement/water scheduling with capacity checks."""

from __future__ import annotations

from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .model import (
    CONFLICT_PRIORITY,
    CREW_REQUIREMENTS,
    SUPPORT_VEHICLE_TYPES,
    WATER_VEHICLE_TYPES,
    Allocation,
    Candidate,
    CandidateSet,
    Incident,
    IncidentPlan,
    Station,
    clone_plans,
)


def _segments(
    start: int, end: int, allocations: Iterable[Allocation]
) -> List[Tuple[int, int]]:
    boundaries = {start, end}
    for allocation in allocations:
        if allocation.start < end and allocation.end > start:
            boundaries.add(max(start, allocation.start))
            boundaries.add(min(end, allocation.end))
    ordered = sorted(boundaries)
    return [(ordered[index], ordered[index + 1]) for index in range(len(ordered) - 1)]


class IncidentScheduler:
    def __init__(
        self,
        stations: Sequence[Station],
        travel_matrix: Dict[str, Dict[str, int]],
        candidates: Dict[str, CandidateSet],
        incidents: Dict[str, Incident],
        incident_order: Sequence[str],
    ) -> None:
        self.stations = {station.station_id: station for station in stations}
        self.travel_matrix = travel_matrix
        self.candidates = candidates
        self.incidents = incidents
        self.incident_order = list(incident_order)
        self.plans: Dict[str, IncidentPlan] = {}
        self.station_allocations: Dict[str, List[Allocation]] = {
            station.station_id: [] for station in stations
        }
        self.exchanges: List[Dict[str, Any]] = []
        self.allow_exchange: Set[str] = set()

    def _role_types(self, incident: Incident, role: str) -> Tuple[str, ...]:
        if role == "primary":
            return (incident.primary_vehicle_type,)
        if role == "support":
            return SUPPORT_VEHICLE_TYPES
        if role == "water":
            return WATER_VEHICLE_TYPES
        raise ValueError("unknown role: %s" % role)

    def _role_candidates(self, incident: Incident, role: str) -> List[Candidate]:
        candidate_set = self.candidates[incident.incident_id]
        if role == "primary":
            return list(candidate_set.primary)
        if role == "support":
            return list(candidate_set.reinforce)
        if role == "water":
            return list(candidate_set.water)
        raise ValueError("unknown role: %s" % role)

    def _used_for(
        self, station_id: str, start: int, end: int, override: Optional[List[Allocation]]
    ) -> Tuple[Dict[str, int], int]:
        allocations = (
            override
            if override is not None
            else self.station_allocations[station_id]
        )
        vehicle_used = {vehicle_type: 0 for vehicle_type in self.stations[station_id].vehicles}
        personnel_used = 0
        for allocation in allocations:
            if allocation.overlaps(start, end):
                vehicle_used[allocation.vehicle_type] = (
                    vehicle_used.get(allocation.vehicle_type, 0) + allocation.vehicles
                )
                personnel_used += allocation.personnel
        return vehicle_used, personnel_used

    def _capacity(
        self, station_id: str, start: int, end: int, override: Optional[List[Allocation]] = None
    ) -> Dict[str, Any]:
        station = self.stations[station_id]
        allocations = (
            override
            if override is not None
            else self.station_allocations[station_id]
        )
        segments = _segments(start, end, allocations)
        max_vehicle_used = {vehicle_type: 0 for vehicle_type in station.vehicles}
        min_vehicle_free = dict(station.vehicles)
        min_personnel_free = station.personnel
        for seg_start, seg_end in segments:
            used = {vehicle_type: 0 for vehicle_type in station.vehicles}
            personnel_used = 0
            for allocation in allocations:
                if allocation.start < seg_end and allocation.end > seg_start:
                    used[allocation.vehicle_type] = (
                        used.get(allocation.vehicle_type, 0) + allocation.vehicles
                    )
                    personnel_used += allocation.personnel
            for vehicle_type in station.vehicles:
                max_vehicle_used[vehicle_type] = max(
                    max_vehicle_used[vehicle_type], used[vehicle_type]
                )
                min_vehicle_free[vehicle_type] = min(
                    min_vehicle_free[vehicle_type],
                    station.vehicles[vehicle_type] - used[vehicle_type],
                )
            min_personnel_free = min(
                min_personnel_free, station.personnel - personnel_used
            )
        return {
            "segments": segments,
            "max_vehicle_used": max_vehicle_used,
            "min_vehicle_free": min_vehicle_free,
            "min_personnel_free": min_personnel_free,
            "inventory": dict(station.vehicles),
            "personnel": station.personnel,
        }

    def _can_allocate(
        self,
        station_id: str,
        start: int,
        end: int,
        vehicle_type: str,
        vehicles: int,
        personnel: int,
        override: Optional[List[Allocation]] = None,
    ) -> bool:
        station = self.stations[station_id]
        allocations = (
            override
            if override is not None
            else self.station_allocations[station_id]
        )
        for seg_start, seg_end in _segments(start, end, allocations):
            vehicle_used = 0
            personnel_used = 0
            for allocation in allocations:
                if allocation.start < seg_end and allocation.end > seg_start:
                    if allocation.vehicle_type == vehicle_type:
                        vehicle_used += allocation.vehicles
                    personnel_used += allocation.personnel
            if vehicle_used + vehicles > station.vehicles.get(vehicle_type, 0):
                return False
            if personnel_used + personnel > station.personnel:
                return False
        return True

    def _make_allocation(
        self,
        incident: Incident,
        role: str,
        ordinal: int,
        station_id: str,
        vehicle_type: str,
    ) -> Allocation:
        travel = int(self.travel_matrix[station_id][incident.grid])
        return Allocation(
            incident_id=incident.incident_id,
            role=role,
            ordinal=ordinal,
            station_id=station_id,
            vehicle_type=vehicle_type,
            vehicles=1,
            personnel=CREW_REQUIREMENTS[role],
            start=incident.received_at,
            end=incident.ends_at,
            travel_minutes=travel,
            arrive_at=incident.received_at + travel,
        )

    def _allocation_candidate(
        self,
        incident: Incident,
        role: str,
        ordinal: int,
        candidate: Candidate,
        override: Optional[List[Allocation]] = None,
    ) -> Optional[Allocation]:
        if candidate.station_id not in self.stations:
            return None
        for vehicle_type in self._role_types(incident, role):
            if self.stations[candidate.station_id].vehicles.get(vehicle_type, 0) <= 0:
                continue
            if self._can_allocate(
                candidate.station_id,
                incident.received_at,
                incident.ends_at,
                vehicle_type,
                1,
                CREW_REQUIREMENTS[role],
                override=override,
            ):
                return self._make_allocation(
                    incident, role, ordinal, candidate.station_id, vehicle_type
                )
        return None

    def _personnel_slack(self, candidate: Candidate, incident: Incident) -> int:
        capacity = self._capacity(candidate.station_id, incident.received_at, incident.ends_at)
        return int(capacity["min_personnel_free"])

    def _sorted_candidates(
        self, incident: Incident, role: str, excluded_stations: Set[str]
    ) -> List[Candidate]:
        candidates = [
            candidate
            for candidate in self._role_candidates(incident, role)
            if candidate.station_id not in excluded_stations
        ]
        candidates.sort(
            key=lambda candidate: (
                candidate.travel_minutes,
                -self._personnel_slack(candidate, incident),
                candidate.station_id,
            )
        )
        return candidates

    def _used_stations(self, plan: IncidentPlan) -> Set[str]:
        return {allocation.station_id for allocation in plan.allocations()}

    def _replace_moved_allocation(
        self, moved: Allocation, replacement: Allocation
    ) -> None:
        plan = self.plans.get(moved.incident_id)
        if plan is None:
            return
        if moved.role == "support":
            for index, allocation in enumerate(plan.supports):
                if allocation.ordinal == moved.ordinal:
                    plan.supports[index] = replacement
                    return
        elif moved.role == "water":
            for index, allocation in enumerate(plan.water):
                if allocation.ordinal == moved.ordinal:
                    plan.water[index] = replacement
                    return

    def _alternative_for_moved(
        self,
        moved: Allocation,
        target_station: str,
    ) -> Optional[Allocation]:
        incident = self.incidents[moved.incident_id]
        plan = self.plans.get(moved.incident_id)
        if plan is None:
            return None
        used = self._used_stations(plan)
        used.discard(moved.station_id)
        used.add(target_station)
        candidates = [
            candidate
            for candidate in self._role_candidates(incident, moved.role)
            if candidate.station_id not in used
            and candidate.station_id != target_station
            and candidate.station_id != moved.station_id
        ]
        candidates.sort(
            key=lambda candidate: (
                self.travel_matrix[candidate.station_id][incident.grid],
                -self._capacity(
                    candidate.station_id, incident.received_at, incident.ends_at
                )["min_personnel_free"],
                candidate.station_id,
            )
        )
        for candidate in candidates:
            allocation = self._allocation_candidate(
                incident, moved.role, moved.ordinal, candidate
            )
            if allocation is not None:
                return allocation
        return None

    def _sacrifice_key(self, allocation: Allocation) -> Tuple[int, int, int, str, int]:
        incident = self.incidents[allocation.incident_id]
        # Largest key is moved first: lower urgency, later arrival and later role.
        return (
            incident.level,
            0 if incident.trapped else 1,
            incident.received_at,
            incident.incident_id,
            allocation.ordinal,
        )

    def _attempt_local_exchange(
        self,
        incident: Incident,
        role: str,
        ordinal: int,
        target: Candidate,
        plan: IncidentPlan,
    ) -> Optional[Allocation]:
        target_allocations = list(self.station_allocations[target.station_id])
        movable = [
            allocation
            for allocation in target_allocations
            if allocation.overlaps(incident.received_at, incident.ends_at)
            and allocation.incident_id != incident.incident_id
            and allocation.role != "primary"
            and allocation.incident_id in self.allow_exchange
        ]
        movable.sort(key=self._sacrifice_key, reverse=True)
        for moved in movable:
            moved_plan = self.plans.get(moved.incident_id)
            if moved_plan is None:
                continue
            moved_incident = self.incidents[moved.incident_id]
            target_trial = [
                allocation
                for allocation in self.station_allocations[target.station_id]
                if allocation.allocation_id != moved.allocation_id
            ]
            target_types = self._role_types(incident, role)
            target_replacement: Optional[Allocation] = None
            for vehicle_type in target_types:
                if self.stations[target.station_id].vehicles.get(vehicle_type, 0) <= 0:
                    continue
                if self._can_allocate(
                    target.station_id,
                    incident.received_at,
                    incident.ends_at,
                    vehicle_type,
                    1,
                    CREW_REQUIREMENTS[role],
                    override=target_trial,
                ):
                    target_replacement = self._make_allocation(
                        incident, role, ordinal, target.station_id, vehicle_type
                    )
                    break
            if target_replacement is None:
                continue

            moved_replacement = self._alternative_for_moved(
                moved, target.station_id
            )
            if moved_replacement is None:
                continue
            if moved_replacement.station_id in self._used_stations(plan):
                continue

            self.station_allocations[target.station_id] = target_trial
            self.station_allocations[moved_replacement.station_id].append(moved_replacement)
            self.station_allocations[target.station_id].append(target_replacement)
            self._replace_moved_allocation(moved, moved_replacement)
            self.exchanges.append(
                {
                    "at": incident.received_at,
                    "forced_incident": incident.incident_id,
                    "forced_role": role,
                    "target_station": target.station_id,
                    "target_travel_minutes": target.travel_minutes,
                    "moved_incident": moved_incident.incident_id,
                    "moved_role": moved.role,
                    "moved_ordinal": moved.ordinal,
                    "from_station": moved.station_id,
                    "to_station": moved_replacement.station_id,
                    "moved_travel_minutes": moved_replacement.travel_minutes,
                    "selection_rule": (
                        "travel_minutes asc, min_personnel_free desc, station_id asc"
                    ),
                    "reason": "capacity_pressure_local_exchange",
                }
            )
            return target_replacement
        return None

    def _choose(
        self,
        incident: Incident,
        role: str,
        ordinal: int,
        plan: IncidentPlan,
    ) -> Optional[Allocation]:
        excluded = self._used_stations(plan)
        for candidate in self._sorted_candidates(incident, role, excluded):
            allocation = self._allocation_candidate(incident, role, ordinal, candidate)
            if allocation is not None:
                return allocation
            if self.allow_exchange:
                allocation = self._attempt_local_exchange(
                    incident, role, ordinal, candidate, plan
                )
                if allocation is not None:
                    return allocation
        return None

    def _register(self, incident_id: str, allocation: Allocation) -> None:
        self.station_allocations[allocation.station_id].append(allocation)
        plan = self.plans[incident_id]
        if allocation.role == "primary":
            plan.primary = allocation
        elif allocation.role == "support":
            plan.supports.append(allocation)
        elif allocation.role == "water":
            plan.water.append(allocation)
        else:
            raise ValueError("unknown allocation role: %s" % allocation.role)

    def _schedule_incident(self, incident: Incident) -> IncidentPlan:
        plan = IncidentPlan(incident_id=incident.incident_id)
        self.plans[incident.incident_id] = plan

        primary = self._choose(incident, "primary", 1, plan)
        if primary is not None:
            self._register(incident.incident_id, primary)

        for ordinal in range(1, incident.required_support + 1):
            allocation = self._choose(incident, "support", ordinal, plan)
            if allocation is None:
                break
            self._register(incident.incident_id, allocation)

        for ordinal in range(1, incident.required_water + 1):
            allocation = self._choose(incident, "water", ordinal, plan)
            if allocation is None:
                break
            self._register(incident.incident_id, allocation)

        plan.estimated_arrival_minutes = (
            primary.travel_minutes if primary is not None else None
        )
        plan.within_deadline = (
            primary is not None and primary.travel_minutes <= incident.deadline_minutes
        )
        plan.service_complete = (
            primary is not None
            and len(plan.supports) >= incident.required_support
            and len(plan.water) >= incident.required_water
        )
        return plan

    def _candidate_occupancy(self, incident: Incident, role: str) -> List[Dict[str, Any]]:
        result: List[Dict[str, Any]] = []
        for candidate in self._role_candidates(incident, role):
            capacity = self._capacity(
                candidate.station_id, incident.received_at, incident.ends_at
            )
            result.append(
                {
                    "station_id": candidate.station_id,
                    "travel_minutes": candidate.travel_minutes,
                    "basis": list(candidate.basis),
                    "inventory": capacity["inventory"],
                    "max_vehicle_used_at_interval": capacity["max_vehicle_used"],
                    "min_vehicle_free_at_interval": capacity["min_vehicle_free"],
                    "personnel": capacity["personnel"],
                    "min_personnel_free_at_interval": capacity["min_personnel_free"],
                }
            )
        return result

    def _slot_diagnosis(
        self, incident: Incident, role: str, plan: IncidentPlan
    ) -> Tuple[str, Dict[str, Any]]:
        candidates = self._role_candidates(incident, role)
        station_ids = {allocation.station_id for allocation in plan.allocations()}
        role_types = self._role_types(incident, role)
        evidence: Dict[str, Any] = {
            "role": role,
            "candidate_station_ids": [item.station_id for item in candidates],
            "candidate_occupancy": self._candidate_occupancy(incident, role),
            "currently_used_station_ids": sorted(station_ids),
        }
        if not candidates:
            capable = [
                station
                for station in self.stations.values()
                if any(station.vehicles.get(vehicle_type, 0) > 0 for vehicle_type in role_types)
            ]
            if capable:
                travel_values = [
                    self.travel_matrix[station.station_id][incident.grid]
                    for station in capable
                ]
                evidence["best_capable_travel_minutes"] = min(travel_values)
                evidence["deadline_minutes"] = incident.deadline_minutes
                if min(travel_values) > incident.deadline_minutes:
                    return (
                        "distance_exceeded",
                        dict(evidence, detail="有对应车型，但候选时限内不可达"),
                    )
            return (
                "vehicle_shortage",
                dict(evidence, detail="候选集为空，且无可用对应车型"),
            )

        vehicle_capable = False
        personnel_capable = False
        for candidate in candidates:
            if candidate.station_id in station_ids:
                continue
            station = self.stations[candidate.station_id]
            for vehicle_type in role_types:
                if not self._can_allocate(
                    candidate.station_id,
                    incident.received_at,
                    incident.ends_at,
                    vehicle_type,
                    1,
                    CREW_REQUIREMENTS[role],
                ):
                    if (
                        self._can_allocate(
                            candidate.station_id,
                            incident.received_at,
                            incident.ends_at,
                            vehicle_type,
                            0,
                            CREW_REQUIREMENTS[role],
                        )
                        and station.vehicles.get(vehicle_type, 0) > 0
                    ):
                        personnel_capable = True
                    continue
                vehicle_capable = True
                break
            if vehicle_capable:
                break
        if vehicle_capable:
            return ("personnel_shortage", dict(evidence, detail="候选站车辆可排，但人员不足"))
        if personnel_capable:
            return ("personnel_shortage", dict(evidence, detail="候选站人员尚可，但车辆被占用"))

        for candidate in candidates:
            station = self.stations[candidate.station_id]
            if candidate.station_id in station_ids:
                continue
            for vehicle_type in role_types:
                if station.vehicles.get(vehicle_type, 0) <= 0:
                    continue
                capacity = self._capacity(
                    candidate.station_id, incident.received_at, incident.ends_at
                )
                free = capacity["min_vehicle_free"][vehicle_type]
                if free <= 0 and capacity["min_personnel_free"] > 0:
                    return (
                        "vehicle_shortage",
                        dict(evidence, detail="候选站对应车辆在占用区间已无余量"),
                    )
                if free > 0 and capacity["min_personnel_free"] < CREW_REQUIREMENTS[role]:
                    return (
                        "personnel_shortage",
                        dict(evidence, detail="候选站车辆有余量，但人员不足"),
                    )
        return ("vehicle_shortage", dict(evidence, detail="候选站车辆与人员均无可用余量"))

    def finalize_conflicts(self, incident_ids: Optional[Iterable[str]] = None) -> None:
        ids = (
            list(incident_ids)
            if incident_ids is not None
            else [item for item in self.incident_order if item in self.plans]
        )
        for incident_id in ids:
            incident = self.incidents[incident_id]
            plan = self.plans[incident_id]
            plan.primary_conflict = None
            plan.secondary_conflicts = []
            plan.conflict_evidence = []
            conflict_types: Set[str] = set()

            if plan.primary is not None and not plan.within_deadline:
                conflict_types.add("distance_exceeded")
                plan.conflict_evidence.append(
                    {
                        "check": "primary_arrival_time",
                        "role": "primary",
                        "assigned_station": plan.primary.station_id,
                        "estimated_arrival_minutes": plan.primary.travel_minutes,
                        "deadline_minutes": incident.deadline_minutes,
                        "candidate_station_ids": [
                            item.station_id
                            for item in self._role_candidates(incident, "primary")
                        ],
                        "candidate_occupancy": self._candidate_occupancy(
                            incident, "primary"
                        ),
                        "cause": "distance_exceeded",
                    }
                )
            elif plan.primary is None:
                cause, evidence = self._slot_diagnosis(incident, "primary", plan)
                conflict_types.add(cause)
                plan.conflict_evidence.append(
                    dict(evidence, check="primary_slot", required=1, assigned=0, cause=cause)
                )

            missing_support = incident.required_support - len(plan.supports)
            if missing_support > 0:
                cause, evidence = self._slot_diagnosis(incident, "support", plan)
                conflict_types.add(cause)
                plan.conflict_evidence.append(
                    dict(
                        evidence,
                        check="support_slots",
                        required=incident.required_support,
                        assigned=len(plan.supports),
                        missing=missing_support,
                        cause=cause,
                    )
                )

            missing_water = incident.required_water - len(plan.water)
            if missing_water > 0:
                cause, evidence = self._slot_diagnosis(incident, "water", plan)
                conflict_types.add(cause)
                plan.conflict_evidence.append(
                    dict(
                        evidence,
                        check="water_slots",
                        required=incident.required_water,
                        assigned=len(plan.water),
                        missing=missing_water,
                        cause=cause,
                    )
                )

            primary_candidates = self.candidates[incident_id].primary
            if primary_candidates:
                best = min(item.travel_minutes for item in primary_candidates)
                if best > incident.deadline_minutes:
                    conflict_types.add("distance_exceeded")
            if plan.primary is not None and plan.primary.travel_minutes > incident.deadline_minutes:
                conflict_types.add("distance_exceeded")

            if conflict_types:
                ordered = [item for item in CONFLICT_PRIORITY if item in conflict_types]
                plan.primary_conflict = ordered[0]
                plan.secondary_conflicts = ordered[1:]

    def schedule_fresh(self) -> Dict[str, IncidentPlan]:
        self.plans = {}
        self.station_allocations = {
            station_id: [] for station_id in self.stations
        }
        self.exchanges = []
        self.allow_exchange = set(self.incident_order)
        for incident_id in self.incident_order:
            self._schedule_incident(self.incidents[incident_id])
        self.finalize_conflicts(self.incident_order)
        return self.plans

    def schedule_incremental(
        self,
        previous_plans: Dict[str, IncidentPlan],
        affected_ids: Iterable[str],
    ) -> Dict[str, IncidentPlan]:
        affected = set(affected_ids)
        preserved = {
            incident_id: plan.clone()
            for incident_id, plan in previous_plans.items()
            if incident_id not in affected
        }
        self.plans = preserved
        self.station_allocations = {station_id: [] for station_id in self.stations}
        for incident_id in self.incident_order:
            plan = self.plans.get(incident_id)
            if plan is None:
                continue
            for allocation in plan.allocations():
                self.station_allocations[allocation.station_id].append(allocation)

        self.allow_exchange = set(affected)
        self.exchanges = []
        for incident_id in self.incident_order:
            if incident_id in affected:
                self._schedule_incident(self.incidents[incident_id])
        self.finalize_conflicts(affected)
        return self.plans


def copy_plans_without(plans: Dict[str, IncidentPlan], ids: Iterable[str]) -> Dict[str, IncidentPlan]:
    removed = set(ids)
    return {
        incident_id: plan.clone()
        for incident_id, plan in plans.items()
        if incident_id not in removed
    }


def deep_copy_plans(plans: Dict[str, IncidentPlan]) -> Dict[str, IncidentPlan]:
    return clone_plans(plans)
