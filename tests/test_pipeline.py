from __future__ import annotations

import unittest

from donation_preflight.constants import CATEGORY_ORDER
from donation_preflight.generator import (
    adjusted_strategy,
    baseline_strategy,
    generate_sample,
)
from donation_preflight.pipeline import canonical_json_bytes, run_pipeline


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.result = run_pipeline(
            generate_sample(), baseline_strategy(), adjusted_strategy()
        )

    def test_same_input_is_byte_identical(self) -> None:
        first = canonical_json_bytes(
            run_pipeline(generate_sample(), baseline_strategy(), adjusted_strategy())
        )
        second = canonical_json_bytes(self.result)
        self.assertEqual(first, second)

    def test_five_category_ledgers_are_conserved(self) -> None:
        for report_name in ("baseline_report", "adjusted_full_report"):
            report = self.result[report_name]
            summary = report["summary"]
            counts = summary["category_counts"]
            self.assertEqual(set(counts), set(CATEGORY_ORDER))
            self.assertEqual(sum(counts.values()), summary["total_requests"])
            self.assertTrue(summary["ledger_reconciliation"]["conserved"])
            self.assertEqual(
                summary["ledger_reconciliation"]["deviation_request_ids"], []
            )

    def test_incremental_reuses_unaffected_and_matches_full(self) -> None:
        incremental = self.result["incremental_comparison"]
        self.assertEqual(incremental["affected_request_count"], 20)
        self.assertEqual(incremental["recomputed_request_count"], 20)
        self.assertEqual(incremental["full_recomputed_count"], 36)
        self.assertEqual(incremental["reused_request_count"], 16)
        self.assertEqual(incremental["differences"], [])
        self.assertEqual(incremental["unaffected_request_changes"], [])
        self.assertTrue(incremental["consistent"])
        self.assertTrue(
            set(incremental["changed_request_ids"]).issubset(
                set(incremental["affected_request_ids"])
            )
        )

    def test_summary_contains_affected_request_count(self) -> None:
        summary = self.result["run_summary"]
        self.assertEqual(summary["affected_request_count"], 20)
        self.assertEqual(summary["incremental_recomputed_count"], 20)

    def test_all_failover_records_are_auditable(self) -> None:
        records = self.result["baseline_report"]["failover_records"]
        self.assertTrue(records)
        for record in records:
            self.assertIn("original_selected_encoding", record)
            self.assertIn("new_selected_encoding", record)
            self.assertIn("encodings_match", record)
            self.assertIn("event_ids", record)


if __name__ == "__main__":
    unittest.main()
