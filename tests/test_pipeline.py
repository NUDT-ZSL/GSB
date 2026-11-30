from __future__ import annotations

import unittest
from pathlib import Path

from hotel_capacity.config import load_config
from hotel_capacity.pipeline import run_pipeline
from hotel_capacity.reporting import sanitize


ROOT = Path(__file__).resolve().parents[1]


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.config = load_config(ROOT / "config" / "capacity.json")
        cls.ledger = run_pipeline(
            str(ROOT / "samples" / "requests.jsonl"),
            str(ROOT / "samples" / "shifts.json"),
            cls.config,
        )

    def test_reference_implementation_matches(self) -> None:
        self.assertTrue(self.ledger["reference_validation"]["passed"])
        comparison = self.ledger["reference_validation"][
            "baseline_wait_comparison"
        ]
        self.assertEqual(comparison["request_comparison"]["difference_count"], 0)

    def test_minimum_staffing_is_found(self) -> None:
        staffing = self.ledger["minimum_staffing"]
        self.assertEqual(staffing["status"], "feasible")
        self.assertEqual(staffing["minimum_total_additions"], 2)
        self.assertTrue(staffing["optimal_within_model"])

    def test_sensitivity_baseline_reuses_main_result(self) -> None:
        for category, rows in self.ledger["sensitivity"]["curves"].items():
            baseline_rows = [
                row for row in rows if row["rate_multiplier"] == 1.0
            ]
            self.assertEqual(len(baseline_rows), 1)
            row = baseline_rows[0]
            self.assertTrue(row["matches_main_result"])
            self.assertEqual(
                row["required_additional_seats"],
                self.ledger["minimum_staffing"]["minimum_total_additions"],
            )

    def test_rerun_is_structurally_identical(self) -> None:
        second = run_pipeline(
            str(ROOT / "samples" / "requests.jsonl"),
            str(ROOT / "samples" / "shifts.json"),
            load_config(ROOT / "config" / "capacity.json"),
        )
        self.assertEqual(
            sanitize(self.ledger),
            sanitize(second),
        )
        self.assertEqual(
            self.ledger["run_fingerprint"],
            second["run_fingerprint"],
        )

    def test_analytic_not_applicable_when_test_fails(self) -> None:
        names = {
            item["category"] for item in self.ledger["analytic"]["not_applicable"]
        }
        self.assertIn("maintenance", names)
        self.assertIn("delivery", self.ledger["analytic"]["categories"])
        self.assertIn("cleaning", self.ledger["analytic"]["categories"])


if __name__ == "__main__":
    unittest.main()
