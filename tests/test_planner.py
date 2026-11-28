from __future__ import annotations

import copy
import json
import unittest

from grid_comm_planner import (
    ProjectValidationError,
    build_acceptance_project,
    compare_plans,
    generate_project,
    incremental_replan,
    plan_project,
    validate_project,
)
from grid_comm_planner.util import canonical_json


class GeneratorTests(unittest.TestCase):
    def test_same_parameters_are_byte_deterministic(self) -> None:
        first = generate_project(123, site_count=3, time_count=8)
        second = generate_project(123, site_count=3, time_count=8)
        third = generate_project(124, site_count=3, time_count=8)
        self.assertEqual(canonical_json(first), canonical_json(second))
        self.assertNotEqual(canonical_json(first), canonical_json(third))

    def test_generated_project_validates_for_small_site_count(self) -> None:
        for sites, time_count in ((2, 6), (3, 8), (4, 12)):
            project = generate_project(7, site_count=sites, time_count=time_count)
            report = validate_project(project)
            self.assertTrue(report["valid"], report["errors"])
            self.assertTrue(
                all(
                    event["time"] in project["simulation"]["times"]
                    for event in project["events"]
                )
            )


class ValidationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = build_acceptance_project()

    def test_unknown_path_endpoint_has_required_error_context(self) -> None:
        project = copy.deepcopy(self.project)
        project["paths"][0]["endpoints"]["source_station_id"] = "MISSING-ST"
        report = validate_project(project)
        self.assertFalse(report["valid"])
        error = next(
            item for item in report["errors"] if item["code"] == "E_PATH_ENDPOINT_UNKNOWN"
        )
        self.assertEqual(error["station_id"], "MISSING-ST")
        self.assertEqual(error["path_id"], "P1")
        self.assertEqual(error["field_path"], "paths[0].source_station_id")

    def test_empty_project_is_rejected(self) -> None:
        report = validate_project({"stations": []})
        self.assertFalse(report["valid"])
        fields = {item["field_path"] for item in report["errors"]}
        self.assertTrue({"stations", "paths", "business_flows"} <= fields)

    def test_meters_and_terminals_can_be_declared_separately(self) -> None:
        project = copy.deepcopy(self.project)
        station = project["stations"][1]
        devices = station.pop("devices")
        station["meters"] = [item for item in devices if item["device_type"] == "smart_meter"]
        station["terminals"] = [
            item for item in devices if item["device_type"] == "metering_terminal"
        ]
        report = validate_project(project)
        self.assertTrue(report["valid"], report["errors"])
        self.assertEqual(plan_project(project)["summary"]["flow_count"], 6)

    def test_flow_referencing_unknown_station_rejects_project(self) -> None:
        project = copy.deepcopy(self.project)
        project["business_flows"][0]["five_tuple"]["source_station_id"] = "MISSING-ST"
        report = validate_project(project)
        self.assertFalse(report["valid"])
        self.assertTrue(
            any(
                item["code"] == "E_FLOW_STATION_UNKNOWN"
                and item["flow_id"] == "F1"
                and item["station_id"] == "MISSING-ST"
                for item in report["errors"]
            )
        )
        with self.assertRaises(ProjectValidationError):
            plan_project(project)

    def test_missing_health_thresholds_rejects_complete_project(self) -> None:
        project = copy.deepcopy(self.project)
        del project["paths"][0]["health_thresholds"]
        report = validate_project(project)
        self.assertFalse(report["valid"])
        missing = [
            item
            for item in report["errors"]
            if item["code"] == "E_HEALTH_THRESHOLD_MISSING"
        ]
        self.assertEqual(len(missing), 3)
        self.assertTrue(all(item["path_id"] == "P1" for item in missing))
        self.assertTrue(all(item["field_path"].startswith("paths[0].") for item in missing))


class HealthAndPlanningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = build_acceptance_project()
        cls.plan = plan_project(cls.project)

    def test_same_time_samples_are_deterministically_aggregated(self) -> None:
        p1 = self.plan["path_status"]["P1"]
        first = p1["sample_trajectory"][0]
        self.assertEqual(first["sample_count"], 2)
        self.assertEqual(first["metrics"]["latency_ms"], 10.5)
        self.assertEqual(first["metrics"]["loss_pct"], 0.25)
        self.assertEqual(first["metrics"]["available_bandwidth_mbps"], 19)
        self.assertEqual(
            [item["sample_id"] for item in first["trigger_samples"]],
            ["10-0-A", "10-0-B"],
        )

    def test_event_and_sample_state_transitions_are_exact(self) -> None:
        p1 = self.plan["path_status"]["P1"]
        states = {entry["time"]: entry["state"] for entry in p1["trajectory"]}
        self.assertEqual(states[1], "available")
        self.assertEqual(states[2], "down")
        self.assertEqual(states[3], "down")
        self.assertEqual(states[4], "available")
        transition_times = [item["time"] for item in p1["transitions"]]
        self.assertIn(2, transition_times)
        self.assertIn(4, transition_times)
        p3 = self.plan["path_status"]["P3"]
        p3_states = {entry["time"]: entry["state"] for entry in p3["trajectory"]}
        self.assertEqual(p3_states[5], "degraded")

    def test_primary_backup_and_first_hop_disjointness(self) -> None:
        f1_t0 = self.plan["flows"]["F1"]["per_time"][0]
        self.assertEqual(f1_t0["primary_path_id"], "P1")
        self.assertEqual(f1_t0["backup_path_id"], "P2")
        self.assertTrue(f1_t0["first_hop_difference"]["disjoint"])
        p2 = next(
            item
            for item in self.plan["path_status"]["P2"]["trajectory"]
            if item["time"] == 0
        )
        self.assertEqual(p2["state"], "available")
        self.assertFalse(
            self.plan["flows"]["F3"]["per_time"][1]["first_hop_difference"]["shared"]
        )

    def test_priority_contention_arbitration_and_load_balance(self) -> None:
        f1_t0 = self.plan["flows"]["F1"]["per_time"][0]
        f2_t0 = self.plan["flows"]["F2"]["per_time"][0]
        self.assertEqual(f1_t0["selected_path_id"], "P1")
        self.assertEqual(f2_t0["selected_path_id"], "P2")
        record = next(
            item
            for item in self.plan["contention_records"]
            if item["time"] == 0 and item["path_id"] == "P1"
        )
        self.assertEqual(record["contender_flow_ids"], ["F1", "F2"])
        self.assertEqual(
            [item["flow_id"] for item in record["arbitration_order"]],
            ["F1", "F2"],
        )
        self.assertEqual(record["arbitration_order"][0]["decision"], "allocated_on_preferred")
        self.assertEqual(record["arbitration_order"][1]["decision"], "rerouted")
        load = next(
            item for item in self.plan["path_loads"] if item["time"] == 0
        )["paths"]["P1"]
        self.assertEqual(load["allocated_mbps"], 8)
        self.assertEqual(load["remaining_mbps"], 11)

    def test_fault_recovery_failback_and_flapping(self) -> None:
        f1 = {entry["time"]: entry for entry in self.plan["flows"]["F1"]["per_time"]}
        self.assertEqual(f1[2]["selected_path_id"], "P2")
        self.assertEqual(f1[2]["switch_reason"], "backup_activation_after_primary_fault")
        self.assertEqual(f1[4]["selected_path_id"], "P1")
        self.assertEqual(f1[4]["switch_reason"], "failback_primary_recovered")
        self.assertIn("F1", self.plan["flapping_flows"])
        self.assertTrue(self.plan["flows"]["F1"]["flapping"]["candidate_paths"])

    def test_sla_accounts_are_traceable_to_flow_slots(self) -> None:
        group = self.plan["sla"]["by_supply_office_priority"]["SO-1|P1"]
        self.assertEqual(group["flow_count"], 1)
        self.assertEqual(group["flow_ids"], ["F1"])
        flow_account = group["flows"]["F1"]
        self.assertEqual(group["active_slots"], flow_account["active_slots"])
        self.assertEqual(group["violation_slots"], flow_account["violation_slots"])
        self.assertEqual(
            group["path_utilization"]["P1"]["used_slots"],
            flow_account["path_utilization"].get("P1", {}).get("used_slots", 0),
        )
        self.assertIn("violations", flow_account)


class IncrementalTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.project = build_acceptance_project()
        cls.baseline = plan_project(cls.project)

    def test_path_threshold_patch_recomputes_only_dependent_flows(self) -> None:
        patch = {"paths": {"P1": {"health_thresholds": {"max_latency_ms": 8}}}}
        result = incremental_replan(self.project, patch, baseline_plan=self.baseline)
        self.assertEqual(result["affected_flow_ids"], ["F1", "F2", "F3"])
        self.assertEqual(result["reused_flow_ids"], ["F4", "F5", "F6"])
        self.assertTrue(result["comparison"]["consistent"])
        self.assertTrue(result["comparison"]["unaffected_flow_records_reused"])
        self.assertIsNone(result["comparison"]["first_inconsistency_time"])
        for flow_id in ("F4", "F5", "F6"):
            self.assertEqual(
                canonical_json(result["plan"]["flows"][flow_id]),
                canonical_json(self.baseline["flows"][flow_id]),
            )

    def test_sla_only_patch_has_no_flow_recompute(self) -> None:
        patch = {"policy": {"sla_tick_seconds": 2}}
        result = incremental_replan(self.project, patch, baseline_plan=self.baseline)
        self.assertEqual(result["affected_flow_ids"], [])
        self.assertEqual(
            result["reused_flow_ids"],
            ["F1", "F2", "F3", "F4", "F5", "F6"],
        )
        self.assertTrue(result["comparison"]["consistent"])
        group = result["plan"]["sla"]["by_supply_office_priority"]["SO-1|P1"]
        self.assertEqual(group["tick_seconds"], 2)
        self.assertEqual(group["observed_seconds"], group["active_slots"] * 2)

    def test_time_grid_patch_recomputes_all_flows(self) -> None:
        patch = {"simulation": {"times": list(range(9))}}
        result = incremental_replan(self.project, patch, baseline_plan=self.baseline)
        self.assertEqual(len(result["affected_flow_ids"]), 6)
        self.assertTrue(result["comparison"]["consistent"])

    def test_global_weight_change_is_compared_against_full_recompute(self) -> None:
        patch = {
            "policy": {
                "score_weights": {"latency": 0.2, "loss": 0.5, "bandwidth": 0.3}
            }
        }
        result = incremental_replan(self.project, patch, baseline_plan=self.baseline)
        self.assertTrue(result["comparison"]["consistent"])
        self.assertEqual(len(result["affected_flow_ids"]), 6)
        self.assertEqual(result["full_recompute_summary"]["flow_count"], 6)

    def test_set_patch_updates_nested_field_path(self) -> None:
        patch = {
            "set": [
                {
                    "field_path": "paths[0].health_thresholds.max_latency_ms",
                    "value": 45,
                }
            ]
        }
        result = incremental_replan(self.project, patch, baseline_plan=self.baseline)
        self.assertTrue(result["comparison"]["consistent"])
        self.assertEqual(result["plan"]["path_status"]["P1"]["thresholds"]["max_latency_ms"], 45)

    def test_compare_plan_reports_first_inconsistent_time(self) -> None:
        full = copy.deepcopy(self.baseline)
        incremental = copy.deepcopy(self.baseline)
        incremental["flows"]["F2"]["per_time"][2]["selected_path_id"] = "BROKEN"
        comparison = compare_plans(
            full,
            incremental,
            baseline_plan=self.baseline,
            reused_flow_ids=["F2"],
        )
        self.assertFalse(comparison["consistent"])
        self.assertEqual(comparison["first_mismatch"]["flow_id"], "F2")
        self.assertEqual(comparison["first_inconsistency_time"], 2)


if __name__ == "__main__":
    unittest.main()
