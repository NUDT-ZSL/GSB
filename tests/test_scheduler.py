import tempfile
import unittest
from pathlib import Path

from gpu_dispatch.app import resume_with_sqlite, run_in_memory, run_with_sqlite
from gpu_dispatch.config import catalog_for_seed
from gpu_dispatch.generator import (
    build_arbitration_tie,
    build_deadline_cluster,
    build_main_bundle,
    build_memory_shortage,
    build_preempt_no_recovery,
)
from gpu_dispatch.normalization import normalize_bundle
from gpu_dispatch.report import compare_results
from gpu_dispatch.storage import SchedulerStore


def normalize_scenario(scenario):
    bundle = normalize_bundle(scenario["requests"], scenario["instances"], scenario["catalog"])
    bundle["seed"] = scenario["seed"]
    return bundle


class NormalizationTests(unittest.TestCase):
    def test_duplicate_merge_validation_and_slack_order(self):
        raw = build_main_bundle(20261205)
        bundle = normalize_bundle(raw["requests"], raw["instances"], raw["catalog"])

        merged = {request["request_id"]: request for request in bundle["requests"]}
        duplicate = merged["MAIN-DUP-01"]
        self.assertEqual(duplicate["arrival"], 8)
        self.assertEqual(duplicate["deadline"], 25)
        self.assertEqual(duplicate["slack"], 13)
        self.assertEqual(duplicate["duplicate_count"], 2)

        diagnostic_ids = {item["request_id"] for item in bundle["diagnostics"]}
        self.assertEqual(
            diagnostic_ids,
            {"MAIN-BAD-UNKNOWN", "MAIN-BAD-COMPUTE", "MAIN-BAD-DEADLINE"},
        )
        self.assertTrue(all(item["code"] == "E_REQ" for item in bundle["diagnostics"]))

        keys = [
            (request["slack"], request["deadline"], request["request_id"])
            for request in bundle["requests"]
        ]
        self.assertEqual(keys, sorted(keys))
        self.assertEqual(
            bundle["slack_vector"],
            [request["deadline"] - request["arrival"] - request["compute"] for request in bundle["requests"]],
        )

    def test_memory_coefficient_and_static_feasibility_boundary(self):
        scenario = build_memory_shortage()
        bundle = normalize_scenario(scenario)
        matches = {
            (item["request_id"], item["instance_id"]): item
            for item in bundle["feasibility"]
        }
        exact = matches[("MEM-EXACT", "MEM-GPU-1")]
        bad = matches[("MEM-BAD", "MEM-GPU-1")]
        self.assertTrue(exact["feasible"])
        self.assertEqual(exact["memory_required"], 14)
        self.assertFalse(bad["feasible"])
        self.assertEqual(bad["reason"], "MEMORY_CAPACITY_EXCEEDED")
        no_fit = {item["request_id"]: item for item in bundle["no_fit"]}
        self.assertEqual(no_fit["MEM-BAD"]["category"], "MEMORY_SHORTAGE")
        self.assertEqual(
            no_fit["MEM-BAD"]["evidence_code"],
            "ALL_VERSION_COMPATIBLE_INSTANCES_MEMORY_INSUFFICIENT",
        )


class AnchorScenarioTests(unittest.TestCase):
    def test_deadline_cluster_arbitration_and_recovery(self):
        bundle = normalize_scenario(build_deadline_cluster())
        _, result = run_in_memory(bundle)
        completions = {item["request_id"]: item["completion_time"] for item in result["completions"]}
        self.assertEqual(
            completions,
            {
                "DC-U01": 4,
                "DC-U02": 4,
                "DC-U03": 4,
                "DC-U04": 4,
                "DC-U05": 6,
                "DC-U06": 6,
                "DC-LONG": 8,
            },
        )
        self.assertEqual(len(result["preemptions"]), 1)
        event = result["preemptions"][0]
        self.assertEqual(event["request_id"], "DC-LONG")
        self.assertEqual(event["preemptor_id"], "DC-U04")
        self.assertEqual(event["at_round"], 2)
        self.assertEqual(event["remaining_amount"], 4)
        recovery = result["recoveries"][0]
        self.assertEqual(recovery["recovery_round"], 4)
        self.assertEqual(recovery["wait_before_recovery"], 2)
        self.assertEqual(recovery["slack_at_recovery"], 22)
        self.assertFalse(recovery["delay_candidate"])
        self.assertEqual(result["violations"], [])
        self.assertTrue(result["conservation"]["ok"])

    def test_memory_shortage_attribution(self):
        bundle = normalize_scenario(build_memory_shortage())
        _, result = run_in_memory(bundle)
        violations = {item["request_id"]: item for item in result["violations"]}
        self.assertIn("MEM-BAD", violations)
        self.assertEqual(violations["MEM-BAD"]["category"], "MEMORY_SHORTAGE")
        self.assertIsNone(violations["MEM-BAD"]["completion_time"])
        completions = {item["request_id"]: item["completion_time"] for item in result["completions"]}
        self.assertEqual(completions["MEM-EXACT"], 7)
        self.assertEqual(completions["MEM-TEXT-OK"], 5)
        self.assertTrue(result["conservation"]["ok"])

    def test_preemption_no_recovery_negative_slack_attribution(self):
        bundle = normalize_scenario(build_preempt_no_recovery())
        _, result = run_in_memory(bundle)
        completions = {item["request_id"]: item["completion_time"] for item in result["completions"]}
        self.assertEqual(completions["PRE-H01"], 8)
        self.assertEqual(completions["PRE-V01"], 14)
        event = result["preemptions"][0]
        self.assertEqual(
            (event["request_id"], event["preemptor_id"], event["at_round"], event["remaining_amount"]),
            ("PRE-V01", "PRE-H01", 4, 6),
        )
        recovery = result["recoveries"][0]
        self.assertEqual(
            (recovery["recovery_round"], recovery["instance_id"], recovery["wait_before_recovery"], recovery["slack_at_recovery"]),
            (8, "PRE-GPU", 4, -2),
        )
        self.assertTrue(recovery["delay_candidate"])
        violation = next(item for item in result["violations"] if item["request_id"] == "PRE-V01")
        self.assertEqual(violation["category"], "PREEMPTION_DELAY")
        self.assertEqual(violation["overdue_amount"], 2)
        self.assertEqual(
            violation["evidence"]["negative_recoveries"][0]["slack_at_recovery"], -2
        )
        self.assertTrue(result["conservation"]["ok"])

    def test_tie_break_deadline_then_request_id(self):
        bundle = normalize_scenario(build_arbitration_tie())
        _, result = run_in_memory(bundle)
        self.assertEqual(
            [item["request_id"] for item in result["slack_order"]], ["TIE-B", "TIE-A"]
        )
        completions = {item["request_id"]: item["completion_time"] for item in result["completions"]}
        self.assertEqual(completions["TIE-B"], 4)
        self.assertEqual(completions["TIE-A"], 8)
        self.assertEqual(result["preemptions"], [])
        self.assertTrue(result["conservation"]["ok"])


class ResumeAndConservationTests(unittest.TestCase):
    def test_non_preemptible_job_protects_later_urgent_request(self):
        scenario = {
            "seed": 1,
            "catalog": catalog_for_seed(),
            "instances": [
                {
                    "instance_id": "NP-GPU",
                    "memory_capacity": 64,
                    "compute_capacity": 1,
                    "resident_versions": ["MV-3.2"],
                }
            ],
            "requests": [
                {
                    "request_id": "NP-PROTECTED",
                    "model_type": "vision_material",
                    "arrival": 0,
                    "compute": 4,
                    "deadline": 20,
                    "preemptible": False,
                },
                {
                    "request_id": "NP-URGENT",
                    "model_type": "vision_material",
                    "arrival": 1,
                    "compute": 1,
                    "deadline": 2,
                },
            ],
        }
        bundle = normalize_scenario(scenario)
        _, result = run_in_memory(bundle)
        self.assertEqual(result["preemptions"], [])
        completions = {
            item["request_id"]: item["completion_time"] for item in result["completions"]
        }
        self.assertEqual(completions["NP-PROTECTED"], 4)
        self.assertEqual(completions["NP-URGENT"], 5)
        violation = next(item for item in result["violations"] if item["request_id"] == "NP-URGENT")
        self.assertEqual(violation["category"], "INSTANCE_SHORTAGE")
        self.assertEqual(violation["evidence"]["evidence_code"], "GPU_INSTANCE_CAPACITY_CONTENTION")

    def test_staged_checkpoint_resume_matches_full_run(self):
        raw = build_main_bundle(42)
        bundle = normalize_bundle(raw["requests"], raw["instances"], raw["catalog"])
        bundle["seed"] = 42

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            full = run_with_sqlite(bundle, root / "full.db", "full-run")
            staged = run_with_sqlite(bundle, root / "staged.db", "staged-run", max_rounds=5)
            self.assertEqual(staged["result"]["meta"]["committed_rounds"], 5)
            self.assertFalse(staged["result"]["meta"]["all_completed"])

            resumed = resume_with_sqlite(root / "staged.db")
            parity = compare_results(full["result"], resumed["result"])
            self.assertTrue(parity["ok"], parity)
            self.assertTrue(resumed["result"]["conservation"]["ok"])

            store = SchedulerStore(root / "staged.db")
            try:
                counts = store.table_counts()
                self.assertGreater(counts["round_checkpoints"], 5)
                self.assertGreater(counts["occupancy_curve"], 0)
                self.assertGreater(counts["violations"], 0)
                run_id, state = store.latest_checkpoint()
                self.assertEqual(run_id, "staged-run")
                self.assertEqual(state["current_round"], resumed["result"]["meta"]["committed_rounds"])
            finally:
                store.close()

    def test_multiple_seeds_preserve_capacity_and_work_conservation(self):
        for seed in (1, 42, 999):
            with self.subTest(seed=seed):
                raw = build_main_bundle(seed)
                bundle = normalize_bundle(raw["requests"], raw["instances"], raw["catalog"])
                bundle["seed"] = seed
                _, result = run_in_memory(bundle)
                self.assertTrue(result["conservation"]["ok"])
                self.assertTrue(result["summary"]["resource_integrity_ok"])
                for row in result["conservation"]["instance_allocation_balance"]:
                    self.assertLessEqual(row["memory_peak"], row["memory_capacity"])
                    self.assertLessEqual(row["compute_peak"], row["compute_capacity"])


if __name__ == "__main__":
    unittest.main()
