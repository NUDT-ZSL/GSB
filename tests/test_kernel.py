from __future__ import annotations

import sys
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from sorting_kernel.diagnostics import diff_diagnostics
from sorting_kernel.generator import DEFAULT_SEED, build_sample_dict
from sorting_kernel.model import Fraction
from sorting_kernel.recompute import recompute_adjustment
from sorting_kernel.simulator import simulate
from sorting_kernel.validation import validate_data
from sorting_kernel.view import render_svg, render_text_report


def make_scenario_dict() -> dict:
    return {
        "name": "unit",
        "nodes": [
            {"id": "S", "name": "入口", "kind": "source"},
            {"id": "D1", "name": "分拣口1", "kind": "sorting",
             "device": {"id": "DEV1", "node": "D1", "rate": 1, "capacity": 10, "priority": 1}},
            {"id": "D2", "name": "分拣口2", "kind": "sorting",
             "device": {"id": "DEV2", "node": "D2", "rate": 1, "capacity": 10, "priority": 2}},
        ],
        "edges": [
            {"id": "E_SD1", "from": "S", "to": "D1", "length": 10, "speed": 2, "capacity": 2},
            {"id": "E_BP", "from": "D1", "to": "D2", "length": 1, "speed": 1, "capacity": 2},
        ],
        "packages": [],
        "events": [],
    }


def validated(data: dict):
    scenario, errors, warnings = validate_data(data)
    assert not errors, errors
    return scenario


class ValidationTests(unittest.TestCase):
    def test_numbered_errors_for_bad_entries(self):
        data = make_scenario_dict()
        data["nodes"] = [{"id": "N1"}, {"id": "N2"}]
        data["edges"] = [
            {"id": "BAD", "from": "N1", "to": "GHOST", "length": -1, "speed": 0, "capacity": 0},
        ]
        data["packages"] = [
            {"id": "P1", "arrival_time": 0, "origin": "N1", "destination": "N2", "priority": 2},
            {"id": "P2", "arrival_time": 1, "origin": "N1", "destination": "NOWHERE", "priority": 1},
        ]
        data["events"] = [{"id": "E1", "device_id": "NO_DEV", "start": 3, "end": 2}]
        _scenario, errors, _warnings = validate_data(data)
        codes = {error["code"] for error in errors}
        entries = {error["entry"] for error in errors}
        self.assertIn("MISSING_ENDPOINT", codes)
        self.assertIn("INVALID_PARAMETER", codes)
        self.assertIn("INVALID_CAPACITY", codes)
        self.assertIn("DEVICE_NOT_FOUND", codes)
        self.assertIn("INVALID_WINDOW", codes)
        self.assertIn("edges[1]", entries)
        self.assertIn("packages[2]", entries)
        self.assertIn("events[1]", entries)

    def test_destination_reachability(self):
        data = make_scenario_dict()
        data["packages"] = [
            {"id": "GOOD", "arrival_time": 0, "origin": "S", "destination": "D1", "priority": 1},
        ]
        scenario = validated(data)
        self.assertEqual(len(scenario.packages), 1)

        data["packages"].append(
            {"id": "BAD", "arrival_time": 1, "origin": "S", "destination": "NOPE", "priority": 1}
        )
        _scenario, errors, _warnings = validate_data(data)
        self.assertTrue(any(e["code"] == "MISSING_ENDPOINT" and e["entry"] == "packages[2]" for e in errors))


class SimulationTests(unittest.TestCase):
    def test_manual_travel_and_sorting_moments(self):
        data = make_scenario_dict()
        data["packages"] = [
            {"id": "P_LOW", "arrival_time": 0, "origin": "S", "destination": "D1", "priority": 3, "deadline": 20},
            {"id": "P_HIGH", "arrival_time": 1, "origin": "S", "destination": "D1", "priority": 1, "deadline": 20},
        ]
        scenario = validated(data)
        result = simulate(scenario)
        by_id = {package["id"]: package for package in result.packages}
        low_d1 = next(v for v in by_id["P_LOW"]["node_visits"] if v["node_id"] == "D1")
        high_d1 = next(v for v in by_id["P_HIGH"]["node_visits"] if v["node_id"] == "D1")
        # E_SD1: length 10 / speed 2 = 5.
        self.assertEqual(low_d1["arrival_time"], Fraction(5))
        self.assertEqual(low_d1["sort_start_time"], Fraction(5))
        self.assertEqual(low_d1["sort_complete_time"], Fraction(6))
        self.assertEqual(high_d1["arrival_time"], Fraction(6))
        self.assertEqual(high_d1["sort_start_time"], Fraction(6))
        self.assertEqual(high_d1["sort_complete_time"], Fraction(7))

    def test_priority_queue_order(self):
        data = make_scenario_dict()
        # Both start at the sorting node itself and are released together.
        data["nodes"] = [
            {"id": "D1", "kind": "sorting",
             "device": {"id": "DEV1", "node": "D1", "rate": 1, "capacity": 10}},
        ]
        data["edges"] = []
        data["packages"] = [
            {"id": "P_LOW", "arrival_time": 0, "origin": "D1", "destination": "D1", "priority": 3},
            {"id": "P_HIGH", "arrival_time": 0, "origin": "D1", "destination": "D1", "priority": 1},
        ]
        result = simulate(validated(data))
        by_id = {package["id"]: package for package in result.packages}
        low = next(v for v in by_id["P_LOW"]["node_visits"] if v["device_id"] == "DEV1")
        high = next(v for v in by_id["P_HIGH"]["node_visits"] if v["device_id"] == "DEV1")
        self.assertEqual(high["sort_start_time"], Fraction(0))
        self.assertEqual(high["sort_complete_time"], Fraction(1))
        self.assertEqual(low["sort_start_time"], Fraction(1))
        self.assertEqual(low["sort_complete_time"], Fraction(2))

    def test_edge_congestion_interval(self):
        data = make_scenario_dict()
        data["edges"] = [
            {"id": "E_CAP1", "from": "S", "to": "D1", "length": 1, "speed": 1, "capacity": 1},
        ]
        data["packages"] = [
            {"id": "P1", "arrival_time": 0, "origin": "S", "destination": "D1", "priority": 1},
            {"id": "P2", "arrival_time": 0, "origin": "S", "destination": "D1", "priority": 2},
        ]
        result = simulate(validated(data))
        intervals = [i for i in result.congestion_intervals if i.resource_id == "E_CAP1"]
        self.assertEqual(len(intervals), 1)
        self.assertEqual(intervals[0].start_time, Fraction(0))
        self.assertEqual(intervals[0].end_time, Fraction(2))
        self.assertGreaterEqual(intervals[0].peak_backlog, 2)

    def test_failure_reroutes_to_active_alternative(self):
        data = make_scenario_dict()
        data["edges"][0].update({"length": 1, "speed": 1, "capacity": 2})
        data["events"] = [
            {"id": "EVT1", "type": "failure", "device_id": "DEV1", "start": 0, "end": 10, "reason": "test"},
        ]
        data["packages"] = [
            {"id": "P1", "arrival_time": 1, "origin": "S", "destination": "D1", "priority": 1},
        ]
        result = simulate(validated(data))
        package = result.packages[0]
        self.assertEqual(package["final_device_id"], "DEV2")
        self.assertEqual(package["alternative_device_id"], "DEV2")
        self.assertEqual(package["completion_time"], Fraction(4))
        impact = result.failure_impacts[0]
        self.assertEqual(impact["decision"], "rerouted")
        self.assertEqual(impact["alternative_device_id"], "DEV2")

    def test_unreachable_alternative_waits_for_recovery(self):
        data = make_scenario_dict()
        data["nodes"] = [
            {"id": "S", "kind": "source"},
            {"id": "D1", "kind": "sorting",
             "device": {"id": "DEV1", "node": "D1", "rate": 1, "capacity": 10}},
        ]
        data["edges"] = [
            {"id": "E_SD1", "from": "S", "to": "D1", "length": 1, "speed": 1, "capacity": 2},
        ]
        data["events"] = [
            {"id": "EVT1", "type": "failure", "device_id": "DEV1", "start": 0, "end": 10},
        ]
        data["packages"] = [
            {"id": "P1", "arrival_time": 1, "origin": "S", "destination": "D1", "priority": 1},
        ]
        result = simulate(validated(data))
        package = result.packages[0]
        self.assertEqual(package["final_device_id"], "DEV1")
        self.assertEqual(package["completion_time"], Fraction(11))
        self.assertEqual(result.failure_impacts[0]["decision"], "wait_for_recovery")

    def test_short_outage_does_not_reroute_late_arrival(self):
        data = make_scenario_dict()
        # Default E_SD1 has length 10 / speed 2 = 5 logical time units.
        data["events"] = [
            {"id": "EVT_SHORT", "type": "failure", "device_id": "DEV1", "start": 0, "end": 2},
        ]
        data["packages"] = [
            {"id": "P_LATE", "arrival_time": 0, "origin": "S", "destination": "D1", "priority": 1},
        ]
        result = simulate(validated(data))
        package = result.packages[0]
        self.assertEqual(result.failure_impacts, [])
        self.assertEqual(package["final_device_id"], "DEV1")
        d1_visit = next(v for v in package["node_visits"] if v["node_id"] == "D1")
        self.assertEqual(d1_visit["arrival_time"], Fraction(5))
        self.assertEqual(d1_visit["sort_start_time"], Fraction(5))
        self.assertEqual(d1_visit["sort_complete_time"], Fraction(6))

    def test_repeatability(self):
        scenario = validated(build_sample_dict(DEFAULT_SEED))
        first = simulate(scenario).to_dict()
        second = simulate(scenario).to_dict()
        self.assertEqual(first, second)


class RecomputeAndViewTests(unittest.TestCase):
    def test_capacity_recompute_matches_full_and_diagnosis_diff(self):
        scenario = validated(build_sample_dict(DEFAULT_SEED))
        baseline = simulate(scenario)
        report = recompute_adjustment(
            scenario,
            {"kind": "edge_capacity", "target_id": "E_M1", "value": 4},
            baseline_result=baseline,
        )
        consistency = report["consistency"]
        self.assertTrue(consistency["all_package_moments_equal"])
        self.assertTrue(consistency["unchanged_packages_preserved"])
        self.assertEqual(consistency["unexpected_changed_package_ids"], [])
        changed_edge_ids = {change["edge_id"] for change in report["diagnosis_diff"]["edge_changes"]}
        self.assertIn("E_M1", changed_edge_ids)
        diff = diff_diagnostics(baseline.diagnostics, report["adjusted_diagnosis"])
        self.assertTrue(diff["changed"])

    def test_device_priority_policy_recompute_changes_order(self):
        data = make_scenario_dict()
        data["nodes"] = [
            {"id": "D1", "kind": "sorting",
             "device": {"id": "DEV1", "node": "D1", "rate": 1, "capacity": 10, "queue_mode": "priority"}},
        ]
        data["edges"] = []
        data["packages"] = [
            {"id": "P001", "arrival_time": 0, "origin": "D1", "destination": "D1", "priority": 3, "deadline": 1},
            {"id": "P002", "arrival_time": 0, "origin": "D1", "destination": "D1", "priority": 1, "deadline": 1},
        ]
        scenario = validated(data)
        baseline = simulate(scenario)
        baseline_by_id = {p["id"]: p for p in baseline.packages}
        self.assertEqual(baseline_by_id["P002"]["completion_time"], Fraction(1))
        self.assertEqual(baseline_by_id["P001"]["completion_time"], Fraction(2))
        baseline_low_visit = next(
            v for v in baseline_by_id["P001"]["node_visits"] if v["device_id"] == "DEV1"
        )
        self.assertEqual(baseline_low_visit["queue_wait"], Fraction(1))
        device_cause = next(
            cause
            for cause in baseline.diagnostics["bottleneck_diagnosis"]["root_causes"]
            if cause["resource_type"] == "device" and cause["resource_id"] == "DEV1"
        )
        self.assertIn("priority_allocation", device_cause["candidate_causes"])

        report = recompute_adjustment(
            scenario,
            {"kind": "device_priority", "target_id": "DEV1", "value": 1, "queue_mode": "fifo"},
            baseline_result=baseline,
        )
        self.assertTrue(report["consistency"]["all_package_moments_equal"])
        adjusted_by_id = {p["id"]: p for p in report["adjusted_result"]["packages"]}
        self.assertEqual(adjusted_by_id["P001"]["completion_time"], Fraction(1))
        self.assertEqual(adjusted_by_id["P002"]["completion_time"], Fraction(2))
        adjusted_high_visit = next(
            v for v in adjusted_by_id["P002"]["node_visits"] if v["device_id"] == "DEV1"
        )
        self.assertEqual(adjusted_high_visit["queue_wait"], Fraction(1))
        self.assertTrue(report["diagnosis_diff"]["device_changes"])

    def test_svg_view_is_valid_xml_and_contains_key_resources(self):
        scenario = validated(build_sample_dict(DEFAULT_SEED))
        result = simulate(scenario)
        svg = render_svg(result)
        ET.fromstring(svg)
        text = render_text_report(result)
        self.assertIn("E_M1", text)
        self.assertIn("EVT_D1_FAILURE", text)
        self.assertIn("SORT_D1", text)


if __name__ == "__main__":
    unittest.main()
