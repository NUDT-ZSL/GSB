from __future__ import annotations

import json
import shutil
import tempfile
import unittest
from pathlib import Path

import numpy as np

from psf_quality.generator import generate_project
from psf_quality.metrics import psnr, ssim
from psf_quality.pipeline import execute_pipeline
from psf_quality.project import load_project
from psf_quality.util import save_gray_image, write_json


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temporary = tempfile.TemporaryDirectory(prefix="psf-quality-tests-")
        cls.root = Path(cls.temporary.name)
        cls.gaussian = cls.root / "gaussian16"
        cls.motion = cls.root / "motion16"
        generate_project(
            cls.gaussian,
            seed=20261129,
            kernel_type="gaussian",
            noise_level=0.015,
            bit_depth=16,
            force=True,
        )
        generate_project(
            cls.motion,
            seed=20261129,
            kernel_type="motion",
            noise_level=0.020,
            bit_depth=16,
            force=True,
        )

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temporary.cleanup()

    def test_gaussian_and_motion_kernel_estimation(self) -> None:
        expected = {
            self.gaussian: ("gaussian", None),
            self.motion: ("motion", 28.0),
        }
        for project_path, (kernel_type, angle) in expected.items():
            report = execute_pipeline(project_path, self.root / f"run-{kernel_type}")
            estimation = report["kernel"]["estimation"]
            comparison = report["kernel"]["truth_comparison"]
            self.assertEqual(estimation["type"], kernel_type)
            self.assertGreaterEqual(comparison["similarity"], 0.90)
            self.assertLessEqual(comparison["mse"], 1e-4)
            self.assertTrue(comparison["checks"]["size_in_range"])
            self.assertTrue(comparison["checks"]["support_area_in_range"])
            if angle is not None:
                self.assertLessEqual(comparison["angle_error_deg"], 2.0)
                self.assertTrue(report["kernel"]["trusted"])

    def test_reports_and_residual_artifacts_are_complete(self) -> None:
        output = self.root / "run-artifacts"
        report = execute_pipeline(self.gaussian, output)
        for name in (
            "report.json",
            "validation.json",
            "state.json",
            "restored.png",
            "restored.npy",
            "residual_absolute.png",
            "residual_signed.png",
            "residual.npy",
            "kernel_estimated.npy",
            "kernel_side_by_side.png",
            "diagnostics.json",
            "kernel_comparison.json",
        ):
            self.assertTrue((output / name).exists(), name)
        self.assertGreaterEqual(report["deconvolution"]["solver_record"]["solve_count_total"], 1)
        self.assertIn("regularization_lambda", report["deconvolution"])
        self.assertTrue((output / "residual_signed.png").stat().st_size > 0)

    def test_incremental_region_reuse_and_pixel_identity(self) -> None:
        baseline = self.root / "incremental-baseline"
        execute_pipeline(self.gaussian, baseline)
        incremental = execute_pipeline(
            self.gaussian,
            self.root / "incremental-kernel",
            overrides={"kernel_version": "test-kernel-v2"},
            baseline_run=baseline,
        )
        full = execute_pipeline(
            self.gaussian,
            self.root / "incremental-full",
            overrides={"kernel_version": "test-kernel-v2"},
        )
        incremental_pixels = np.load(
            self.root / "incremental-kernel" / "restored.npy", allow_pickle=False
        )
        full_pixels = np.load(
            self.root / "incremental-full" / "restored.npy", allow_pickle=False
        )
        self.assertTrue(np.array_equal(incremental_pixels, full_pixels))
        self.assertEqual(incremental["incremental"]["reused_region_ids"], ["R_FLAT"])
        self.assertEqual(
            incremental["hashes"]["restored_array"],
            full["hashes"]["restored_array"],
        )

    def test_saturation_is_indeterminate_and_malformed_kernel_degrades(self) -> None:
        saturated = self.root / "saturated"
        generate_project(
            saturated,
            seed=20261129,
            kernel_type="gaussian",
            noise_level=0.020,
            bit_depth=16,
            inject_saturation=True,
            force=True,
        )
        report = execute_pipeline(saturated, self.root / "saturated-run")
        edge = next(region for region in report["regions"] if region["id"] == "R_EDGE")
        self.assertEqual(edge["status"], "indeterminate")
        self.assertIsNone(edge["passed"])
        self.assertFalse(report["summary"]["has_deterministic_conclusion"])

        malformed = self.root / "malformed"
        shutil.copytree(self.gaussian, malformed)
        (malformed / "kernel_params.json").write_text("{broken", encoding="utf-8")
        malformed_report = execute_pipeline(malformed, self.root / "malformed-run")
        codes = [item["code"] for item in malformed_report["anomalies"]]
        self.assertEqual(malformed_report["status"], "degraded")
        self.assertIn("KERNEL_FORMAT_INVALID", codes)
        self.assertEqual(malformed_report["summary"]["regions_total"], 6)

    def test_fatal_validation_errors_have_codes_and_fields(self) -> None:
        noise_project = self.root / "noise-missing"
        shutil.copytree(self.gaussian, noise_project)
        manifest_path = noise_project / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest.pop("noise", None)
        write_json(manifest_path, manifest)
        report = execute_pipeline(noise_project, self.root / "noise-missing-run")
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["error"]["code"], "NOISE_PARAM_MISSING")
        self.assertTrue(report["error"]["field"].startswith("noise"))

        depth_project = self.root / "depth-mismatch"
        shutil.copytree(self.gaussian, depth_project)
        manifest_path = depth_project / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        manifest["bit_depth"] = 8
        write_json(manifest_path, manifest)
        report = execute_pipeline(depth_project, self.root / "depth-mismatch-run")
        self.assertEqual(report["status"], "rejected")
        self.assertEqual(report["error"]["code"], "BIT_DEPTH_RANGE_MISMATCH")
        self.assertTrue(report["error"]["field"].startswith("images."))


class MetricTests(unittest.TestCase):
    def test_psnr_and_ssim_identities(self) -> None:
        image = np.linspace(0.0, 1.0, 10000, dtype=np.float64).reshape(100, 100)
        self.assertEqual(psnr(image, image), 99.0)
        self.assertAlmostEqual(ssim(image, image), 1.0, places=10)

    def test_loader_preserves_sixteen_bit_range(self) -> None:
        with tempfile.TemporaryDirectory(prefix="psf-loader-") as directory:
            path = Path(directory) / "image16.png"
            values = np.linspace(0.0, 1.0, 256, dtype=np.float64).reshape(16, 16)
            save_gray_image(path, values, 16)
            project = self._make_loader_project(Path(directory), path)
            loaded = load_project(project)
            self.assertEqual(loaded.bit_depth, 16)
            self.assertEqual(loaded.observed["file_bit_depth"], 16)
            self.assertGreater(loaded.observed["max_code"], 255)

    def _make_loader_project(self, root: Path, image_path: Path) -> Path:
        reference = root / "reference.png"
        save_gray_image(reference, np.zeros((16, 16), dtype=np.float64), 16)
        np.save(root / "truth.npy", np.ones((3, 3), dtype=np.float64))
        write_json(
            root / "params.json",
            {
                "type": "gaussian",
                "size": 9,
                "sigma": 1.5,
                "angle_deg": 0,
                "version": "test-kernel-v1",
            },
        )
        write_json(
            root / "regions.json",
            {
                "image_shape": [16, 16],
                "fiducials": [],
                "regions": [
                    {
                        "id": "R1",
                        "bbox": [1, 1, 15, 15],
                        "kind": "feature",
                        "kernel_sensitive": True,
                    }
                ],
            },
        )
        manifest = {
            "bit_depth": 16,
            "images": {
                "reference": reference.name,
                "observed": image_path.name,
            },
            "noise": {"level": 0.01, "version": "noise-test-v1"},
            "kernel": {
                "params_file": "params.json",
                "truth_file": "truth.npy",
                "version": "test-kernel-v1",
            },
            "annotations": "regions.json",
        }
        write_json(root / "manifest.json", manifest)
        return root


if __name__ == "__main__":
    unittest.main()
