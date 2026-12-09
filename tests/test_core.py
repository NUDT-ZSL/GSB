"""Core unit and regression tests (stdlib unittest only)."""

from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path

import numpy as np
import pandas as pd

from groundwater_audit.archive import archive_result, conclusion_digest
from groundwater_audit.drift import detect_upward_change
from groundwater_audit.io import load_ledger
from groundwater_audit.kernel import estimate_ledger
from groundwater_audit.schema import canonicalize_frame, normalize_quarter
from groundwater_audit.stats import (
    beta_interval,
    exact_interval_performance,
    hypergeom_pmf_grid,
    regularized_beta,
    wilson_interval,
)
from groundwater_audit.validation import validate_estimate


ROOT = Path(__file__).resolve().parents[1]
EDGE = ROOT / "data" / "edge_cases.csv.gz"
MAIN = ROOT / "data" / "layered_ledger.csv.gz"


class StatsTests(unittest.TestCase):
    def test_beta_cdf_known_value(self) -> None:
        self.assertAlmostEqual(regularized_beta(0.5, 2.0, 3.0), 0.6875, places=12)

    def test_hypergeometric_expectation(self) -> None:
        y, probability = hypergeom_pmf_grid(1000, 10, 250)
        self.assertEqual(len(y), len(probability))
        self.assertAlmostEqual(float(probability.sum()), 1.0, places=12)
        self.assertAlmostEqual(float(np.sum(y * probability)), 2.5, places=10)

    def test_wilson_nonzero_width_for_zero_events(self) -> None:
        interval = wilson_interval(0.0, 5.0, 20.0)
        self.assertGreater(interval.width, 0.0)
        self.assertEqual(interval.low, 0.0)
        self.assertGreater(interval.high, 0.0)

    def test_extreme_audit_interval_is_not_degenerate(self) -> None:
        interval = beta_interval(0.0, 5.0, 1.0, 200.0)
        self.assertGreater(interval.width, 0.0)
        self.assertGreater(interval.variance, 0.0)

    def test_coverage_width_same_distribution(self) -> None:
        result = exact_interval_performance(
            2000,
            80,
            190,
            lambda y, n: wilson_interval(y, n, 2000),
            true_proportion=0.04,
        )
        self.assertLess(abs(result["design_bias_pp"]), 1.0e-9)
        self.assertGreater(result["average_width"], 0.0)
        self.assertTrue(0.0 <= result["coverage"] <= 1.0)


class SchemaTests(unittest.TestCase):
    def test_quarter_normalization(self) -> None:
        self.assertEqual(normalize_quarter("2026年第1季度"), "2026Q1")
        self.assertEqual(normalize_quarter("2026-03-31"), "2026Q1")
        self.assertEqual(normalize_quarter("2026Q2"), "2026Q2")

    def test_chinese_aliases_and_missing_metric(self) -> None:
        frame = pd.DataFrame(
            {
                "季度": ["2026Q1", "2026Q1"],
                "含水层": ["A", "A"],
                "监测井号": ["W1", "W2"],
                "层内井数": [10, 10],
                "抽样标记": [1, 1],
                "化验值": [None, 2.0],
                "阈值": [1.0, 1.0],
                "过标标记": [0, 1],
            }
        )
        canonical = canonicalize_frame(frame, source_sheet="test")
        self.assertEqual(set(canonical["stratum"]), {"A"})
        self.assertEqual(int(canonical["sampled"].sum()), 2)
        self.assertEqual(int(canonical["exceed"].sum()), 1)
        self.assertEqual(int(canonical["metric"].isna().sum()), 1)

    def test_aggregate_counts_do_not_collide_with_boolean_aliases(self) -> None:
        frame = pd.DataFrame(
            {
                "季度": ["2026Q1"],
                "含水层": ["A"],
                "层内井数": [1000],
                "抽样井数": [200],
                "过标井数": [8],
                "真实比例": [0.04],
                "全检井数": [1000],
            }
        )
        canonical = canonicalize_frame(frame, source_sheet="aggregate")
        self.assertEqual(float(canonical.iloc[0]["sample_count"]), 200.0)
        self.assertEqual(float(canonical.iloc[0]["exceed_count"]), 8.0)
        self.assertEqual(float(canonical.iloc[0]["reference_n"]), 1000.0)


class DriftTests(unittest.TestCase):
    def test_upward_step_is_localized(self) -> None:
        y = np.asarray([2, 3, 1, 2, 4, 2, 2, 3, 11, 10, 13, 15], dtype=float)
        n = np.asarray([250] * 12, dtype=float)
        result = detect_upward_change(y, n)
        self.assertTrue(result.detected)
        self.assertEqual(result.point_index, 8)
        self.assertEqual(result.method, "stratum_local")

    def test_downward_fluctuation_is_not_warned(self) -> None:
        y = np.asarray([5, 7, 6, 2, 3, 2, 2, 1, 3, 2, 3, 2], dtype=float)
        n = np.asarray([150] * 12, dtype=float)
        result = detect_upward_change(y, n)
        self.assertFalse(result.detected)


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if not EDGE.exists() or not MAIN.exists():
            raise unittest.SkipTest("generated fixtures are missing")
        cls.edge_ledger = load_ledger(EDGE)
        cls.edge_result = estimate_ledger(
            cls.edge_ledger, input_path=EDGE, validation_simulations=1000
        )
        cls.edge_result.pop("_ledger", None)
        validate_estimate(cls.edge_result, cls.edge_ledger, simulations=1000)

    def test_edge_cases_have_explicit_evidence_and_zero_width_guard(self) -> None:
        categories = {
            category
            for row in self.edge_result["strata"]
            for category in row["evidence_categories"]
        }
        self.assertIn("zero_events_nonconclusive", categories)
        self.assertIn("metric_missing_outcome_from_exceed_flag", categories)
        self.assertIn("single_well", categories)
        for row in self.edge_result["strata"]:
            self.assertGreater(row["interval_95"]["width"], 0.0)
            self.assertFalse(
                row["interval_95"]["low"] == 0.0
                and row["interval_95"]["width"] == 0.0
            )
        self.assertTrue(self.edge_result["validation"]["all_gates_pass"])

    def test_repeat_conclusion_digest_is_stable(self) -> None:
        second_ledger = load_ledger(EDGE)
        second = estimate_ledger(
            second_ledger, input_path=EDGE, validation_simulations=1000
        )
        second.pop("_ledger", None)
        validate_estimate(second, second_ledger, simulations=1000)
        self.assertEqual(conclusion_digest(self.edge_result), conclusion_digest(second))

    def test_archive_recognizes_repeat_and_preserves_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            first = archive_result(self.edge_result, temporary)
            self.assertFalse(first["prior_run_found"])
            second = archive_result(self.edge_result, temporary)
            self.assertTrue(second["prior_run_found"])
            self.assertTrue(second["conclusion_consistent_with_prior"])

            conflicting = copy.deepcopy(self.edge_result)
            conflicting["recommendation"]["publish_alert"] = True
            third = archive_result(conflicting, temporary)
            self.assertTrue(third["prior_run_found"])
            self.assertFalse(third["conclusion_consistent_with_prior"])
            payload = json.loads(Path(third["archive_file"]).read_text(encoding="utf-8"))
            self.assertGreaterEqual(len(payload["records"]), 2)


if __name__ == "__main__":
    unittest.main()
