from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from dental_morph.common import read_json, write_json
from dental_morph.pipeline import run_pipeline
from dental_morph.synthetic import generate_sample


class AcceptanceTests(unittest.TestCase):
    def test_seed_generation_is_byte_identical(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            first_root = root / "first"
            second_root = root / "second"
            generate_sample(first_root, seed=42, batch_id="same", verbose=False)
            generate_sample(second_root, seed=42, batch_id="same", verbose=False)
            first_files = sorted(
                path.relative_to(first_root / "same")
                for path in (first_root / "same").rglob("*")
                if path.is_file()
            )
            second_files = sorted(
                path.relative_to(second_root / "same")
                for path in (second_root / "same").rglob("*")
                if path.is_file()
            )
            self.assertEqual(first_files, second_files)
            for relative_path in first_files:
                self.assertEqual(
                    (first_root / "same" / relative_path).read_bytes(),
                    (second_root / "same" / relative_path).read_bytes(),
                    str(relative_path),
                )

    def test_pipeline_recommendations_and_rerun_identity(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            generate_sample(root / "samples", seed=42, batch_id="seed_42", verbose=False)
            first = run_pipeline(
                root / "samples" / "seed_42",
                root / "analysis",
                root / "analysis.sqlite3",
                verbose=False,
            )
            first_snapshot = read_json(Path(first["output_dir"]) / "readback_snapshot.json")
            second = run_pipeline(
                root / "samples" / "seed_42",
                root / "analysis",
                root / "analysis.sqlite3",
                verbose=False,
            )
            second_snapshot = read_json(Path(second["output_dir"]) / "readback_snapshot.json")
            self.assertEqual(first_snapshot, second_snapshot)
            self.assertEqual(second["rerun_comparison"]["status"], "same_input_field_identical")
            self.assertEqual(
                set(second["category_lists"]),
                {"auto_complete", "manual_inpaint", "remold_required"},
            )
            all_site_ids = sum(
                [site_ids for site_ids in second["category_lists"].values()],
                [],
            )
            self.assertEqual(len(all_site_ids), len(set(all_site_ids)))

    def test_calibration_dimension_mismatch_returns_e_view(self) -> None:
        with tempfile.TemporaryDirectory() as temporary_directory:
            root = Path(temporary_directory)
            generate_sample(root / "samples", seed=42, batch_id="seed_42", verbose=False)
            calibration_path = root / "samples" / "seed_42" / "calibration" / "view_03.json"
            calibration = read_json(calibration_path)
            calibration["image_width"] = int(calibration["image_width"]) + 1
            write_json(calibration_path, calibration)
            analysis = run_pipeline(
                root / "samples" / "seed_42",
                root / "analysis",
                root / "analysis.sqlite3",
                verbose=False,
            )
            errors = [error for error in analysis["view_errors"] if error["view_id"] == "V03"]
            self.assertEqual(len(errors), 1)
            self.assertEqual(errors[0]["code"], "E_VIEW")


if __name__ == "__main__":
    unittest.main()
