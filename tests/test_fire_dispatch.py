from __future__ import annotations

import contextlib
import io
import os
import tempfile
import unittest
from fire_dispatch.candidates import build_candidate_sets
from fire_dispatch.cli import main
from fire_dispatch.consistency import compare_plans
from fire_dispatch.generator import generate_sample
from fire_dispatch.model import (
    CONFLICT_PRIORITY,
    Incident,
    Station,
    clone_plans,
)
from fire_dispatch.reporting import build_outputs, serialised_documents
from fire_dispatch.scheduler import IncidentScheduler
from fire_dispatch.simulation import Simulation


TEST_SEED = 13
TEST_BATCHES = 3


class GeneratedSampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.documents = build_outputs(TEST_SEED, TEST_BATCHES)

    def test_validation_passes(self) -> None:
        validation = self.documents["validation.json"]
        self.assertTrue(validation["passed"], validation["checks"])
        self.assertEqual(validation["failed_count"], 0)

    def test_candidate_sets_record_basis_and_empty_marker(self) -> None:
        candidates = self.documents["candidates.json"]["candidate_sets"]
        self.assertTrue(candidates)
        for incident_id, candidate_set in candidates.items():
            for role in ("primary", "reinforce", "water_supply"):
                for item in candidate_set[role]["items"]:
                    self.assertTrue(item["basis"], (incident_id, role))
                    self.assertTrue(item["basis_labels"], (incident_id, role))
            if candidate_set["primary"]["empty"]:
                self.assertEqual(
                    candidate_set["primary"]["empty_marker"],
                    "NO_PRIMARY_CANDIDATE",
                )
            else:
                self.assertIsNone(candidate_set["primary"]["empty_marker"])

    def test_primary_travel_and_deadline_flags(self) -> None:
        stations = {
            item["station_id"]: item
            for item in self.documents["stations.json"]["final_ledger"]
        }
        travel = self.documents["stations.json"]["travel_minutes"]
        incidents = {
            item["incident_id"]: item
            for item in self.documents["incidents.json"]["incidents"]
        }
        for plan in self.documents["dispatch_incremental.json"]["plans"]:
            incident = incidents[plan["incident_id"]]
            if plan["primary_station_code"] is not None:
                expected = travel[plan["primary_station_code"]][incident["grid"]]
                self.assertEqual(plan["estimated_arrival_minutes"], expected)
                self.assertEqual(plan["primary"]["travel_minutes"], expected)
                self.assertIn(plan["primary_station_code"], stations)
            self.assertEqual(
                plan["within_deadline"],
                plan["estimated_arrival_minutes"] is not None
                and plan["estimated_arrival_minutes"] <= incident["deadline_minutes"],
            )

    def test_conflict_priority_and_evidence(self) -> None:
        conflict_document = self.documents["conflicts.json"]
        self.assertGreater(conflict_document["total"], 0)
        for item in conflict_document["items"]:
            self.assertIn(item["primary_conflict"], CONFLICT_PRIORITY)
            ordered = [item["primary_conflict"]] + item["secondary_conflicts"]
            self.assertEqual(
                ordered,
                [value for value in CONFLICT_PRIORITY if value in ordered],
            )
            self.assertTrue(item["evidence"])
            for evidence in item["evidence"]:
                self.assertIn("cause", evidence)
                self.assertIn("candidate_station_ids", evidence)
                self.assertIn("candidate_occupancy", evidence)

    def test_occupancy_curve_traces_every_allocation(self) -> None:
        occupancy = self.documents["occupancy_curve.json"]
        self.assertEqual(occupancy["overload_count"], 0)
        self.assertTrue(occupancy["trace_complete"])
        self.assertEqual(occupancy["missing_allocation_ids"], [])
        self.assertEqual(occupancy["unknown_station_allocations"], [])
        plan_allocation_ids = set()
        for plan in self.documents["dispatch_incremental.json"]["plans"]:
            allocations = []
            if plan["primary"] is not None:
                allocations.append(plan["primary"])
            allocations.extend(plan["supports"])
            allocations.extend(plan["water_groups"])
            plan_allocation_ids.update(item["allocation_id"] for item in allocations)
        traced_allocation_ids = set()
        for station in occupancy["stations"]:
            self.assertEqual(
                station["peak_used_vehicles"],
                max(segment["used_vehicles"] for segment in station["segments"]),
            )
            self.assertEqual(
                station["peak_used_personnel"],
                max(segment["used_personnel"] for segment in station["segments"]),
            )
            for segment in station["segments"]:
                traced_allocation_ids.update(segment["allocation_ids"])
        self.assertEqual(plan_allocation_ids, traced_allocation_ids)

    def test_event_scope_proofs(self) -> None:
        consistency = self.documents["consistency_report.json"]
        self.assertTrue(consistency["conclusion"]["outside_scope_unchanged_all_events"])
        for event in consistency["events"]:
            proof = event["untouched_scope"]
            self.assertTrue(proof["outside_scope_unchanged"])
            self.assertEqual(
                proof["outside_scope_before_aggregate_sha256"],
                proof["outside_scope_after_aggregate_sha256"],
            )
            for check in proof["checks"]:
                self.assertTrue(check["unchanged"])
                self.assertEqual(check["before_sha256"], check["after_sha256"])

    def test_byte_reproducibility(self) -> None:
        first = serialised_documents(self.documents)
        second = serialised_documents(build_outputs(TEST_SEED, TEST_BATCHES))
        self.assertEqual(sorted(first), sorted(second))
        for name in sorted(first):
            self.assertEqual(first[name], second[name], name)


class DifferenceLocalisationTests(unittest.TestCase):
    def test_first_difference_points_to_first_changed_incident_and_field(self) -> None:
        world = generate_sample(TEST_SEED, TEST_BATCHES)
        result = Simulation(world).run()
        order = result["incident_order"]
        incremental = clone_plans(result["incremental_plans"])
        full = result["full_plans"]
        target_id = next(
            incident_id
            for incident_id in order
            if incremental[incident_id].estimated_arrival_minutes is not None
        )
        incremental[target_id].estimated_arrival_minutes = 999
        report = compare_plans(incremental, full, order)
        self.assertIsNotNone(report["first_difference"])
        self.assertEqual(report["first_difference"]["incident_id"], target_id)
        self.assertIn(
            "estimated_arrival_minutes", report["first_difference"]["fields"]
        )


class FocusedSchedulerTests(unittest.TestCase):
    @staticmethod
    def _station(
        station_id: str,
        district: str,
        pump: int,
        ladder: int,
        water_tanker: int,
        supply: int,
        personnel: int,
    ) -> Station:
        return Station(
            station_id=station_id,
            name=station_id,
            district=district,
            vehicles={
                "pump": pump,
                "ladder": ladder,
                "water_tanker": water_tanker,
                "supply": supply,
            },
            personnel=personnel,
        )

    def test_primary_uses_shortest_candidate(self) -> None:
        stations = [
            self._station("S1", "D1", 1, 0, 0, 0, 10),
            self._station("S2", "D1", 1, 0, 0, 0, 10),
        ]
        travel = {
            "S1": {"D1-G1": 6, "D1-G2": 5},
            "S2": {"D1-G1": 2, "D1-G2": 3},
        }
        incident = Incident(
            incident_id="INC0001",
            kind="住宅",
            district="D1",
            grid="D1-G1",
            received_at=0,
            level=2,
            trapped=False,
            primary_vehicle_type="pump",
            required_support=0,
            required_water=0,
            duration_minutes=20,
            batch=0,
        )
        candidates = build_candidate_sets([incident], stations, travel)
        scheduler = IncidentScheduler(
            stations=stations,
            travel_matrix=travel,
            candidates=candidates,
            incidents={incident.incident_id: incident},
            incident_order=[incident.incident_id],
        )
        plans = scheduler.schedule_fresh()
        self.assertEqual(plans[incident.incident_id].primary_station_code, "S2")
        self.assertEqual(plans[incident.incident_id].estimated_arrival_minutes, 2)
        self.assertTrue(plans[incident.incident_id].within_deadline)

    def test_empty_primary_candidate_is_not_dropped(self) -> None:
        stations = [self._station("S1", "D1", 0, 0, 1, 0, 10)]
        travel = {"S1": {"D1-G1": 2}}
        incident = Incident(
            incident_id="INC0001",
            kind="住宅",
            district="D1",
            grid="D1-G1",
            received_at=0,
            level=2,
            trapped=False,
            primary_vehicle_type="pump",
            required_support=0,
            required_water=1,
            duration_minutes=20,
            batch=0,
        )
        candidates = build_candidate_sets([incident], stations, travel)
        self.assertTrue(candidates[incident.incident_id].primary_empty)
        scheduler = IncidentScheduler(
            stations=stations,
            travel_matrix=travel,
            candidates=candidates,
            incidents={incident.incident_id: incident},
            incident_order=[incident.incident_id],
        )
        plan = scheduler.schedule_fresh()[incident.incident_id]
        self.assertIsNone(plan.primary)
        self.assertEqual(plan.primary_conflict, "vehicle_shortage")
        self.assertIn(
            "primary_slot",
            [item["check"] for item in plan.conflict_evidence],
        )

    def test_personnel_shortage_is_distinguished_from_vehicle_shortage(self) -> None:
        stations = [
            self._station("S1", "D1", 1, 0, 0, 0, 4),
            self._station("S2", "D1", 1, 0, 0, 0, 3),
            self._station("S3", "D1", 0, 0, 1, 0, 1),
        ]
        travel = {
            "S1": {"D1-G1": 2},
            "S2": {"D1-G1": 3},
            "S3": {"D1-G1": 4},
        }
        incident = Incident(
            incident_id="INC0001",
            kind="工业",
            district="D1",
            grid="D1-G1",
            received_at=0,
            level=3,
            trapped=False,
            primary_vehicle_type="pump",
            required_support=1,
            required_water=1,
            duration_minutes=20,
            batch=0,
        )
        candidates = build_candidate_sets([incident], stations, travel)
        scheduler = IncidentScheduler(
            stations=stations,
            travel_matrix=travel,
            candidates=candidates,
            incidents={incident.incident_id: incident},
            incident_order=[incident.incident_id],
        )
        plan = scheduler.schedule_fresh()[incident.incident_id]
        self.assertEqual(plan.primary_station_code, "S1")
        self.assertEqual(plan.support_station_order, ["S2"])
        self.assertEqual(plan.water_station_order, [])
        self.assertEqual(plan.primary_conflict, "personnel_shortage")

    def test_local_exchange_is_logged(self) -> None:
        documents = build_outputs(42, 2)
        exchanges = documents["dispatch_incremental.json"]["exchanges"]
        self.assertGreater(len(exchanges), 0)
        for exchange in exchanges:
            self.assertEqual(
                exchange["reason"], "capacity_pressure_local_exchange"
            )
            self.assertIn("selection_rule", exchange)
            self.assertIn("event_id", exchange)


class CliReproducibilityTests(unittest.TestCase):
    def test_cli_output_directories_are_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as first_dir:
            with tempfile.TemporaryDirectory() as second_dir:
                args = [
                    "--seed",
                    "7",
                    "--batches",
                    "2",
                    "--skip-repro-check",
                ]
                with contextlib.redirect_stdout(io.StringIO()):
                    first_code = main(args + ["--output", first_dir])
                    second_code = main(args + ["--output", second_dir])
                self.assertEqual(first_code, 0)
                self.assertEqual(second_code, 0)
                first_files = sorted(os.listdir(first_dir))
                second_files = sorted(os.listdir(second_dir))
                self.assertEqual(first_files, second_files)
                for name in first_files:
                    with open(os.path.join(first_dir, name), "rb") as first_handle:
                        first_bytes = first_handle.read()
                    with open(os.path.join(second_dir, name), "rb") as second_handle:
                        second_bytes = second_handle.read()
                    self.assertEqual(first_bytes, second_bytes, name)


if __name__ == "__main__":
    unittest.main()
