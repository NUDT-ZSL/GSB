import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from germplasm_review.pipeline import run_pipeline


ROOT = Path(__file__).resolve().parents[1]


class EndToEndTests(unittest.TestCase):
    def test_pipeline_independent_metrics_e_hier_and_evidence(self):
        with tempfile.TemporaryDirectory() as directory:
            directory = Path(directory)
            database = directory / "review.sqlite3"
            report_path = directory / "report.json"
            predictions_path = directory / "validation_predictions.json"
            report = run_pipeline(
                ROOT / "data/historical_applications.json",
                ROOT / "data/pending_applications.json",
                ROOT / "data/seed_catalog.json",
                ROOT / "data/hierarchy_constraints.json",
                database,
                report_path,
                predictions_path,
                validation_ratio=0.25,
                seed=42,
            )
            self.assertEqual(report["status"], "ok")
            self.assertGreater(report["threshold_comparison"]["after"]["micro_f1"], 0.75)
            self.assertGreater(report["model"]["feature_dimension"], 0)
            self.assertEqual(report["model"]["training_samples"], 120)
            self.assertTrue(report["review_list"])

            texts = {item["application_id"]: item["text"] for item in report["predictions"]}
            for review in report["review_list"]:
                text = texts[review["application_id"]]
                for evidence in review["evidence"]:
                    self.assertEqual(text[evidence["start"] : evidence["end"]], evidence["text"])

            metrics_output = directory / "independent_metrics.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "scripts/evaluate_metrics.py"),
                    "--predictions",
                    str(predictions_path),
                    "--report",
                    str(report_path),
                    "--output",
                    str(metrics_output),
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(completed.returncode, 0, completed.stderr)
            independent = json.loads(metrics_output.read_text(encoding="utf-8"))
            self.assertEqual(independent["status"], "ok")
            self.assertTrue(independent["comparison_with_report"]["after"]["micro_f1_match"])

            invalid = run_pipeline(
                ROOT / "data/historical_applications.json",
                ROOT / "data/pending_applications.json",
                ROOT / "data/seed_catalog.json",
                ROOT / "data/hierarchy_invalid.json",
                directory / "invalid.sqlite3",
                directory / "invalid_report.json",
                directory / "invalid_predictions.json",
            )
            self.assertEqual(invalid["status"], "error")
            self.assertEqual(invalid["business_code"], "E_HIER")
            self.assertEqual(invalid["hierarchy_validation"]["first_violation"]["type"], "unknown_parent")
            self.assertFalse(invalid["hierarchy_correction_enabled"])
            self.assertTrue(all(not item["corrections"] for item in invalid["predictions"]))


if __name__ == "__main__":
    unittest.main()
