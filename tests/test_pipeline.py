from __future__ import annotations

import csv
import json
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import numpy as np

from water_meter.config import AnalysisConfig
from water_meter.dataset import Dataset
from water_meter.errors import E_INVALID_PROBABILITY, E_MISSING_CHARACTER, OK
from water_meter.features import extract_feature_records, save_feature_table
from water_meter.generator import generate_dataset
from water_meter.gp import SharedKernelGPClassifier, validate_probability_vector
from water_meter.pipeline import analyze_dataset
from water_meter.regression import WaterUsageGP
from water_meter.store import ResultStore


class PipelineAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory()
        cls.root = Path(cls.temp.name)
        cls.data_dir = cls.root / "data"
        cls.results_dir = cls.root / "results"
        cls.metadata = generate_dataset(
            cls.data_dir, seed=2026, meter_count=8
        )
        cls.dataset = Dataset.load(cls.data_dir)
        cls.features, cls.feature_rows = extract_feature_records(cls.dataset)
        cls.run_one = analyze_dataset(
            cls.data_dir,
            results_dir=cls.results_dir,
            config=AnalysisConfig(seed=2026),
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_generator_and_feature_table_are_deterministic(self) -> None:
        second = self.root / "data_second"
        metadata = generate_dataset(second, seed=2026, meter_count=8)
        self.assertEqual(self.metadata["dataset_id"], metadata["dataset_id"])
        dataset = Dataset.load(second)
        for meter_id in dataset.meter_ids:
            np.testing.assert_allclose(
                dataset.usage[meter_id], self.dataset.usage[meter_id], rtol=0.0
            )
        self.assertEqual(
            dataset.ground_truth["character_labels"],
            self.dataset.ground_truth["character_labels"],
        )
        self.assertEqual(self.features.shape[0], len(self.feature_rows))
        self.assertTrue(np.all(np.isfinite(self.features)))
        meter_rows = [row for row in self.feature_rows if row["split"] == "inference"]
        self.assertEqual(len(meter_rows), 8 * 5)
        self.assertTrue(all(row["meter_id"].startswith("MTR-") for row in meter_rows))
        output = save_feature_table(
            self.root / "features.csv", self.features, self.feature_rows
        )
        with output.open(encoding="utf-8", newline="") as handle:
            header = next(csv.reader(handle))
        self.assertIn("meter_id", header)
        self.assertIn("position", header)
        self.assertIn("hog_000", header)

    def test_character_probabilities_and_readout_interval(self) -> None:
        truth = self.dataset.ground_truth["character_labels"]
        correct = 0
        total = 0
        for meter in self.run_one.report["meters"]:
            self.assertEqual(len(meter["characters"]), meter["n_digits"])
            probabilities = []
            for position, character in enumerate(meter["characters"]):
                vector = [
                    character["probabilities"][str(digit)] for digit in range(10)
                ]
                valid, reason = validate_probability_vector(vector)
                self.assertTrue(valid, reason)
                self.assertGreaterEqual(
                    character["credible_interval"]["mass"],
                    self.run_one.report["config"]["confidence_mass"] - 1.0e-12,
                )
                self.assertTrue(np.isfinite(character["entropy"]))
                correct += int(
                    character["predicted_class"]
                    == int(truth[meter["meter_id"]][position])
                )
                total += 1
                probabilities.append(vector)
            truth_reading = int(truth[meter["meter_id"]])
            self.assertLessEqual(
                meter["readout"]["interval_lower"], truth_reading
            )
            self.assertGreaterEqual(
                meter["readout"]["interval_upper"], truth_reading
            )
        self.assertGreaterEqual(correct / total, 0.90)

    def test_anomaly_recall_and_interval_lift(self) -> None:
        evaluation = self.run_one.report["evaluation"]
        self.assertTrue(evaluation["available"])
        self.assertGreaterEqual(evaluation["leak_recall"], 1.0)
        self.assertGreaterEqual(evaluation["fault_recall"], 1.0)
        self.assertGreaterEqual(evaluation["reading_interval_coverage"], 0.90)
        self.assertGreater(
            evaluation["leak_interval_outside_ratio_mean"],
            evaluation["normal_interval_outside_ratio_mean"] + 0.20,
        )
        self.assertEqual(self.run_one.report["errors"], [])

    def test_usage_model_updates_when_series_grows(self) -> None:
        values = self.dataset.usage["MTR-0001"]
        time = np.arange(values.size, dtype=np.float64)
        short = WaterUsageGP().fit(time[:240], values[:240])
        longer = WaterUsageGP().fit(time[:300], values[:300])
        self.assertNotEqual(
            short.metadata()["marginal_log_likelihood"],
            longer.metadata()["marginal_log_likelihood"],
        )
        short_prediction = short.predict(np.asarray([500.0]))
        longer_prediction = longer.predict(np.asarray([500.0]))
        self.assertNotEqual(
            float(short_prediction["std"][0]),
            float(longer_prediction["std"][0]),
        )

    def test_rerun_is_identical_and_store_can_be_read(self) -> None:
        first_report = json.loads(
            self.run_one.report_path.read_text(encoding="utf-8")
        )
        generate_dataset(self.data_dir, seed=2026, meter_count=8)
        rerun = analyze_dataset(
            self.data_dir,
            results_dir=self.results_dir,
            config=AnalysisConfig(seed=2026),
        )
        self.assertEqual(rerun.batch_id, self.run_one.batch_id)
        self.assertEqual(rerun.report, first_report)
        self.assertEqual(rerun.comparison["status"], "identical_rerun")
        meter_id = rerun.report["meters"][0]["meter_id"]
        history = ResultStore(self.results_dir).history(meter_id)
        self.assertEqual(history["error_code"], OK)
        self.assertGreaterEqual(len(history["records"]), 2)
        for record in history["records"]:
            self.assertTrue(record["valid"])
            for character in record["characters"]:
                vector = [
                    character["probabilities"][str(digit)] for digit in range(10)
                ]
                valid, reason = validate_probability_vector(vector)
                self.assertTrue(valid, reason)

    def test_append_preserves_common_meter_scores_and_reports_rank_changes(self) -> None:
        generate_dataset(self.data_dir, seed=2026, meter_count=10)
        appended = analyze_dataset(
            self.data_dir,
            results_dir=self.results_dir,
            config=AnalysisConfig(seed=2026),
        )
        comparison = appended.comparison
        self.assertEqual(comparison["status"], "compared")
        self.assertEqual(comparison["common_meters"], 8)
        self.assertEqual(len(comparison["added_meters"]), 2)
        self.assertEqual(comparison["changed_scores"], {})
        self.assertTrue(comparison["existing_scores_unchanged"])
        common_ids = {
            meter["meter_id"] for meter in self.run_one.report["meters"]
        }
        original = {
            meter["meter_id"]: meter for meter in self.run_one.report["meters"]
        }
        current = {
            meter["meter_id"]: meter for meter in appended.report["meters"]
        }
        for meter_id in common_ids:
            self.assertAlmostEqual(
                original[meter_id]["anomaly_score"],
                current[meter_id]["anomaly_score"],
                places=12,
            )
            self.assertAlmostEqual(
                original[meter_id]["meter_credibility"],
                current[meter_id]["meter_credibility"],
                places=12,
            )


class ErrorHandlingTest(unittest.TestCase):
    def test_missing_character_is_skipped_with_error_code(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            generate_dataset(data_dir, seed=2026, meter_count=4)
            annotation_path = data_dir / "annotations.json"
            annotations = json.loads(annotation_path.read_text(encoding="utf-8"))
            removed = False
            kept = []
            for record in annotations["records"]:
                if (
                    not removed
                    and record["split"] == "inference"
                    and record["meter_id"] == "MTR-0001"
                ):
                    removed = True
                    continue
                kept.append(record)
            annotations["records"] = kept
            annotation_path.write_text(
                json.dumps(annotations, ensure_ascii=False, sort_keys=True) + "\n",
                encoding="utf-8",
            )
            run = analyze_dataset(
                data_dir,
                results_dir=root / "results",
                config=AnalysisConfig(seed=2026),
            )
            self.assertEqual(len(run.report["errors"]), 1)
            self.assertEqual(
                run.report["errors"][0]["error_code"], E_MISSING_CHARACTER
            )
            self.assertEqual(run.report["errors"][0]["meter_id"], "MTR-0001")
            self.assertGreaterEqual(len(run.report["meters"]), 1)

    def test_invalid_probability_is_skipped_and_batch_continues(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data_dir = root / "data"
            generate_dataset(data_dir, seed=2026, meter_count=3)
            original = SharedKernelGPClassifier.predict_proba
            call_count = {"value": 0}

            def flaky_predict(
                classifier: SharedKernelGPClassifier, features: np.ndarray
            ) -> np.ndarray:
                probability = original(classifier, features)
                call_count["value"] += 1
                if call_count["value"] == 1:
                    probability[0, 0] += 0.25
                return probability

            with mock.patch.object(
                SharedKernelGPClassifier, "predict_proba", flaky_predict
            ):
                run = analyze_dataset(
                    data_dir,
                    results_dir=root / "results",
                    config=AnalysisConfig(seed=2026),
                )
            self.assertEqual(len(run.report["errors"]), 1)
            self.assertEqual(
                run.report["errors"][0]["error_code"], E_INVALID_PROBABILITY
            )
            self.assertEqual(run.report["errors"][0]["meter_id"], "MTR-0001")
            self.assertEqual(
                {meter["meter_id"] for meter in run.report["meters"]},
                {"MTR-0002", "MTR-0003"},
            )

    def test_invalid_history_probability_is_flagged(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            store = ResultStore(temp)
            record = {
                "run_index": 1,
                "batch_id": "b1",
                "dataset_id": "d1",
                "meter_id": "MTR-9999",
                "review_rank": 1,
                "status": "normal",
                "status_label": "正常",
                "error_code": OK,
                "valid": True,
                "reading": {
                    "expected": 1.0,
                    "interval_lower": 0,
                    "interval_upper": 2,
                    "mode": 1,
                },
                "meter_credibility": 1.0,
                "anomaly_score": 0.0,
                "outside_ratio": 0.0,
                "characters": [
                    {
                        "position": 0,
                        "probabilities": {"0": 0.7},
                        "predicted_class": 0,
                        "low_confidence": False,
                    }
                ],
            }
            store.store_path.write_text(
                json.dumps(record, separators=(",", ":")) + "\n",
                encoding="utf-8",
            )
            history = store.history("MTR-9999")
            self.assertEqual(len(history["records"]), 1)
            self.assertEqual(history["error_code"], E_INVALID_PROBABILITY)
            self.assertFalse(history["records"][0]["valid"])
            self.assertEqual(
                history["records"][0]["error_code"], E_INVALID_PROBABILITY
            )


if __name__ == "__main__":
    unittest.main()
