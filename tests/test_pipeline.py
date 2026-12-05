from __future__ import annotations

import csv
import tempfile
import unittest
from pathlib import Path

import numpy as np

from pavement_pipeline import (
    PipelineConfig,
    SampleError,
    generate_sample,
    load_sample,
    run_pipeline,
    save_sample,
)
from pavement_pipeline.pipeline import process_sample
from pavement_pipeline.sample import validate_sample
from pavement_pipeline.storage import read_section_conclusions


class SampleTests(unittest.TestCase):
    def test_generation_is_deterministic_and_structured(self) -> None:
        first = generate_sample(42)
        second = generate_sample(42)
        self.assertEqual(first.seed, 42)
        self.assertEqual(first.width, sum(block["width"] for block in first.blocks))
        self.assertEqual(first.seam_count, first.block_count - 1)
        self.assertTrue(np.array_equal(first.damage_mask, second.damage_mask))
        for left, right in zip(first.raw_blocks, second.raw_blocks):
            self.assertTrue(np.array_equal(left, right))
        self.assertGreater(int(first.damage_mask.sum()), 0)
        self.assertGreater(len(first.repeat_regions), 0)

    def test_validation_returns_e_sample_with_block_and_coordinates(self) -> None:
        sample = generate_sample(42)
        sample.blocks[1]["width"] += 1
        with self.assertRaises(SampleError) as caught:
            validate_sample(sample)
        error = caught.exception.to_dict()
        self.assertEqual(error["code"], "E_SAMPLE")
        self.assertEqual(error["block_id"], 1)
        self.assertIsNotNone(error["coordinates"])

        sample = generate_sample(42)
        sample.damage_regions[0]["bbox"] = [0, 0, 900, 130]
        with self.assertRaises(SampleError) as caught:
            validate_sample(sample)
        error = caught.exception.to_dict()
        self.assertEqual(error["code"], "E_SAMPLE")
        self.assertIsNotNone(error["block_id"])
        self.assertGreater(error["coordinates"]["x"], sample.width)

    def test_sample_round_trip(self) -> None:
        sample = generate_sample(42)
        with tempfile.TemporaryDirectory() as temporary:
            save_sample(sample, temporary)
            loaded = load_sample(Path(temporary) / "sample.npz")
            self.assertEqual(loaded.seed, sample.seed)
            self.assertTrue(np.array_equal(loaded.damage_mask, sample.damage_mask))
            for original, restored in zip(sample.raw_blocks, loaded.raw_blocks):
                self.assertTrue(np.array_equal(original, restored))


class ProcessingTests(unittest.TestCase):
    def test_processing_contract(self) -> None:
        sample = generate_sample(42)
        config = PipelineConfig()
        processed = process_sample(sample, config)

        for row in processed.segment_rows:
            self.assertLessEqual(row["median_error"], 0.5)
            self.assertTrue(row["direction_consistent"])
        self.assertTrue(
            all(
                abs(row["dx_error"]) <= 1 and abs(row["dy_error"]) <= 1
                for row in processed.registration_rows
            )
        )
        self.assertGreaterEqual(processed.mask_stats["iou"], 0.85)
        self.assertGreaterEqual(processed.mask_stats["recall"], 0.85)
        differences = [row["absolute_difference"] for row in processed.artifact_rows]
        self.assertEqual(differences, sorted(differences, reverse=True))
        self.assertEqual(len(processed.seam_rows), sample.seam_count)
        self.assertTrue(
            any(row["conclusion"] == "unqualified" for row in processed.seam_rows)
        )
        issue_codes = "|".join(row["issue_codes"] for row in processed.seam_rows)
        self.assertIn("illumination_correction_insufficient", issue_codes)
        self.assertIn("texture_fusion_mismatch", issue_codes)


class EndToEndTests(unittest.TestCase):
    def test_outputs_sqlite_and_repeat_comparison(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "road_batch"
            first = run_pipeline(
                seed=42,
                output_dir=output,
                section_id="SECTION_A",
                batch_id="BATCH_1",
                check_repeat=True,
            )
            self.assertTrue(first.comparison["readback_verified"])
            self.assertTrue(first.summary["determinism_audit"]["repeat_run_identical"])

            expected_files = [
                "generated_raw.png",
                "illumination_corrected.png",
                "fused_mosaic.png",
                "damage_mask.png",
                "damage_truth.png",
                "diagnostic.png",
                "artifact_statistics.json",
                "mask_metrics.json",
                "detection_statistics.json",
                "segment_parameters.csv",
                "registration_displacements.csv",
                "seam_metrics.csv",
                "seam_conclusions.csv",
                "unqualified_seams.csv",
                "artifact_boundary_points.csv",
                "artifact_outliers.csv",
                "suspected_damage.csv",
                "conclusions.sqlite",
                "summary.json",
            ]
            for name in expected_files:
                self.assertTrue((output / name).exists(), name)

            conclusion_rows = read_section_conclusions(
                output / "conclusions.sqlite",
                "SECTION_A",
                run_id=first.summary["run_id"],
            )
            self.assertEqual(len(conclusion_rows), first.sample.seam_count)
            self.assertTrue(
                all(
                    row["issue_codes"] == ""
                    or "illumination" in row["issue_codes"]
                    or "texture" in row["issue_codes"]
                    or "damage" in row["issue_codes"]
                    for row in conclusion_rows
                )
            )

            with (output / "artifact_boundary_points.csv").open(encoding="utf-8") as handle:
                artifacts = list(csv.DictReader(handle))
            absolute_values = [float(row["absolute_difference"]) for row in artifacts]
            self.assertEqual(absolute_values, sorted(absolute_values, reverse=True))

            second = run_pipeline(
                seed=42,
                output_dir=output,
                section_id="SECTION_A",
                batch_id="BATCH_1",
            )
            self.assertEqual(first.summary["run_fingerprint"], second.summary["run_fingerprint"])
            self.assertEqual(
                first.summary["predicted_mask_sha256"],
                second.summary["predicted_mask_sha256"],
            )
            self.assertEqual(
                first.summary["conclusion_sha256"],
                second.summary["conclusion_sha256"],
            )
            self.assertTrue(second.comparison["previous_run_found"])
            self.assertTrue(second.comparison["previous_identical"])
            self.assertTrue(second.comparison["readback_verified"])


if __name__ == "__main__":
    unittest.main()
