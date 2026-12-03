"""Stdlib-only acceptance checks for the deterministic reference scenario."""

import json
import unittest

from safe_link.engine import evaluate_dataset, run_analysis
from safe_link.generator import dumps, generate_baseline, generate_dataset
from safe_link.reference_risk import verify_report
from safe_link.store import audit_query, persist_report


class AcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = run_analysis()

    def test_generator_and_affected_sets_are_deterministic(self):
        first = generate_dataset()
        second = generate_dataset()
        self.assertEqual(dumps(first), dumps(second))
        self.assertEqual(self.report["affected"]["direct_device_ids"], ["D2", "D4"])
        self.assertEqual(
            self.report["affected"]["indirect_device_ids"], ["D3", "D5", "D6"]
        )
        self.assertEqual(
            [item["check_id"] for item in self.report["affected"]["checks"]],
            [
                "C-D2-01",
                "C-D2-02",
                "C-D3-01",
                "C-D3-02",
                "C-D4-01",
                "C-D5-01",
                "C-D6-01",
            ],
        )

    def test_anomaly_classes_and_independent_risk_reference(self):
        evaluation = evaluate_dataset(generate_dataset())
        self.assertEqual(evaluation["summary"]["STALE"], 2)
        self.assertEqual(evaluation["summary"]["DUPLICATE"], 1)
        self.assertEqual(evaluation["summary"]["MISSING"], 3)
        reference = verify_report(self.report)
        self.assertTrue(reference["ok"])

    def test_rollback_conflict_adjustment_and_baseline_comparison(self):
        rollback = self.report["rollback"]
        self.assertTrue(rollback["feasible"])
        self.assertTrue(rollback["sequence_changed"])
        self.assertGreaterEqual(len(rollback["conflicts"]), 1)
        self.assertEqual(
            rollback["adjusted_sequence"],
            ["RB-01", "RB-03", "RB-02", "RB-04", "RB-05", "RB-06", "RB-07", "RB-08"],
        )
        diff = self.report["diff_check"]
        self.assertTrue(diff["verified"])
        self.assertTrue(diff["conclusion_consistent"])
        self.assertEqual(diff["intolerable_count"], 0)
        self.assertEqual(diff["first_difference_check_id"], "C-D2-02")
        baseline_two = generate_baseline()
        self.assertEqual(baseline_two["meta"]["run_kind"], "BASELINE")

    def test_sqlite_audit_round_trip(self):
        counts = persist_report("artifacts/test_acceptance.db", self.report)
        self.assertEqual(counts["risk_grade"], 7)
        self.assertEqual(counts["rollback_step"], 8)
        result = audit_query(
            "artifacts/test_acceptance.db",
            plan_id=self.report["sample"]["plan_id"],
            check_id="C-D2-02",
        )
        self.assertTrue(result["ok"])
        self.assertEqual(result["record_count"], 1)
        record = result["records"][0]
        self.assertEqual(record["risk"]["risk_level"], "CRITICAL")
        self.assertEqual(len(record["rollback_trajectory"]), 8)
        self.assertEqual(len(record["differences"]), 1)


if __name__ == "__main__":
    unittest.main()

