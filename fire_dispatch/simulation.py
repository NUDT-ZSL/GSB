"""Event replay, affected-scope inference and incremental/full reconciliation."""

from __future__ import annotations

from typing import Any, Dict, List, Sequence, Set, Tuple

from .candidates import build_candidate_sets
from .consistency import compare_plans, prove_untouched_scope
from .generator import SampleWorld, apply_event
from .model import (
    CandidateSet,
    Incident,
    IncidentPlan,
    Station,
    clone_plans,
)
from .scheduler import IncidentScheduler


def _candidate_station_ids(candidate_set: CandidateSet) -> Set[str]:
    result = {item.station_id for item in candidate_set.primary}
    result.update(item.station_id for item in candidate_set.reinforce)
    result.update(item.station_id for item in candidate_set.water)
    return result


class Simulation:
    def __init__(self, world: SampleWorld) -> None:
        self.world = world
        self.stations: Dict[str, Station] = {
            station.station_id: station.clone()
            for station in world.initial_stations
        }
        self.incidents: Dict[str, Incident] = {}
        self.incremental_plans: Dict[str, IncidentPlan] = {}
        self.full_plans: Dict[str, IncidentPlan] = {}
        self.candidate_sets: Dict[str, CandidateSet] = {}
        self.event_reports: List[Dict[str, Any]] = []
        self.cumulative_exchanges: List[Dict[str, Any]] = []
        self.previous_candidates: Dict[str, CandidateSet] = {}
        self.logical_time = 0

    def _incident_order(self) -> List[str]:
        return [
            incident.incident_id
            for incident in sorted(
                self.incidents.values(),
                key=lambda item: (item.received_at, item.incident_id),
            )
        ]

    def _ordered_stations(self) -> List[Station]:
        return [self.stations[key] for key in sorted(self.stations)]

    @staticmethod
    def _overlaps(left: Incident, right: Incident) -> bool:
        return left.received_at < right.ends_at and left.ends_at > right.received_at

    def _assigned_station_ids(self, plan: IncidentPlan) -> Set[str]:
        return {allocation.station_id for allocation in plan.allocations()}

    def _footprint(
        self,
        incident_id: str,
        plans: Dict[str, IncidentPlan],
        candidate_sets: Dict[str, CandidateSet],
    ) -> Set[str]:
        result: Set[str] = set()
        plan = plans.get(incident_id)
        if plan is not None:
            result.update(self._assigned_station_ids(plan))
        candidate_set = candidate_sets.get(incident_id)
        if candidate_set is not None:
            result.update(_candidate_station_ids(candidate_set))
        return result

    def _affected_scope(
        self,
        event: Any,
        before_plans: Dict[str, IncidentPlan],
        current_candidates: Dict[str, CandidateSet],
    ) -> Tuple[Set[str], Dict[str, List[str]]]:
        order = self._incident_order()
        order_set = set(order)
        affected: Set[str] = set()
        reasons: Dict[str, List[str]] = {}

        def add(incident_id: str, reason: str) -> bool:
            if incident_id not in order_set:
                return False
            changed = incident_id not in affected
            affected.add(incident_id)
            reasons.setdefault(incident_id, [])
            if reason not in reasons[incident_id]:
                reasons[incident_id].append(reason)
            return changed

        if event.kind == "incident_arrival":
            new_incident_id = str(event.data["incident_id"])
            add(new_incident_id, "new_incident")
        elif event.kind in ("vehicle_change", "personnel_change"):
            station_id = str(event.data["station_id"])
            changed_at = int(event.at)
            for incident_id in order:
                plan = before_plans.get(incident_id)
                previous_candidate_set = self.previous_candidates.get(incident_id)
                current_candidate_set = current_candidates.get(incident_id)
                previous_candidate_stations = (
                    _candidate_station_ids(previous_candidate_set)
                    if previous_candidate_set is not None
                    else set()
                )
                current_candidate_stations = (
                    _candidate_station_ids(current_candidate_set)
                    if current_candidate_set is not None
                    else set()
                )
                assigned = (
                    self._assigned_station_ids(plan) if plan is not None else set()
                )
                incident = self.incidents[incident_id]
                active = incident.received_at <= changed_at < incident.ends_at
                if station_id in assigned:
                    add(incident_id, "direct_assigned_station_reference")
                    if active:
                        add(incident_id, "active_occupancy_at_change")
                if (
                    station_id in previous_candidate_stations
                    or station_id in current_candidate_stations
                ):
                    add(incident_id, "candidate_set_station_reference")

        changed = True
        while changed:
            changed = False
            affected_snapshot = sorted(affected)
            for source_id in affected_snapshot:
                source_incident = self.incidents[source_id]
                source_plan = before_plans.get(source_id)
                source_assigned = (
                    self._assigned_station_ids(source_plan)
                    if source_plan is not None
                    else set()
                )
                source_footprint = self._footprint(
                    source_id, before_plans, current_candidates
                )
                for destination_id in order:
                    if destination_id in affected:
                        continue
                    if not self._overlaps(
                        source_incident, self.incidents[destination_id]
                    ):
                        continue
                    destination_plan = before_plans.get(destination_id)
                    destination_assigned = (
                        self._assigned_station_ids(destination_plan)
                        if destination_plan is not None
                        else set()
                    )
                    destination_footprint = self._footprint(
                        destination_id, before_plans, current_candidates
                    )
                    if (
                        source_assigned & destination_footprint
                        or destination_assigned & source_footprint
                        or source_assigned & destination_assigned
                    ):
                        if add(destination_id, "indirect_resource_contention"):
                            changed = True
        return affected, reasons

    def _event_scope_report(
        self,
        event: Any,
        affected: Set[str],
        reasons: Dict[str, List[str]],
    ) -> Dict[str, Any]:
        order = self._incident_order()
        affected_order = [item for item in order if item in affected]
        return {
            "event": event.to_dict(),
            "affected_incident_ids": affected_order,
            "affected_count": len(affected_order),
            "affected_reasons": {
                incident_id: reasons.get(incident_id, [])
                for incident_id in affected_order
            },
        }

    def _scheduler(
        self,
        incident_order: Sequence[str],
        candidate_sets: Dict[str, CandidateSet],
    ) -> IncidentScheduler:
        return IncidentScheduler(
            stations=self._ordered_stations(),
            travel_matrix=self.world.travel_minutes,
            candidates=candidate_sets,
            incidents=self.incidents,
            incident_order=incident_order,
        )

    def run(self) -> Dict[str, Any]:
        initial_ledger = [station.to_dict() for station in self._ordered_stations()]
        for event in self.world.events:
            before_plans = clone_plans(self.incremental_plans)
            apply_event(self.stations, self.incidents, event)
            self.logical_time = int(event.at)
            order = self._incident_order()
            current_candidates = build_candidate_sets(
                list(self.incidents.values()),
                self._ordered_stations(),
                self.world.travel_minutes,
            )
            affected, reasons = self._affected_scope(
                event, before_plans, current_candidates
            )
            incremental_engine = self._scheduler(order, current_candidates)
            self.incremental_plans = incremental_engine.schedule_incremental(
                before_plans, affected
            )

            full_engine = self._scheduler(order, current_candidates)
            self.full_plans = full_engine.schedule_fresh()

            consistency = compare_plans(
                self.incremental_plans, self.full_plans, order
            )
            untouched = prove_untouched_scope(
                before_plans, self.incremental_plans, order, affected
            )
            scope_report = self._event_scope_report(event, affected, reasons)
            event_exchanges = [
                dict(exchange, event_id=event.event_id)
                for exchange in incremental_engine.exchanges
            ]
            scope_report["incremental_exchanges"] = event_exchanges
            scope_report["full_exchange_count"] = len(full_engine.exchanges)
            scope_report["consistency_summary"] = {
                "all_same": consistency["all_same"],
                "divergent_count": consistency["divergent_count"],
                "first_difference": consistency["first_difference"],
            }
            scope_report["untouched_scope_proof"] = {
                "outside_scope_count": untouched["outside_scope_count"],
                "outside_scope_unchanged": untouched["outside_scope_unchanged"],
                "outside_scope_mismatch_count": len(
                    untouched["outside_scope_mismatches"]
                ),
                "before_aggregate_sha256": untouched[
                    "outside_scope_before_aggregate_sha256"
                ],
                "after_aggregate_sha256": untouched[
                    "outside_scope_after_aggregate_sha256"
                ],
            }
            scope_report["consistency"] = consistency
            scope_report["untouched_scope"] = untouched
            self.event_reports.append(scope_report)
            self.cumulative_exchanges.extend(event_exchanges)
            self.candidate_sets = current_candidates
            self.previous_candidates = current_candidates

        final_order = self._incident_order()
        final_ledger = [station.to_dict() for station in self._ordered_stations()]
        return {
            "initial_ledger": initial_ledger,
            "final_ledger": final_ledger,
            "incidents": [
                self.incidents[incident_id].to_dict()
                for incident_id in final_order
            ],
            "incident_order": final_order,
            "candidate_sets": {
                incident_id: self.candidate_sets[incident_id].to_dict()
                for incident_id in final_order
                if incident_id in self.candidate_sets
            },
            "incremental_plans": self.incremental_plans,
            "full_plans": self.full_plans,
            "event_reports": self.event_reports,
            "exchanges": self.cumulative_exchanges,
            "final_logical_time": self.logical_time,
        }
