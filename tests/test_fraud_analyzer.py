from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from fraud_detection.pipeline import analyze, prepare_inputs


class FraudAnalyzerIntegrationTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp_dir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp_dir.name)
        cls.input_dir = cls.root / "data"
        cls.output_dir = cls.root / "output"
        prepare_inputs(cls.input_dir, 20261130)
        cls.report, cls.exit_code = analyze(cls.input_dir, cls.output_dir)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp_dir.cleanup()

    def test_partial_success_and_error_ledger(self) -> None:
        self.assertEqual(self.exit_code, 2)
        self.assertEqual(self.report["run"]["status"], "partial_success")
        categories = self.report["errors"]["by_category"]
        self.assertIn("relation_unknown_participant", categories)
        self.assertIn("invalid_relation_amount", categories)
        self.assertIn("invalid_relation_date", categories)
        self.assertIn("label_unknown_case", categories)
        self.assertEqual(
            self.report["errors"]["count"], sum(categories.values())
        )
        self.assertEqual(
            self.report["case_accounting"]["analyzed_case_count"], 60
        )
        self.assertEqual(
            self.report["case_accounting"]["skipped_case_rows"], 0
        )

    def test_entity_and_relation_deduplication(self) -> None:
        dedup = self.report["graph"]["dedup"]
        self.assertEqual(dedup["participants_merged_away"], 2)
        self.assertGreaterEqual(dedup["relations_merged_away"], 1)
        merged_relation_sources = dedup["merged_relation_groups"][0][
            "preserved_relation_sources"
        ]
        self.assertGreaterEqual(len(merged_relation_sources), 2)
        node_counts = self.report["graph"]["node_counts_by_type"]
        self.assertEqual(node_counts["case"], 60)
        self.assertGreater(self.report["graph"]["node_count"], 60)
        self.assertEqual(
            self.report["graph"]["edge_count"],
            2 * self.report["graph"]["undirected_relation_edge_count"],
        )

    def test_propagation_converges(self) -> None:
        propagation = self.report["propagation"]
        self.assertTrue(propagation["converged"])
        self.assertIsNone(propagation["warning"])
        self.assertEqual(
            propagation["convergence_rounds"], len(propagation["residuals"])
        )
        self.assertLess(propagation["residuals"][-1], 1e-10)

    def test_explanations_reconcile(self) -> None:
        self.assertEqual(len(self.report["case_explanations"]), 60)
        for explanation in self.report["case_explanations"]:
            decomposition = explanation["score_decomposition"]
            self.assertTrue(decomposition["within_tolerance"], explanation["case_id"])
            self.assertLessEqual(
                decomposition["absolute_difference"],
                decomposition["tolerance"],
                explanation["case_id"],
            )
            self.assertAlmostEqual(
                decomposition["path_contributions_sum"],
                decomposition["final_risk_score"],
                delta=decomposition["tolerance"],
            )

    def test_gangs_and_metrics(self) -> None:
        groups = self.report["gangs"]["groups"]
        self.assertGreaterEqual(len(groups), 3)
        self.assertTrue(all(group["member_count"] >= 2 for group in groups))
        self.assertTrue(
            all(group["core_participants"] for group in groups)
        )
        metrics = {
            row["metric"]: row
            for row in self.report["evaluation"]["comparison_table"]
        }
        self.assertGreaterEqual(
            metrics["Precision@10"]["propagation"],
            metrics["Precision@10"]["baseline"],
        )
        self.assertGreaterEqual(
            metrics["Precision@20"]["propagation"],
            metrics["Precision@20"]["baseline"],
        )
        self.assertEqual(metrics["GangRecall"]["propagation"], 1.0)
        self.assertFalse(self.report["evaluation"]["fallback_applied"])

    def test_repeat_runs_are_byte_identical(self) -> None:
        first = {
            path.name: path.read_bytes()
            for path in self.output_dir.glob("*.json")
        }
        _, second_exit = analyze(self.input_dir, self.output_dir)
        self.assertEqual(second_exit, 2)
        second = {
            path.name: path.read_bytes()
            for path in self.output_dir.glob("*.json")
        }
        self.assertEqual(first, second)

    def test_ranking_scores_have_fixed_display_precision(self) -> None:
        items = self.report["suspect_ranking"]
        self.assertTrue(items)
        for item in items:
            self.assertRegex(item["score_display"], r"^\d+\.\d{6}$")
            self.assertRegex(item["rule_score"].__str__(), r"^\d+(\.\d+)?$")
        self.assertEqual([item["rank"] for item in items], list(range(1, 61)))


if __name__ == "__main__":
    unittest.main()
