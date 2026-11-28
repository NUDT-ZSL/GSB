from __future__ import annotations

import copy
import json
import shutil
import tempfile
import unittest
from pathlib import Path

from spares_sre.engine import simulate
from spares_sre.normalize import load_scenario
from spares_sre.persistence import ScenarioStore
from spares_sre.runner import build_run
from tools.generate_scenario import write_scenario
from tools.verify_acceptance import _compare_trace, verify


class ScenarioAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.scenario_dir = Path(cls.temp.name) / "input"
        write_scenario(cls.scenario_dir)
        cls.scenario = load_scenario(cls.scenario_dir)
        cls.result = build_run(cls.scenario_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_normalization_conflicts_are_localized(self) -> None:
        codes = [error["code"] for error in self.scenario["errors"]]
        self.assertEqual(
            codes,
            [
                "missing_dc",
                "duplicate_service_declaration",
                "capacity_below_current_load",
            ],
        )
        records = {
            error["code"]: error.get("record_id") for error in self.scenario["errors"]
        }
        self.assertEqual(records["missing_dc"], "REG-SVC-007")
        self.assertEqual(records["duplicate_service_declaration"], "REG-SVC-008")
        self.assertEqual(records["capacity_below_current_load"], "REG-EDGE-005")
        self.assertEqual(self.scenario["services"]["svc-catalog"]["team"], "catalog-oncall")
        self.assertEqual(
            self.scenario["services"]["svc-legacy-probe"]["dc"], "UNASSIGNED"
        )
        conflict = self.scenario["edges"]["edge-inventory-order"]
        self.assertEqual(conflict["reported_current_load"], 560.0)
        self.assertEqual(conflict["current_load"], 450.0)

    def test_probe_percentiles_are_normalized(self) -> None:
        catalog = self.scenario["services"]["svc-catalog"]
        self.assertEqual(catalog["probe_sample_count"], 24)
        self.assertEqual(set(catalog["latency_percentiles"]), {"p50", "p95", "p99"})
        values = [
            catalog["latency_percentiles"]["p50"],
            catalog["latency_percentiles"]["p95"],
            catalog["latency_percentiles"]["p99"],
        ]
        self.assertEqual(values, sorted(values))

    def test_event_engine_is_deterministic_and_time_ordered(self) -> None:
        repeated = simulate(self.scenario, include_trace=True)
        self.assertEqual(repeated["trace"], self.result["trace"])
        self.assertEqual(
            repeated["failure_timetable"], self.result["failure_timetable"]
        )
        same_time = [
            event["event_id"]
            for event in self.result["trace"]
            if event["logical_time"] == 10
        ]
        self.assertEqual(
            same_time, ["EVT-20261129-001", "EVT-20261129-002"]
        )

    def test_input_event_order_does_not_change_trace(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            copied = Path(temp) / "input"
            shutil.copytree(self.scenario_dir, copied)
            events_path = copied / "events.json"
            events_doc = json.loads(events_path.read_text(encoding="utf-8"))
            events_doc["events"].reverse()
            events_path.write_text(
                json.dumps(events_doc, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            reversed_result = build_run(copied)
        self.assertNotEqual(
            reversed_result["input_fingerprint"], self.result["input_fingerprint"]
        )
        self.assertEqual(reversed_result["trace"], self.result["trace"])
        self.assertEqual(
            reversed_result["failure_timetable"], self.result["failure_timetable"]
        )

    def test_first_failure_path_uses_depth_then_lexicographic_path(self) -> None:
        first_inventory_event = next(
            event
            for event in self.result["trace"]
            if event["event_id"] == "EVT-20261129-001"
        )
        order_path = first_inventory_event["first_failure_paths"]["svc-order-api"]
        self.assertEqual(order_path["depth"], 1)
        self.assertEqual(order_path["path"], ["svc-catalog", "svc-order-api"])
        self.assertLess(
            ["svc-catalog", "svc-order-api"],
            ["svc-inventory", "svc-order-api"],
        )

    def test_business_mapping_has_stage_and_station_views(self) -> None:
        stages = self.result["stage_summary"]
        self.assertFalse(stages["query"]["unavailable"])
        self.assertTrue(stages["order_acceptance"]["unavailable"])
        self.assertTrue(stages["transfer_dispatch"]["unavailable"])
        self.assertEqual(
            stages["order_acceptance"]["availability_loss_ratio"], 1.0
        )
        self.assertEqual(self.result["affected_station_count"], 6)
        self.assertEqual(
            self.result["station_summary"]["ST-005"]["unavailable_stages"],
            ["order_acceptance", "transfer_dispatch"],
        )
        self.assertEqual(
            self.result["station_summary"]["ST-006"]["unavailable_stages"],
            ["transfer_dispatch"],
        )

    def test_isolation_never_increases_affected_services(self) -> None:
        self.assertTrue(self.result["analysis"]["isolation_nonincrease_ok"])
        for service_id, plans in self.result["analysis"]["plans"].items():
            isolation = plans["isolation"]
            self.assertLessEqual(
                isolation["after"]["affected_service_count"],
                isolation["before"]["affected_service_count"],
                service_id,
            )
            self.assertTrue(
                isolation["affected_services_subset_of_baseline"], service_id
            )

    def test_repair_actions_are_unique_and_stably_ranked(self) -> None:
        actions = self.result["analysis"]["repair_actions"]
        service_ids = [action["service_id"] for action in actions]
        self.assertEqual(len(service_ids), len(set(service_ids)))
        self.assertEqual({action["action_type"] for action in actions}, {
            "repair",
            "rate_limit",
            "isolation",
        })
        expected = sorted(
            actions,
            key=lambda action: (
                -action["score"],
                -action["business_level"],
                action["service_id"],
            ),
        )
        self.assertEqual(actions, expected)
        self.assertEqual([action["rank"] for action in actions], [1, 2, 3, 4])

    def test_equal_scores_break_by_business_level_then_service_id(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            scenario_dir = Path(temp) / "input"
            write_scenario(scenario_dir)
            policy_path = scenario_dir / "capacity_policy.json"
            policy = json.loads(policy_path.read_text(encoding="utf-8"))
            for key in policy["score_weights"]:
                policy["score_weights"][key] = 0.0
            policy_path.write_text(
                json.dumps(policy, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            tied = build_run(scenario_dir)
        actions = tied["analysis"]["repair_actions"]
        self.assertEqual({action["score"] for action in actions}, {0.0})
        self.assertEqual(
            [action["service_id"] for action in actions],
            [
                "svc-catalog",
                "svc-order-api",
                "svc-dispatch",
                "svc-inventory",
            ],
        )

    def test_recovery_state_has_three_residual_classes(self) -> None:
        recovery = self.result["recovery_state"]
        self.assertEqual(recovery["recovered_services"], ["svc-catalog", "svc-inventory"])
        self.assertEqual(recovery["still_failed_services"], ["svc-order-api"])
        self.assertEqual(
            recovery["unreachable_due_to_upstream"],
            ["svc-dispatch", "svc-warehouse"],
        )

    def test_independent_naive_replay_matches_all_events(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "snapshot.db"
            with ScenarioStore(db_path) as store:
                store.save_run(
                    self.result["scenario_id"],
                    self.result["input_fingerprint"],
                    self.result["run_id"],
                    self.result,
                    {"scenario_id": self.result["scenario_id"]},
                )
            report = verify(self.scenario_dir, db_path=db_path)
        self.assertTrue(report["summary"]["passed"], report["summary"])
        self.assertIsNone(report["summary"]["first_mismatch"])
        self.assertTrue(report["summary"]["recovery_replay_consistent"])

    def test_verifier_reports_first_divergent_event_and_service(self) -> None:
        altered = copy.deepcopy(self.result)
        first = altered["trace"][0]
        removed_service = first["affected_services"].pop()
        first["first_failure_paths"].pop(removed_service, None)
        comparison = _compare_trace(altered, self.result)
        self.assertFalse(comparison["consistent"])
        self.assertEqual(comparison["mismatch"]["event_id"], first["event_id"])
        self.assertEqual(comparison["mismatch"]["service_id"], removed_service)

    def test_fingerprint_change_replaces_snapshot_and_keeps_version_history(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            scenario_dir = Path(temp) / "input"
            write_scenario(scenario_dir)
            db_path = Path(temp) / "snapshot.db"
            first = build_run(scenario_dir)
            with ScenarioStore(db_path) as store:
                first_metadata = store.save_run(
                    first["scenario_id"],
                    first["input_fingerprint"],
                    first["run_id"],
                    first,
                    {"scenario_id": first["scenario_id"]},
                )
                self.assertEqual(first_metadata["version"], 1)

                policy_path = scenario_dir / "capacity_policy.json"
                policy = json.loads(policy_path.read_text(encoding="utf-8"))
                policy["score_weights"]["affected_requests"] = 0.002
                policy_path.write_text(
                    json.dumps(policy, ensure_ascii=False, indent=2, sort_keys=True)
                    + "\n",
                    encoding="utf-8",
                )
                second = build_run(scenario_dir)
                self.assertNotEqual(
                    first["input_fingerprint"], second["input_fingerprint"]
                )
                second_metadata = store.save_run(
                    second["scenario_id"],
                    second["input_fingerprint"],
                    second["run_id"],
                    second,
                    {"scenario_id": second["scenario_id"]},
                )
                self.assertEqual(second_metadata["version"], 2)
                exported = store.export_latest(second["scenario_id"])
                history = store.history_versions(second["scenario_id"])

                self.assertEqual(
                    exported["persistence"]["history_versions"][0]["version"], 1
                )
                self.assertEqual(history["current_version"], 2)
                self.assertEqual(
                    [entry["version"] for entry in history["history_versions"]], [1]
                )

                self.assertEqual(
                    store.connection.execute("SELECT COUNT(*) FROM runs").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    store.connection.execute(
                        "SELECT COUNT(*) FROM event_results"
                    ).fetchone()[0],
                    second["event_count"],
                )
                self.assertEqual(
                    store.connection.execute(
                        "SELECT COUNT(*) FROM plan_results"
                    ).fetchone()[0],
                    len(second["analysis"]["candidate_roots"]) * 2,
                )

                same_again = store.save_run(
                    second["scenario_id"],
                    second["input_fingerprint"],
                    second["run_id"],
                    second,
                    {"scenario_id": second["scenario_id"]},
                )
                self.assertEqual(same_again["version"], 2)
                self.assertEqual(
                    [entry["version"] for entry in store.history_versions(
                        second["scenario_id"]
                    )["history_versions"]],
                    [1],
                )


if __name__ == "__main__":
    unittest.main()
