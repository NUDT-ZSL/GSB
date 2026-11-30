from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

from toy_assembly.generator import generate_dataset
from toy_assembly.pipeline import process_dataset, replace_step, reproduce, run_pipeline
from toy_assembly.quality import dataset_digest


class PipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="toy_assembly_tests_")
        cls.root = Path(cls.temp.name)
        cls.workspace = cls.root / "workspace"
        cls.report = run_pipeline(20261130, cls.workspace)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_full_quality(self) -> None:
        report = self.report
        self.assertGreaterEqual(report["summary"]["mask_iou_mean"], 0.90)
        self.assertGreaterEqual(report["summary"]["mask_iou_min"], 0.85)
        self.assertGreaterEqual(report["summary"]["composite_psnr_min_db"], 35.0)
        self.assertTrue(report["summary"]["background_preserved_all"])
        self.assertEqual(report["business_error_codes"], [])
        self.assertEqual(report["summary"]["translucent_part_count"], 6)
        self.assertEqual(report["summary"]["contamination_attribution_count"], 12)
        self.assertTrue((self.workspace / "results" / "quality_report.json").exists())
        self.assertTrue((self.workspace / "results" / "seams.csv").exists())

    def test_fixed_seed_generation_is_deterministic(self) -> None:
        first = self.root / "deterministic_a"
        second = self.root / "deterministic_b"
        manifest_a = generate_dataset(first, 20261130)
        manifest_b = generate_dataset(second, 20261130)
        self.assertEqual(
            dataset_digest(first, manifest_a),
            dataset_digest(second, manifest_b),
        )

    def test_reproduce(self) -> None:
        result = reproduce(
            self.workspace / "generated",
            self.workspace / "results",
        )
        self.assertTrue(result["same_dataset_repeat_matches"])
        self.assertTrue(result["fixed_seed_regeneration_matches"])
        self.assertTrue(result["passed"])

    def test_replacement_is_isolated_and_matches_full_rerun(self) -> None:
        result = replace_step(
            self.workspace / "generated",
            self.workspace / "results",
            step=3,
            color=[24, 184, 122],
            output_dir=self.workspace / "results" / "replacement_step_03",
        )
        self.assertTrue(result["incremental_only_target"])
        self.assertTrue(result["other_parts_unchanged_vs_base"]["pixel_equal"])
        self.assertTrue(result["other_parts_unchanged_vs_full_rerun"]["pixel_equal"])
        self.assertTrue(result["target_matches_full_rerun"]["pixel_equal"])
        self.assertTrue(result["target_actually_changed_vs_base"])
        self.assertTrue(result["passed"])

    def test_business_errors_do_not_abort_batch(self) -> None:
        dataset = self.root / "mutated_dataset"
        results = self.root / "mutated_results"
        shutil.copytree(self.workspace / "generated", dataset)
        shutil.copytree(self.workspace / "results", results)
        manifest_path = dataset / "dataset.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        by_id = {part["id"]: part for part in manifest["parts"]}
        by_id["red_brick"]["color_hint"] = None
        manifest["views"][0]["parts"]["base_plate"]["bbox"] = [-12, 130, 350, 300]
        for entry in manifest["steps"]:
            if entry["part_id"] == "green_brick":
                entry["step"] = 2
        manifest_path.write_text(
            json.dumps(manifest, ensure_ascii=False, indent=2, sort_keys=True),
            encoding="utf-8",
        )

        report = process_dataset(dataset, results)
        self.assertEqual(
            set(report["business_error_codes"]),
            {"E_BBOX_OUT_OF_BOUNDS", "E_MISSING_COLOR_HINT", "E_DUPLICATE_STEP"},
        )
        recomputed = {
            (entry["view_id"], entry["part_id"])
            for entry in report["impact"]["recomputed_parts"]
        }
        self.assertEqual(recomputed, {("front", "base_plate")})
        self.assertGreater(len(report["views"]), 0)
        self.assertGreater(report["summary"]["part_count"], 0)


if __name__ == "__main__":
    unittest.main()

