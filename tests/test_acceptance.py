"""Acceptance and edge-case tests."""

from __future__ import annotations

import unittest
from pathlib import Path

import numpy as np

from action_eval.acceptance import load_truth, run_acceptance
from action_eval.bootstrap import make_resample_indices
from action_eval.config import load_config
from action_eval.evaluation import run_evaluation
from action_eval.metrics import query_metrics
from action_eval.reference import reference_query_metrics


ROOT = Path(__file__).resolve().parents[1]


class MetricTests(unittest.TestCase):
    def test_duplicate_short_ranking_and_missing_relevance(self):
        labels = {"a": 3.0, "b": 1.0, "c": 2.0}
        ranked = ["x", "a", "a", "b"]
        primary = query_metrics(ranked, labels, cutoff=10, relevance_threshold=1.0, gain_mode="exponential")
        reference = reference_query_metrics(
            ranked, labels, cutoff=10, relevance_threshold=1.0, gain_mode="exponential"
        )
        self.assertEqual(primary["duplicate_count"], 1)
        self.assertEqual(primary["effective_length"], 3)
        self.assertEqual(primary["missing_relevance_count"], 1)
        self.assertAlmostEqual(primary["ndcg"], reference["ndcg"], places=12)
        self.assertAlmostEqual(primary["map"], reference["map"], places=12)

    def test_truncation_below_cutoff_and_missing_grade_defaults_to_zero(self):
        labels = {"a": 2.0, "b": 1.0}
        primary = query_metrics(["a", "unknown"], labels, cutoff=5, relevance_threshold=1.0, gain_mode="linear")
        reference = reference_query_metrics(
            ["a", "unknown"], labels, cutoff=5, relevance_threshold=1.0, gain_mode="linear"
        )
        self.assertAlmostEqual(primary["ndcg"], reference["ndcg"], places=12)
        self.assertAlmostEqual(primary["map"], reference["map"], places=12)


class DeterminismTests(unittest.TestCase):
    def test_layer_indices_are_independent_of_global_numpy_state(self):
        np.random.seed(123)
        first = make_resample_indices(7, "layer-a", 9, 30)
        np.random.seed(999)
        second = make_resample_indices(7, "layer-a", 9, 30)
        third = make_resample_indices(7, "layer-b", 9, 30)
        self.assertTrue(np.array_equal(first, second))
        self.assertFalse(np.array_equal(first, third))


class EndToEndAcceptanceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.config = load_config(ROOT / "config.json")
        cls.first = run_evaluation(cls.config)
        cls.second = run_evaluation(cls.config)
        cls.truth = load_truth(cls.config)

    def test_reference_metrics_and_rerun(self):
        self.assertEqual(self.first["report"]["metric_self_check"]["mismatch_count"], 0)
        self.assertEqual(self.first["report"], self.second["report"])

    def test_embedded_pairs(self):
        acceptance = run_acceptance(
            self.config, self.first, self.second, self.truth
        )
        self.assertEqual(acceptance["status"], "pass")
        self.assertEqual(acceptance["failed_checks"], [])

    def test_metric_tolerance_mismatch_returns_e_metric(self):
        config = dict(self.config)
        config["reference_tolerance"] = 0.0
        result = run_evaluation(config)
        self.assertEqual(result["report"]["status"], "E_METRIC")
        self.assertEqual(result["report"]["error_code"], "E_METRIC")
        self.assertGreater(result["report"]["metric_self_check"]["mismatch_count"], 0)


if __name__ == "__main__":
    unittest.main()
