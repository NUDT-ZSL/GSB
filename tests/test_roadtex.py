"""End-to-end and failure-path tests for the road texture restoration tool."""

from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np
from PIL import Image

from roadtex.dataset import load_dataset
from roadtex.errors import RoadTexError
from roadtex.generator import generate_dataset
from roadtex.pipeline import (
    incremental_recompute,
    run_full_pipeline,
    verify_incremental,
)


class RoadTexEndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = Path(tempfile.mkdtemp(prefix="roadtex-tests-"))
        cls.dataset = cls.temp / "dataset"
        cls.baseline = cls.temp / "baseline"
        cls.incremental = cls.temp / "incremental"
        cls.full_changed = cls.temp / "full_changed"
        cls.incremental_camera = cls.temp / "incremental_camera"
        cls.full_camera = cls.temp / "full_camera"
        cls.manifest = generate_dataset(
            cls.dataset,
            seed=42,
            view_count=6,
            image_width=240,
            image_height=180,
            atlas_width=192,
            atlas_height=192,
        )
        cls.baseline_report = run_full_pipeline(cls.dataset, cls.baseline)
        original = cls.dataset / "views" / "view_000.png"
        cls.changed_image = cls.temp / "changed_view_000.png"
        image = np.asarray(Image.open(original).convert("RGB"), dtype=np.uint8)
        changed = image.copy()
        changed[45:130, 30:155] = np.clip(
            changed[45:130, 30:155].astype(np.int16) + 10, 0, 255
        ).astype(np.uint8)
        Image.fromarray(changed).save(cls.changed_image)
        cls.incremental_report = incremental_recompute(
            cls.dataset,
            cls.baseline,
            cls.incremental,
            view_id="view_000",
            image_path=cls.changed_image,
        )
        cls.full_report = run_full_pipeline(
            cls.dataset,
            cls.full_changed,
            image_overrides={"view_000": cls.changed_image},
        )
        cls.consistency = verify_incremental(cls.incremental, cls.full_changed)

        camera_path = cls.dataset / "views" / "view_000_camera.json"
        camera = json.loads(camera_path.read_text(encoding="utf-8"))
        extrinsics = np.asarray(camera["extrinsics"], dtype=np.float64)
        extrinsics[0, 3] += 0.08
        extrinsics[1, 3] -= 0.05
        camera["extrinsics"] = extrinsics.tolist()
        cls.changed_camera = camera
        cls.incremental_camera_report = incremental_recompute(
            cls.dataset,
            cls.baseline,
            cls.incremental_camera,
            view_id="view_000",
            camera_payload=camera,
        )
        cls.full_camera_report = run_full_pipeline(
            cls.dataset,
            cls.full_camera,
            camera_overrides={"view_000": camera},
        )
        cls.camera_consistency = verify_incremental(
            cls.incremental_camera, cls.full_camera
        )

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.temp, ignore_errors=True)

    def test_full_pipeline_meets_thresholds(self) -> None:
        report = self.baseline_report
        self.assertEqual(report["status"], "pass")
        self.assertEqual(report["projection"]["coverage_hole_pixels"], 0)
        self.assertGreaterEqual(
            report["projection"]["min_coverage"],
            report["thresholds"]["min_view_coverage"],
        )
        self.assertGreaterEqual(
            report["stains"]["per_view_residual_max"],
            0.0,
        )
        self.assertGreaterEqual(len(report["stains"]["regions"]), 3)
        for view in report["views"]:
            self.assertEqual(view["failed_metrics"], [])
            self.assertGreaterEqual(
                view["reflection_suppression_ratio"],
                report["thresholds"]["reflection_suppression_min"],
            )
            self.assertLessEqual(
                view["stain_residual"],
                report["thresholds"]["stain_residual_max"],
            )
            self.assertLessEqual(
                view["marking_edge_mean_px"],
                report["thresholds"]["marking_edge_mean_px"],
            )
            self.assertLessEqual(
                view["marking_edge_max_px"],
                report["thresholds"]["marking_edge_max_px"],
            )
            self.assertGreaterEqual(view["ssim"], report["thresholds"]["ssim_min"])
            self.assertTrue(view["marking_edges"])
        self.assertTrue(
            (self.baseline / "simulator" / "surface_atlas.png").exists()
        )
        self.assertTrue(
            (self.baseline / "projection" / "coverage_count.npy").exists()
        )
        self.assertTrue(
            (self.baseline / "reports" / "verification_report.md").exists()
        )
        self.assertTrue(
            (self.baseline / "surface" / "stain_completion.json").exists()
        )

    def test_stain_sources_are_recorded(self) -> None:
        completion = json.loads(
            (self.baseline / "surface" / "stain_completion.json").read_text(
                encoding="utf-8"
            )
        )
        self.assertEqual(completion["region_count"], len(completion["regions"]))
        for region in completion["regions"]:
            self.assertIn("source_bbox", region)
            self.assertIn("source_positions", region)
            self.assertTrue(region["source_positions"])
            self.assertLessEqual(region["residual"], 0.115)

    def test_image_incremental_matches_full(self) -> None:
        self.assertTrue(self.consistency["ok"])
        self.assertEqual(self.consistency["mismatch_pixels"], 0)
        self.assertEqual(self.consistency["max_abs_difference"], 0.0)
        self.assertEqual(self.consistency["report_differences"], [])
        info = self.incremental_report["incremental"]
        self.assertEqual(info["observation_cache_updated_views"], ["view_000"])
        self.assertLess(info["affected_surface_pixels"], 192 * 192)
        self.assertGreater(info["reused_surface_pixels"], 0)

    def test_camera_incremental_matches_full(self) -> None:
        self.assertTrue(self.camera_consistency["ok"])
        self.assertEqual(self.camera_consistency["max_abs_difference"], 0.0)
        self.assertEqual(self.camera_consistency["report_differences"], [])

    def test_dataset_is_deterministic(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            first = Path(temporary) / "first"
            second = Path(temporary) / "second"
            generate_dataset(
                first,
                seed=42,
                view_count=3,
                image_width=128,
                image_height=96,
                atlas_width=112,
                atlas_height=112,
            )
            generate_dataset(
                second,
                seed=42,
                view_count=3,
                image_width=128,
                image_height=96,
                atlas_width=112,
                atlas_height=112,
            )
            first_manifest = json.loads(
                (first / "manifest.json").read_text(encoding="utf-8")
            )
            second_manifest = json.loads(
                (second / "manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(
                first_manifest["fingerprints"],
                second_manifest["fingerprints"],
            )
            for relative_path in first_manifest["fingerprints"]:
                self.assertEqual(
                    (first / relative_path).read_bytes(),
                    (second / relative_path).read_bytes(),
                )

    def _copy_dataset(self, name: str) -> Path:
        destination = self.temp / name
        shutil.copytree(self.dataset, destination)
        return destination

    def _assert_code_and_no_texture(
        self, dataset_path: Path, output_path: Path, code: str
    ) -> None:
        with self.assertRaises(RoadTexError) as context:
            run_full_pipeline(dataset_path, output_path)
        self.assertEqual(context.exception.code, code)
        self.assertFalse((output_path / "simulator" / "surface_atlas.png").exists())

    def test_invalid_camera_shape_is_structured(self) -> None:
        dataset = self._copy_dataset("bad_camera")
        camera_path = dataset / "views" / "view_000_camera.json"
        payload = json.loads(camera_path.read_text(encoding="utf-8"))
        payload["intrinsics"] = [[1.0, 2.0], [3.0, 4.0]]
        camera_path.write_text(json.dumps(payload), encoding="utf-8")
        self._assert_code_and_no_texture(
            dataset, self.temp / "bad_camera_out", "E_CAMERA_INTRINSICS_SHAPE"
        )

    def test_mask_size_mismatch_is_structured(self) -> None:
        dataset = self._copy_dataset("bad_mask_size")
        mask_path = dataset / "views" / "view_000_marking_mask.png"
        mask = np.asarray(Image.open(mask_path).convert("L"))[:-1, :-1]
        Image.fromarray(mask).save(mask_path)
        self._assert_code_and_no_texture(
            dataset, self.temp / "bad_mask_out", "E_MASK_SIZE"
        )

    def test_mask_overlap_conflict_is_structured(self) -> None:
        dataset = self._copy_dataset("mask_conflict")
        marking = np.asarray(
            Image.open(dataset / "views" / "view_000_marking_mask.png").convert("L")
        )
        stain_path = dataset / "views" / "view_000_stain_mask.png"
        stain = np.asarray(Image.open(stain_path).convert("L"))
        combined = np.where(marking > 0, marking, stain)
        Image.fromarray(combined).save(stain_path)
        self._assert_code_and_no_texture(
            dataset, self.temp / "mask_conflict_out", "E_MASK_CONFLICT"
        )

    def test_surface_hole_is_structured(self) -> None:
        dataset = load_dataset(self.dataset)
        sky_camera = {
            "view_id": "view_000",
            "width": 240,
            "height": 180,
            "intrinsics": np.asarray(
                [
                    [220.0, 0.0, 119.5],
                    [0.0, 220.0, 89.5],
                    [0.0, 0.0, 1.0],
                ]
            ).tolist(),
            "extrinsics": np.asarray(
                [
                    [1.0, 0.0, 0.0, 0.0],
                    [0.0, 1.0, 0.0, 0.0],
                    [0.0, 0.0, 1.0, -12.0],
                    [0.0, 0.0, 0.0, 1.0],
                ]
            ).tolist(),
        }
        overrides = {
            view.view_id: {**sky_camera, "view_id": view.view_id}
            for view in dataset.views
        }
        output = self.temp / "hole_out"
        with self.assertRaises(RoadTexError) as context:
            run_full_pipeline(
                self.dataset,
                output,
                camera_overrides=overrides,
            )
        self.assertEqual(context.exception.code, "E_SURFACE_HOLE")
        self.assertFalse((output / "simulator" / "surface_atlas.png").exists())


if __name__ == "__main__":
    unittest.main()
