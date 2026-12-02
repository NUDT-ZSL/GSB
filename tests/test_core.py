import unittest

import numpy as np

from puppet_sync.acceptance import run_schema_guard_check
from puppet_sync.motion import block_motion_vectors, interpolate_bidirectional
from puppet_sync.quality import classify_quality, compute_quality
from puppet_sync.schema import DEFAULT_POLICIES


class SchemaGuardTests(unittest.TestCase):
    def test_invalid_camera_and_beats_collect_eschema_but_valid_camera_loads(self):
        result = run_schema_guard_check()
        self.assertTrue(result["passed"], result["issues"])
        self.assertIn("C_GOOD", result["loaded_cameras"])
        codes = {issue["code"] for issue in result["issues"]}
        self.assertIn("E_SCHEMA", codes)


class MotionTests(unittest.TestCase):
    def test_block_matching_recovers_known_translation(self):
        rng = np.random.default_rng(7)
        background = rng.integers(0, 80, size=(64, 96, 3), dtype=np.uint8)
        background[:, ::8, :] = np.array([70, 75, 120], dtype=np.uint8)
        background[::8, :, :] = np.array([58, 64, 108], dtype=np.uint8)

        left = background.copy()
        right = background.copy()
        left[22:42, 22:42] = np.array([230, 180, 92], dtype=np.uint8)
        right[24:44, 25:45] = np.array([230, 180, 92], dtype=np.uint8)

        vectors, ssd, boundary = block_motion_vectors(left, right, block_size=8, search_radius=6)
        errors = np.hypot(vectors[..., 0] - 3.0, vectors[..., 1] - 2.0)
        self.assertLess(float(errors.min()), 1.0)
        self.assertEqual(vectors.shape, (8, 12, 2))

    def test_interpolation_returns_pixels_and_occlusion_stats(self):
        left = np.zeros((64, 96, 3), dtype=np.uint8)
        right = np.zeros((64, 96, 3), dtype=np.uint8)
        left[20:44, 20:44] = [210, 170, 90]
        right[22:46, 23:47] = [210, 170, 90]
        result = interpolate_bidirectional(left, right, 0.5, block_size=8, search_radius=6)
        self.assertEqual(result["frame"].shape, (64, 96, 3))
        self.assertEqual(result["frame"].dtype, np.uint8)
        self.assertGreaterEqual(result["occlusion_pixel_ratio"], 0.0)
        self.assertLessEqual(result["occlusion_pixel_ratio"], 1.0)
        self.assertIn("motion_magnitude_mean_px", result)

    def test_quality_metrics_identical_and_different(self):
        frame = np.zeros((16, 16, 3), dtype=np.uint8)
        identical = compute_quality(frame, frame)
        self.assertEqual(identical["mse"], 0.0)
        self.assertEqual(identical["psnr_db"], float("inf"))
        shifted = frame.copy()
        shifted[::2, :, :] = 255
        metrics = compute_quality(shifted, frame)
        self.assertGreater(metrics["mse"], 0.0)
        self.assertGreater(metrics["ssim"], 0.0)


class QualityClassificationTests(unittest.TestCase):
    def test_motion_estimation_failure_cause(self):
        quality = {"psnr_db": 20.0, "ssim": 0.80}
        motion = {
            "me_failure_ratio": 0.40,
            "mean_consistency_error_px": 4.0,
            "occlusion_pixel_ratio": 0.05,
        }
        classification = classify_quality(quality, motion, DEFAULT_POLICIES)
        self.assertTrue(classification["below_quality_limit"])
        self.assertTrue(classification["me_failed_flag"])
        self.assertFalse(classification["occlusion_exceeded_flag"])
        self.assertEqual(classification["primary_cause"], "motion_estimation_failed")

    def test_occlusion_too_large_cause(self):
        quality = {"psnr_db": 25.0, "ssim": 0.88}
        motion = {
            "me_failure_ratio": 0.05,
            "mean_consistency_error_px": 0.4,
            "occlusion_pixel_ratio": 0.32,
        }
        classification = classify_quality(quality, motion, DEFAULT_POLICIES)
        self.assertTrue(classification["below_quality_limit"])
        self.assertFalse(classification["me_failed_flag"])
        self.assertTrue(classification["occlusion_exceeded_flag"])
        self.assertEqual(classification["primary_cause"], "occlusion_too_large")


if __name__ == "__main__":
    unittest.main()
