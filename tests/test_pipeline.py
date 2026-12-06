"""plankton_counter 组件测试：生成可复现、CV 算子、密度公式与端到端验收。"""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np
from PIL import Image

from plankton_counter import CLASS_KEYS
from plankton_counter.config import Config
from plankton_counter.cvops import (
    chamfer_distance,
    find_distance_peaks,
    label_components,
    watershed_basins,
)
from plankton_counter.density import compute_field_density
from plankton_counter.evaluate import evaluate_run
from plankton_counter.generator import generate_dataset
from plankton_counter.pipeline import run_pipeline
from plankton_counter.records import FieldRecord


def _fake_detection(class_key: str = "copepod", review: bool = False):
    return SimpleNamespace(
        class_key=class_key,
        review=review,
        shape_prob={cls: 0.25 for cls in CLASS_KEYS},
    )


class GeneratorTests(unittest.TestCase):
    def test_generation_is_deterministic(self):
        config = Config(seed=20260518)
        dir_a = Path(tempfile.mkdtemp(prefix="pc_a_"))
        dir_b = Path(tempfile.mkdtemp(prefix="pc_b_"))
        try:
            meta_a = generate_dataset(dir_a, config)
            meta_b = generate_dataset(dir_b, config)
            self.assertEqual(meta_a["image_sha256"], meta_b["image_sha256"])
            gt_a = json.loads((dir_a / "ground_truth.json").read_text(encoding="utf-8"))
            gt_b = json.loads((dir_b / "ground_truth.json").read_text(encoding="utf-8"))
            self.assertEqual(gt_a["fields"], gt_b["fields"])
            for field in gt_a["fields"]:
                name = Path(field["image_file"]).name
                arr_a = np.asarray(Image.open(dir_a / field["image_file"]))
                arr_b = np.asarray(Image.open(dir_b / field["image_file"]))
                np.testing.assert_array_equal(arr_a, arr_b)
        finally:
            shutil.rmtree(dir_a, ignore_errors=True)
            shutil.rmtree(dir_b, ignore_errors=True)

    def test_manifest_and_truth_present(self):
        data_dir = Path(tempfile.mkdtemp(prefix="pc_ds_"))
        try:
            generate_dataset(data_dir, Config())
            self.assertTrue((data_dir / "manifest.csv").exists())
            self.assertTrue((data_dir / "ground_truth.json").exists())
            with (data_dir / "manifest.csv").open(encoding="utf-8-sig") as handle:
                rows = list(__import__("csv").DictReader(handle))
            self.assertEqual(len(rows), 14)
            self.assertTrue(all(Path(data_dir / row["image_file"]).exists() for row in rows))
        finally:
            shutil.rmtree(data_dir, ignore_errors=True)


class CVOperatorTests(unittest.TestCase):
    def test_connected_components(self):
        mask = np.zeros((40, 40), dtype=bool)
        mask[5:15, 5:15] = True
        mask[25:35, 25:35] = True
        labels, count = label_components(mask)
        self.assertEqual(count, 2)
        self.assertEqual(len(np.unique(labels[labels > 0])), 2)

    def test_watershed_splits_overlapping_disks(self):
        y, x = np.mgrid[0:80, 0:100]
        disk_a = (x - 38) ** 2 + (y - 40) ** 2 <= 22**2
        disk_b = (x - 62) ** 2 + (y - 40) ** 2 <= 22**2
        mask = disk_a | disk_b
        dist = chamfer_distance(mask)
        peaks = find_distance_peaks(dist, min_peak_distance=5.0, min_separation=18.0)
        self.assertGreaterEqual(len(peaks), 2)
        basins = watershed_basins(mask, dist, peaks[:2])
        labels = [label for label in np.unique(basins) if label != 0]
        self.assertEqual(len(labels), 2)
        areas = [int((basins == label).sum()) for label in labels]
        self.assertTrue(all(area > 200 for area in areas))


class DensityTests(unittest.TestCase):
    def test_density_conversion_formula(self):
        config = Config()
        record = FieldRecord(
            field_id="T1", image_file="x.png", scene_id="S1", depth_m=5.0,
            captured_at="2026-05-18T09:00:00",
            field_area_mm2=config.field_area_mm2,
            chamber_depth_mm=config.chamber_depth_mm,
            count_volume_ml=config.count_volume_ml,
            concentration_factor=config.concentration_factor,
            expected_width=config.image_width, expected_height=config.image_height,
            expected_bit_depth=config.bit_depth,
        )
        density = compute_field_density(record, [_fake_detection("copepod")], config)
        expected = 1000.0 / (config.count_volume_ml * config.concentration_factor)
        self.assertAlmostEqual(density.class_density["copepod"], expected, places=4)
        self.assertEqual(density.class_counts["copepod"], 1)
        self.assertTrue(density.volume_consistent)
        self.assertGreater(density.poisson_high_density["copepod"],
                            density.class_density["copepod"])

    def test_review_bounds_include_candidate_classes(self):
        config = Config()
        record = FieldRecord(
            field_id="T2", image_file="x.png", scene_id="S2", depth_m=10.0,
            captured_at="2026-05-18T09:00:00",
            field_area_mm2=config.field_area_mm2,
            chamber_depth_mm=config.chamber_depth_mm,
            count_volume_ml=config.count_volume_ml,
            concentration_factor=config.concentration_factor,
            expected_width=640, expected_height=480, expected_bit_depth=8,
        )
        flagged = _fake_detection("cladoceran", review=True)
        flagged.shape_prob = {"copepod": 0.45, "cladoceran": 0.40,
                              "rotifer": 0.10, "diatom": 0.05}
        density = compute_field_density(record, [flagged], config)
        self.assertEqual(density.review_low_count["cladoceran"], 0)
        self.assertEqual(density.review_high_count["cladoceran"], 1)
        self.assertEqual(density.review_high_count["copepod"], 1)


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.workdir = Path(tempfile.mkdtemp(prefix="pc_e2e_"))
        cls.data_dir = cls.workdir / "data"
        cls.out_dir = cls.workdir / "out"
        cls.config = Config()
        generate_dataset(cls.data_dir, cls.config)
        cls.result = run_pipeline(cls.data_dir, cls.out_dir, cls.config)
        cls.evaluation = evaluate_run(cls.data_dir, cls.out_dir, cls.config)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.workdir, ignore_errors=True)

    def test_acceptance_metrics_pass(self):
        ev = self.evaluation
        self.assertTrue(ev["acceptance_passed"], msg=json.dumps(ev["acceptance_checks"], ensure_ascii=False))
        self.assertGreaterEqual(ev["detection"]["precision"], 0.95)
        self.assertGreaterEqual(ev["detection"]["recall"], 0.95)
        self.assertGreaterEqual(ev["detection"]["class_accuracy"], 0.90)
        self.assertLessEqual(ev["density"]["mean_abs_relative_error"], 0.10)

    def test_dedup_and_rejection_and_review(self):
        ev = self.evaluation
        self.assertTrue(ev["dedup_check"]["exact_match"])
        self.assertEqual(ev["dedup_check"]["predicted_groups_count"], 2)
        self.assertTrue(ev["rejection_check"]["match"])
        self.assertEqual(ev["rejection_check"]["actual"], {
            "F12": "size_mismatch",
            "F13": "bitdepth_mismatch",
            "F14": "illumination_uneven",
        })
        self.assertEqual(ev["review_check"]["expected_recall"], 1.0)
        self.assertEqual(ev["review_check"]["flag_total"], 5)

    def test_output_artifacts_exist(self):
        out = self.out_dir
        for name in ("detections.json", "detections.csv", "review_list.csv",
                     "rejections.csv", "dedup_groups.csv", "dedup_pairs.csv",
                     "field_density.csv", "layer_report.csv", "report.md",
                     "evaluation.json", "evaluation.md"):
            self.assertTrue((out / name).exists(), msg=name)
        accepted = len(self.result.fields)
        annotated = list((out / "annotated").glob("annotated_*.png"))
        rasters = list((out / "rasters").glob("confidence_*.png"))
        blocks = list((out / "rasters").glob("blocks_*.csv"))
        grids = list((out / "rasters").glob("confidence_grid_*.npy"))
        self.assertEqual(len(annotated), accepted)
        self.assertEqual(len(rasters), accepted)
        self.assertEqual(len(blocks), accepted)
        self.assertEqual(len(grids), accepted)

    def test_layer_report_has_three_layers_and_all_classes(self):
        layers = {(row["layer"], row["class"]) for row in self.result.layer_rows}
        for layer in ("0.5m", "10m", "25m"):
            for cls in [*CLASS_KEYS, "ALL"]:
                self.assertIn((layer, cls), layers)


if __name__ == "__main__":
    unittest.main(verbosity=2)
