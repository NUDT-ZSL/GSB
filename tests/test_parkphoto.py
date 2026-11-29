from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from parkphoto.batch import run_batch, verify_runs
from parkphoto.constants import QUALITY_LIMITS
from parkphoto.generator import generate_dataset
from parkphoto.imageio import read_json, sha256_file, truth_fingerprint
from parkphoto.processing import ProcessingParameters, process_image


def _tree_hashes(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): sha256_file(path)
        for path in sorted(root.rglob("*"))
        if path.is_file()
    }


class ParkPhotoTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory(prefix="parkphoto-tests-")
        cls.base = Path(cls.tmp.name)
        cls.dataset_a = cls.base / "dataset_a"
        cls.dataset_b = cls.base / "dataset_b"
        generate_dataset(
            cls.dataset_a,
            seed=20261129,
            groups=["morning", "afternoon"],
            per_group=1,
            width=512,
            height=384,
            supersample=2,
        )
        generate_dataset(
            cls.dataset_b,
            seed=20261129,
            groups=["morning", "afternoon"],
            per_group=1,
            width=512,
            height=384,
            supersample=2,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.tmp.cleanup()

    def test_generator_is_byte_deterministic(self) -> None:
        left = _tree_hashes(self.dataset_a)
        right = _tree_hashes(self.dataset_b)
        self.assertEqual(left, right)

    def test_pixel_truth_and_quality_thresholds(self) -> None:
        manifest = read_json(self.dataset_a / "data" / "manifest.json")
        for image in manifest["images"]:
            result = process_image(
                self.dataset_a / "data",
                image,
                ProcessingParameters.defaults(),
            )
            checklist = result["checklist"]
            self.assertTrue(checklist["semi_mask"]["accuracy"] >= QUALITY_LIMITS["semi_accuracy"])
            self.assertTrue(checklist["semi_mask"]["iou"] >= QUALITY_LIMITS["semi_iou"])
            self.assertTrue(
                checklist["foreground_edge"]["accuracy"]
                >= QUALITY_LIMITS["foreground_edge_accuracy"]
            )
            self.assertTrue(
                checklist["foreground_edge"]["iou"]
                >= QUALITY_LIMITS["foreground_edge_iou"]
            )
            self.assertTrue(
                checklist["foreground_alpha"]["mae"]
                <= QUALITY_LIMITS["foreground_alpha_mae"]
            )
            self.assertLessEqual(
                checklist["edge_retention"]["hood_residue_ratio"],
                QUALITY_LIMITS["hood_residue_ratio"],
            )
            self.assertLessEqual(
                checklist["edge_retention"]["splash_loss_ratio"],
                QUALITY_LIMITS["splash_loss_ratio"],
            )
            self.assertTrue(checklist["passed"], checklist)

    def test_full_and_incremental_pixel_exact(self) -> None:
        output = self.base / "output"
        data_root = self.dataset_a / "data"
        fingerprint = truth_fingerprint(data_root)
        full = run_batch(data_root, output, incremental=False, verify_full=True)
        self.assertTrue(full["verification"]["pixel_exact"])
        self.assertTrue(full["truth_fingerprint_unchanged"])

        incremental = run_batch(
            data_root,
            output,
            groups=["morning"],
            overrides={"semi_threshold": 0.52},
            incremental=True,
            verify_full=True,
        )
        self.assertEqual(incremental["affected_image_ids"], ["morning_001"])
        self.assertEqual(incremental["affected_intervals"], [[0, 0]])
        self.assertTrue(incremental["verification"]["pixel_exact"])
        self.assertTrue(incremental["verification"]["byte_exact"])
        self.assertEqual(truth_fingerprint(data_root), fingerprint)
        external = verify_runs(
            output / "verification" / "full",
            output / "incremental" / incremental["run_id"],
            incremental["affected_image_ids"],
        )
        self.assertTrue(external["pixel_exact"])
        self.assertTrue(external["byte_exact"])

        report = read_json(output / "inspection_report.json")
        self.assertEqual(report["checked_images"], 2)
        self.assertTrue(report["checklist_consistency"])
        for record in report["images"]:
            checklist = read_json(output / "checklists" / f"{record['image_id']}.json")
            self.assertEqual(record["defects"], checklist["defects"])

    def test_bad_run_produces_consistent_rework_report(self) -> None:
        output = self.base / "bad_output"
        data_root = self.dataset_a / "data"
        summary = run_batch(
            data_root,
            output,
            groups=["afternoon"],
            overrides={
                "semi_threshold": 0.95,
                "fg_threshold": 0.95,
                "preserve_hair": False,
                "preserve_splash": False,
            },
            incremental=False,
            verify_full=False,
        )
        self.assertFalse(summary["checkpoints"]["all_passed"])
        report = read_json(output / "inspection_report.json")
        self.assertTrue(report["checklist_consistency"])
        self.assertTrue(report["rework_images"])
        for record in report["images"]:
            checklist = read_json(output / "checklists" / f"{record['image_id']}.json")
            self.assertEqual(record["defects"], checklist["defects"])
            if record["defects"]:
                self.assertTrue(record["parameter_suggestions"])


if __name__ == "__main__":
    unittest.main()
