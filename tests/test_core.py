from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from ship_inspector.calibration import fit_temperature, reliability_curve
from ship_inspector.cli import main
from ship_inspector.pipeline import run_all, stage_history, stage_persist


class CoreAlgorithmTests(unittest.TestCase):
    def test_temperature_requires_enough_samples(self) -> None:
        result = fit_temperature([0.8, 0.9, 0.7], [1, 0, 1], min_samples=5)
        self.assertEqual(result["status"], "fallback")
        self.assertEqual(result["temperature"], 1.0)
        self.assertEqual(result["reason_code"], "insufficient_samples")

    def test_temperature_rejects_identical_scores(self) -> None:
        result = fit_temperature(
            [0.75] * 8,
            [1, 0, 1, 0, 1, 0, 1, 0],
            min_samples=5,
        )
        self.assertEqual(result["status"], "fallback")
        self.assertEqual(result["reason_code"], "identical_scores")
        self.assertGreater(result["temperature"], 0.0)

    def test_temperature_can_reduce_overconfidence(self) -> None:
        confidences = [0.91, 0.88, 0.93, 0.87, 0.90, 0.92, 0.89, 0.94]
        labels = [1, 0, 1, 0, 0, 1, 0, 1]
        result = fit_temperature(confidences, labels, min_samples=5)
        self.assertEqual(result["status"], "calibrated")
        self.assertGreater(result["temperature"], 1.0)
        self.assertLess(result["nll"], 1.0)

    def test_reliability_ece_is_weighted(self) -> None:
        curve = reliability_curve([0.1, 0.2, 0.8, 0.9], [0, 1, 1, 1], 10)
        self.assertGreaterEqual(curve["ece"], 0.0)
        self.assertEqual(curve["sample_count"], 4)


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.root = Path(cls.tempdir.name)
        cls.result = run_all(
            cls.root / "synth",
            cls.root / "calib",
            cls.root / "report",
            cls.root / "db",
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tempdir.cleanup()

    def test_split_has_no_overlap(self) -> None:
        split = json.loads((self.root / "calib" / "split.json").read_text())
        self.assertEqual(split["overlap"], [])
        self.assertFalse(
            set(split["calibration_image_ids"]) & set(split["test_image_ids"])
        )
        self.assertTrue(split["calibration_image_ids"])
        self.assertTrue(split["test_image_ids"])

    def test_candidates_are_grouped_with_features(self) -> None:
        candidates = json.loads(
            (self.root / "calib" / "candidates_test.json").read_text()
        )
        self.assertIn("grouped_by_class", candidates)
        for class_name, items in candidates["grouped_by_class"].items():
            self.assertEqual(
                len(items),
                sum(
                    1
                    for candidate in candidates["candidates"]
                    if candidate["class"] == class_name
                ),
            )
        for candidate in candidates["candidates"]:
            for key in (
                "color_offset",
                "texture_roughness",
                "compactness",
            ):
                self.assertIn(key, candidate["features"])

    def test_held_out_metrics_improve(self) -> None:
        evaluation = json.loads(
            (self.root / "report" / "evaluation.json").read_text()
        )
        self.assertEqual(evaluation["split_overlap"], [])
        self.assertLess(
            evaluation["reliability"]["overall"]["after"]["ece"],
            evaluation["reliability"]["overall"]["before"]["ece"],
        )
        self.assertGreater(
            evaluation["localization"]["mean_iou_after"],
            evaluation["localization"]["mean_iou_before"],
        )
        self.assertGreater(evaluation["review"]["review_count"], 0)
        self.assertGreater(evaluation["review"]["true_defect_ratio"], 0.0)

    def test_review_queue_is_sorted_and_has_reasons(self) -> None:
        review = json.loads(
            (self.root / "report" / "review_queue.json").read_text()
        )
        confidence_values = [
            item["calibrated_confidence"] for item in review["items"]
        ]
        self.assertEqual(confidence_values, sorted(confidence_values))
        for item in review["items"]:
            self.assertTrue(item["trigger_codes"])
            self.assertTrue(item["trigger_reasons"])
            self.assertEqual(len(item["bbox_corrected"]), 4)

    def test_sqlite_reuses_then_force_creates_history(self) -> None:
        second = stage_persist(
            self.root / "synth",
            self.root / "calib",
            self.root / "report",
            self.root / "db",
        )
        self.assertEqual(second["reused_count"], second["snapshot_count"])
        self.assertTrue(all(item["reused"] for item in second["snapshots"]))
        self.assertTrue(all(item["read_back"] for item in second["snapshots"]))

        replaced = stage_persist(
            self.root / "synth",
            self.root / "calib",
            self.root / "report",
            self.root / "db",
            force_new=True,
        )
        self.assertEqual(replaced["new_count"], replaced["snapshot_count"])
        self.assertTrue(
            all(item["previous_snapshot_id"] is not None for item in replaced["snapshots"])
        )
        history = stage_history(self.root / "db")
        self.assertEqual(history["snapshot_count"], replaced["snapshot_count"] * 2)
        current = [item for item in history["snapshots"] if item["is_current"]]
        self.assertEqual(len(current), replaced["snapshot_count"])

    def test_missing_stage_input_returns_business_error(self) -> None:
        code = main(
            [
                "calibrate",
                "--synth-dir",
                str(self.root / "missing-synth"),
                "--calib-dir",
                str(self.root / "missing-calib"),
            ]
        )
        self.assertNotEqual(code, 0)


if __name__ == "__main__":
    unittest.main()
