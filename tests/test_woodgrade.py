from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

from scenario_generator import build_scenario, write_scenario
from woodgrade.history import HistoryStore
from woodgrade.model import digest_json, validate_scenario
from woodgrade.plans import simulate_plans
from woodgrade.recovery import build_recovery_order
from woodgrade.simulation import simulate_events
from woodgrade.verification import verify_with_full_recompute


class ScenarioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.raw = build_scenario(42)
        cls.validation = validate_scenario(cls.raw)
        cls.simulation = simulate_events(cls.raw)
        cls.plans = simulate_plans(cls.raw, cls.simulation)
        cls.recovery = build_recovery_order(cls.raw)
        cls.verification = verify_with_full_recompute(cls.raw, cls.simulation)

    def test_generated_scenario_is_valid_and_covers_required_forms(self) -> None:
        self.assertTrue(self.validation["valid"])
        coverage = self.raw["coverage"]
        self.assertIn("chain_dependency", coverage)
        self.assertIn("diamond_dependency", coverage)
        self.assertGreaterEqual(len(coverage["simultaneous_multi_fault"]["targets"]), 2)
        node_types = {node["type"] for node in self.raw["graph"]["nodes"]}
        self.assertEqual(node_types, {"section", "service", "link"})

    def test_generator_is_field_for_field_deterministic(self) -> None:
        self.assertEqual(build_scenario(42), build_scenario(42))
        self.assertNotEqual(digest_json(build_scenario(42)), digest_json(build_scenario(43)))
        with tempfile.TemporaryDirectory() as first, tempfile.TemporaryDirectory() as second:
            write_scenario(build_scenario(42), first)
            write_scenario(build_scenario(42), second)
            first_files = sorted(Path(first).glob("*.json"))
            second_files = sorted(Path(second).glob("*.json"))
            self.assertEqual([path.name for path in first_files], [path.name for path in second_files])
            for left, right in zip(first_files, second_files):
                self.assertEqual(left.read_bytes(), right.read_bytes(), left.name)

    def test_validation_groups_duplicate_missing_and_numeric_conflicts(self) -> None:
        invalid = copy.deepcopy(self.raw)
        invalid["graph"]["nodes"].append(copy.deepcopy(invalid["graph"]["nodes"][0]))
        invalid["graph"]["edges"].append(
            {
                "id": "E999",
                "source": "svc:edge-timeout",
                "target": "node:missing",
            }
        )
        invalid["config"]["rate_limits"]["section:S1"] = (
            invalid["ledger"]["sections"][0]["declared_capacity"] + 1
        )
        result = validate_scenario(invalid)
        self.assertFalse(result["valid"])
        codes = {conflict["type"] for conflict in result["conflicts"]}
        self.assertIn("duplicate_node_id", codes)
        self.assertIn("missing_edge_endpoint", codes)
        self.assertIn("rate_limit_exceeds_declared_capacity", codes)
        self.assertTrue(all(conflict["ids"] for conflict in result["conflicts"]))

    def test_propagation_depth_and_recovery_recompute(self) -> None:
        first = self.simulation["events"][0]
        self.assertEqual(first["failed_service_count"], 8)
        self.assertEqual(first["failed_services"]["svc:edge-timeout"]["depth"], 0)
        self.assertEqual(first["failed_services"]["svc:frame-normalizer"]["depth"], 1)
        self.assertEqual(first["failed_services"]["svc:quality-hub"]["depth"], 2)
        self.assertEqual(first["failed_services"]["svc:dimension-eval"]["depth"], 3)
        self.assertEqual(first["failed_services"]["svc:grade-fusion"]["depth"], 4)
        self.assertEqual(first["failed_services"]["svc:sort-actuator"]["depth"], 5)
        recovered = self.simulation["events"][1]
        self.assertEqual(recovered["failed_service_ids"], [])
        self.assertEqual(recovered["failed_service_count"], 0)
        self.assertTrue(all(section["available"] for section in recovered["section_availability"].values()))

    def test_independent_recompute_matches_every_service_and_section_cell(self) -> None:
        self.assertTrue(self.verification["consistent"])
        self.assertEqual(self.verification["difference_count"], 0)
        self.assertGreater(len(self.verification["service_checks"]), 0)
        self.assertGreater(len(self.verification["section_checks"]), 0)

    def test_independent_recompute_localizes_injected_difference(self) -> None:
        broken = copy.deepcopy(self.simulation)
        broken["events"][0]["failed_services"]["svc:fallback-probe"] = {
            "depth": 99,
            "source": "svc:edge-timeout",
        }
        report = verify_with_full_recompute(self.raw, broken)
        self.assertFalse(report["consistent"])
        self.assertTrue(
            any(
                item["field"] == "service:svc:fallback-probe"
                for item in report["differences"]
            )
        )

    def test_plan_comparison_and_threshold_recommendation_change(self) -> None:
        self.assertEqual(self.plans["recommended_plan"], "throttle")
        lowered = simulate_plans(self.raw, self.simulation, rate_limit_scale=0.5)
        self.assertEqual(lowered["recommended_plan"], "bypass")
        self.assertTrue(
            self.plans["threshold_sensitivity"]["recommendation_changes_with_threshold"]
        )
        self.assertIn(
            "throttle",
            [row["plan"] for row in self.plans["comparison_table"]],
        )
        self.assertIn(
            "bypass",
            [row["plan"] for row in self.plans["comparison_table"]],
        )

    def test_plan_audits_verify_monotonicity_and_capacity(self) -> None:
        self.assertTrue(self.plans["throttle_impact_monotonicity"]["ok"])
        self.assertEqual(self.plans["throttle_impact_monotonicity"]["violations"], [])
        self.assertTrue(self.plans["bypass_capacity_audit"]["ok"])
        for link_id, capacity in self.plans["bypass_capacity_audit"]["capacity"].items():
            used = self.plans["bypass_capacity_audit"]["max_single_window_usage"].get(
                link_id, 0
            )
            self.assertLessEqual(used, capacity)
        self.assertTrue(self.plans["bypass_monotonicity"]["ok"])
        for row in self.plans["bypass_monotonicity"]["by_link"].values():
            self.assertTrue(row["monotonic_non_decreasing"])
            self.assertTrue(row["within_capacity"])

    def test_recovery_order_is_feasible_and_stably_sorted(self) -> None:
        self.assertTrue(self.recovery["validation"]["feasible"])
        self.assertTrue(self.recovery["validation"]["all_sections_reachable_after_recovery"])
        self.assertEqual(self.recovery["source_event_order"]["conflicts"], [])
        actions = self.recovery["ordered_actions"]
        self.assertEqual(
            [action["node_id"] for action in actions],
            [
                "link:primary",
                "svc:edge-timeout",
                "svc:dimension-eval",
                "svc:defect-eval",
                "svc:audit-trail",
            ],
        )
        same_layer = [action for action in actions if action["layer"] == 2]
        self.assertEqual(
            [action["recovery_cost"] for action in same_layer],
            sorted(action["recovery_cost"] for action in same_layer),
        )

    def test_recovery_reports_source_order_conflict_instead_of_accepting_it(self) -> None:
        conflicting = copy.deepcopy(self.raw)
        conflicting["detection_events"] = []
        conflicting["control_events"] = [
            {
                "id": "F1",
                "time": 1,
                "type": "fault",
                "target": "link:primary",
            },
            {
                "id": "F2",
                "time": 2,
                "type": "fault",
                "target": "svc:edge-timeout",
            },
            {
                "id": "R2",
                "time": 3,
                "type": "recovery",
                "target": "svc:edge-timeout",
                "cost": 3,
            },
            {
                "id": "R1",
                "time": 4,
                "type": "recovery",
                "target": "link:primary",
                "cost": 4,
            },
        ]
        report = build_recovery_order(conflicting)
        self.assertFalse(report["source_event_order"]["feasible"])
        conflict = report["source_event_order"]["conflicts"][0]
        self.assertEqual(conflict["event_id"], "R2")
        self.assertEqual(conflict["time"], 3)
        self.assertEqual(conflict["unfinished_prerequisite_ids"], ["link:primary"])
        self.assertTrue(report["validation"]["feasible"])
        self.assertEqual(report["ordered_actions"][0]["node_id"], "link:primary")

    def test_missing_recovery_action_suppresses_generated_order(self) -> None:
        missing = copy.deepcopy(self.raw)
        missing["control_events"] = [
            event
            for event in missing["control_events"]
            if not (
                event["type"] == "recovery"
                and event["target"] == "svc:edge-timeout"
            )
        ]
        report = build_recovery_order(missing)
        self.assertFalse(report["validation"]["feasible"])
        self.assertIsNone(report["ordered_actions"])
        self.assertEqual(
            report["validation"]["conflicts"][0]["kind"], "missing_recovery_action"
        )


class HistoryTests(unittest.TestCase):
    def _result(self) -> dict:
        return {
            "validation": {"valid": True},
            "simulation": {"events": [], "summary": {}},
            "plans": {
                "recommended_plan": "throttle",
                "recommendation_reason": "lower loss",
                "comparison_table": [],
                "threshold_sensitivity": {},
            },
            "recovery": {
                "ordered_actions": [],
                "validation": {"feasible": True},
                "source_event_order": {"feasible": True},
            },
            "acceptance": {"status": "ok"},
        }

    def test_history_reuses_identical_content_and_preserves_changed_version(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            store = HistoryStore(tmp)
            snapshot = {"config": {"rate_limits": {"section:S1": 1}}}
            first = store.record_run(snapshot, self._result())
            self.assertEqual(first["mode"], "created")
            self.assertEqual(first["version"], 1)
            second = store.record_run(copy.deepcopy(snapshot), self._result())
            self.assertEqual(second["mode"], "reused")
            self.assertEqual(second["version"], 1)
            changed = store.record_run(
                {"config": {"rate_limits": {"section:S1": 0.5}}},
                self._result(),
            )
            self.assertEqual(changed["mode"], "created")
            self.assertEqual(changed["version"], 2)
            self.assertTrue(changed["content_changed"])
            index = json.loads((Path(tmp) / "index.json").read_text(encoding="utf-8"))
            self.assertEqual(len(index["versions"]), 2)
            self.assertEqual(len(index["runs"]), 3)
            for version in index["versions"]:
                self.assertTrue((Path(tmp) / version["file"]).is_file())


if __name__ == "__main__":
    unittest.main(verbosity=2)
