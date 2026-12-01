from __future__ import annotations

import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from sft_quant.errors import ReportValidationError
from sft_quant.pipeline import run_pipeline
from sft_quant.reporting import validate_output_directory


PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _hashes(directory: Path) -> dict[str, str]:
    return {
        path.name: hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(directory.glob("*.json"))
    }


class EndToEndTests(unittest.TestCase):
    def test_reference_and_compressed_runs_are_field_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            first = root / "first"
            second = root / "second"
            common = {
                "config_path": PROJECT_ROOT / "config" / "experiment.json",
                "train_dir": PROJECT_ROOT / "data" / "samples" / "train",
                "validation_dir": PROJECT_ROOT
                / "data"
                / "samples"
                / "validation",
            }
            result = run_pipeline(output_dir=first, **common)
            run_pipeline(output_dir=second, **common)
            self.assertEqual(_hashes(first), _hashes(second))
            self.assertEqual(
                result.report["summary"]["recommended_level_id"], "q8_b8"
            )
            self.assertTrue(
                result.report["summary"]["loss_curve_within_tolerance"]
            )
            self.assertEqual(
                result.sample_validation["code"], "E_SAMPLE"
            )
            self.assertEqual(
                len(result.sample_validation["rejected"]), 3
            )
            manifest = json.loads(
                (first / "run_manifest.json").read_text(encoding="utf-8")
            )
            reference = json.loads(
                (first / "reference_training.json").read_text(encoding="utf-8")
            )
            self.assertTrue(manifest["shared_initialization"])
            self.assertEqual(
                len(reference["updates"]),
                result.report["summary"]["training_rounds"]
                * manifest["model_layout"]["num_layers"],
            )
            recommendation = json.loads(
                (first / "recommendation.json").read_text(encoding="utf-8")
            )
            ledger = json.loads(
                (first / "error_ledger.json").read_text(encoding="utf-8")
            )
            selected = recommendation["recommended_level"]["level_id"]
            selected_rows = [
                row for row in ledger["rows"] if row["level_id"] == selected
            ]
            self.assertTrue(selected_rows)
            self.assertTrue(
                all(
                    {
                        "level_id",
                        "layer_id",
                        "round",
                        "error_norm",
                        "reference_norm",
                    }
                    <= set(row)
                    for row in selected_rows
                )
            )
            self.assertEqual(
                validate_output_directory(first)["code"], "OK"
            )

    def test_missing_report_field_emits_e_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            result = run_pipeline(
                config_path=PROJECT_ROOT / "config" / "experiment.json",
                output_dir=root,
                train_dir=PROJECT_ROOT / "data" / "samples" / "train",
                validation_dir=PROJECT_ROOT
                / "data"
                / "samples"
                / "validation",
            )
            report_path = root / "report.json"
            report = json.loads(report_path.read_text(encoding="utf-8"))
            report.pop("checks")
            report_path.write_text(
                json.dumps(report, ensure_ascii=False, indent=2) + "\n",
                encoding="utf-8",
            )
            with self.assertRaises(ReportValidationError) as caught:
                validate_output_directory(root)
            self.assertEqual(caught.exception.code, "E_REPORT")
            error_payload = json.loads(
                (root / "errors.json").read_text(encoding="utf-8")
            )
            self.assertEqual(error_payload["code"], "E_REPORT")


if __name__ == "__main__":
    unittest.main()
