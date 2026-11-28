from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import numpy as np

from taa_lab.runner import run_scene
from taa_lab.scene import load_scene
from taa_lab.verify import verify_run

from tests.helpers import generated_scene


class PipelineAcceptanceTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.temp = tempfile.TemporaryDirectory(prefix="taa-pipeline-test-")
        cls.root = Path(cls.temp.name)
        cls.scene_root = generated_scene(cls.root)
        cls.run_root = cls.root / "run"
        run_scene(cls.scene_root, cls.run_root)
        cls.verification = verify_run(cls.scene_root, cls.run_root)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.temp.cleanup()

    def test_independent_motion_validity_and_metrics(self) -> None:
        summary = self.verification["summary"]
        self.assertTrue(summary["pass"])
        self.assertLess(summary["max_motion_error_vs_independent_reprojection_px"], 1e-3)
        self.assertEqual(summary["validity_mismatch_pixels"], 0)
        self.assertGreaterEqual(summary["mean_fast_motion_iou"], 0.99)
        self.assertEqual(summary["static_false_positive_pixels"], 0)

    def test_blend_weights_are_exact(self) -> None:
        for frame in range(load_scene(self.scene_root).frame_count):
            frame_dir = self.run_root / "frames" / f"{frame:06d}"
            final = np.load(frame_dir / "final_color.npy").astype(np.float64)
            history = np.load(frame_dir / "clamped_history_color.npy").astype(np.float64)
            fallback = np.load(frame_dir / "fallback_color.npy").astype(np.float64)
            history_weight = np.load(frame_dir / "history_weight.npy").astype(np.float64)
            spatial_weight = np.load(frame_dir / "spatial_weight.npy").astype(np.float64)
            expected = history_weight[..., None] * history + spatial_weight[..., None] * fallback
            np.testing.assert_allclose(final, expected, atol=1e-6)
            np.testing.assert_allclose(history_weight + spatial_weight, 1.0, atol=1e-6)

    def test_artifacts_and_reports(self) -> None:
        quality = json.loads((self.run_root / "quality_report.json").read_text(encoding="utf-8"))
        self.assertEqual(quality["aggregate"]["frame_count"], 6)
        self.assertIn("failed_frames", quality)
        manifest = json.loads((self.run_root / "snapshot" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["status"], "complete")
        self.assertEqual(manifest["next_frame"], 6)
        for name in (
            "history_input_color.npy",
            "motion_vectors.npy",
            "depth.npy",
            "quality.json",
        ):
            self.assertTrue((self.run_root / "snapshot" / "frames" / "000003" / name).exists())
        self.assertTrue(
            (self.run_root / "verification" / "expected" / "000003" / "validity_expected.npy").exists()
        )


if __name__ == "__main__":
    unittest.main()

