from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

import pandas as pd

from coastal_review.generator import generate_dataset
from coastal_review.invariance import compare_runs, make_chunked_input, make_column_permuted_input
from coastal_review.pipeline import run_pipeline
from coastal_review.storage import ReviewStore


class CoastalPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.data = cls.root / "data"
        generate_dataset(cls.data, segments=300, quarters=6, seed=11, holdout_ratio=0.25)
        cls.run_dir = cls.root / "run"
        cls.result = run_pipeline(cls.data, cls.run_dir, db_path=cls.root / "review.db", seed=11)
        cls.metrics = cls.result["metrics"]

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_required_artifacts_exist(self) -> None:
        expected = [
            "segment_predictions.csv",
            "model_probabilities.csv",
            "disagreement_list.csv",
            "attribution.csv",
            "feature_missing_by_quarter.csv",
            "segment_missing_ledger.csv",
            "category_distribution.csv",
            "segment_category_rarity_ledger.csv",
            "metrics.json",
            "resource.json",
            "summary.md",
        ]
        for name in expected:
            self.assertTrue((self.run_dir / name).exists(), name)
        self.assertTrue((self.root / "review.db").exists())

    def test_probabilities_are_normalized(self) -> None:
        predictions = pd.read_csv(self.run_dir / "segment_predictions.csv")
        fusion_columns = [c for c in predictions.columns if c.startswith("fusion_prob_")]
        self.assertEqual(len(fusion_columns), 4)
        sums = predictions[fusion_columns].sum(axis=1)
        self.assertTrue(((sums - 1.0).abs() < 1e-8).all())

    def test_disagreement_list_matches_model_labels(self) -> None:
        predictions = pd.read_csv(self.run_dir / "segment_predictions.csv")
        disagreements = pd.read_csv(self.run_dir / "disagreement_list.csv")
        holdout = predictions[predictions.in_holdout == True]  # noqa: E712
        raw = set()
        for _, row in holdout.iterrows():
            labels = {row["model_pred_hgb"], row["model_pred_logreg"], row["model_pred_rf"]}
            if len(labels) >= 2:
                raw.add(row["segment_id"])
        self.assertEqual(raw, set(disagreements["segment_id"]))
        self.assertLessEqual(len(disagreements) / len(holdout), 0.30 + 1e-12)
        if not disagreements.empty:
            ranks = disagreements["review_rank"].tolist()
            self.assertEqual(ranks, list(range(1, len(ranks) + 1)))

    def test_metric_thresholds_on_generated_regression_data(self) -> None:
        classification = self.metrics["classification"]
        self.assertGreaterEqual(classification["macro_f1"], 0.78)
        self.assertGreaterEqual(classification["erosion_recall"], 0.82)
        self.assertGreaterEqual(classification["stable_recall"], 0.65)
        self.assertTrue(self.metrics["checks"]["disagreement_omission_zero"])
        self.assertTrue(self.metrics["checks"]["disagreement_ratio_le_0_30"])
        self.assertTrue(self.metrics["checks"]["top_half_count_ratio_le_0_15"])

    def test_column_and_chunk_invariance(self) -> None:
        column_input = make_column_permuted_input(self.data, self.root / "columns", seed=11)
        column_run = self.root / "run-columns"
        run_pipeline(column_input, column_run, seed=11, write_db=False)
        column_comparison = compare_runs(self.run_dir, column_run)
        self.assertTrue(column_comparison["passed"], column_comparison)

        chunk_input = make_chunked_input(self.data, self.root / "chunks-4", 4, seed=11)
        chunk_run = self.root / "run-chunks"
        run_pipeline(chunk_input, chunk_run, seed=11, write_db=False)
        chunk_comparison = compare_runs(self.run_dir, chunk_run)
        self.assertTrue(chunk_comparison["passed"], chunk_comparison)

    def test_review_writeback_preserves_history(self) -> None:
        segment_id = str(pd.read_csv(self.run_dir / "segment_predictions.csv").iloc[0]["segment_id"])
        store = ReviewStore(self.root / "review.db")
        try:
            first = store.add_review(segment_id, "erosion", "侵蚀", "tester", "现场确认后退", run_id="test-run")
            second = store.add_review(segment_id, "stable", "稳定", "tester", "复核后修正", run_id="test-run-2")
            history = store.segment_history(segment_id)
            self.assertEqual(history["current_review"]["conclusion_code"], "stable")
            self.assertEqual(len(history["review_history"]), 2)
            self.assertLess(first, second)
        finally:
            store.close()


if __name__ == "__main__":
    unittest.main()
