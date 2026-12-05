"""端到端与单元测试，覆盖全部验收点。"""

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

import numpy as np

from filmarchive import config as C
from filmarchive import generator
from filmarchive.artifacts import locate_artifacts
from filmarchive.codec import encode_decode, evaluate_candidate
from filmarchive.correction import correct_scan, decompose_residuals
from filmarchive.errors import PipelineError
from filmarchive.grading import grade_results
from filmarchive.metrics import (
    block_psnr,
    block_psnr_naive,
    block_ssim,
    block_ssim_naive,
)
from filmarchive.pipeline import run_pipeline
from filmarchive.validation import (
    validate_candidates,
    validate_image_matches,
    validate_threshold_config,
    validate_truth_shapes,
)


class GeneratorTest(unittest.TestCase):
    def test_deterministic_and_declarations(self):
        neg_a, scan_a, truth_a = generator.generate_sample(generator.BASE_SEED, 0)
        neg_b, scan_b, truth_b = generator.generate_sample(generator.BASE_SEED, 0)
        np.testing.assert_array_equal(neg_a, neg_b)
        np.testing.assert_array_equal(truth_a["latent_pos"], truth_b["latent_pos"])
        self.assertEqual(neg_a.shape, (C.IMAGE_HEIGHT, C.IMAGE_WIDTH, 3))
        self.assertEqual(int(truth_a["bit_depth"]), 8)
        self.assertEqual(int(truth_a["block_size"]), 8)
        self.assertEqual(neg_a.shape[0] % 8, 0)
        self.assertEqual(neg_a.shape[1] % 8, 0)
        # 底片与扫描图满足取反关系
        np.testing.assert_array_equal(255 - neg_a, scan_a)

    def test_zones_present(self):
        _, _, truth = generator.generate_sample(generator.BASE_SEED, 0)
        zones = set(np.unique(truth["mask"]).tolist())
        for zone in (
            C.ZONE_FACE,
            C.ZONE_DARK_GRADIENT,
            C.ZONE_FINE_TEXTURE,
            C.ZONE_EDGE,
            C.ZONE_NEUTRAL,
        ):
            self.assertIn(zone, zones)


class CorrectionTest(unittest.TestCase):
    def setUp(self):
        root = Path(__file__).parent.parent
        self.truth, self.negative = generator.load_sample(
            root / "samples" / "sample_000_truth.npz",
            root / "samples" / "sample_000_neg.png",
        )
        self.scan = 255 - self.negative

    def test_gain_and_vignette_estimation(self):
        _, _, estimates = correct_scan(self.scan, self.truth)
        np.testing.assert_allclose(
            estimates["estimated_gains"], self.truth["gains"], atol=0.01
        )
        self.assertLess(
            abs(estimates["estimated_vignette_k"] - float(self.truth["vignette_k"])),
            0.01,
        )

    def test_residual_decomposition_conservation(self):
        _, corrected_float, estimates = correct_scan(self.scan, self.truth)
        color, vignette, total, _degraded, unmodeled = decompose_residuals(
            self.truth, corrected_float, estimates
        )
        np.testing.assert_allclose(color + vignette + unmodeled, total, atol=1e-9)
        # 参数估计准确时，两类可归因残差应远小于颗粒不可建模项
        rmse = lambda x: float(np.sqrt(np.mean(x**2)))
        self.assertLess(rmse(color), 1.0)
        self.assertLess(rmse(vignette), 1.0)


class MetricsTest(unittest.TestCase):
    def test_ssim_independent_implementations_match(self):
        truth, negative = generator.load_sample(
            Path(__file__).parent.parent / "samples" / "sample_000_truth.npz",
            Path(__file__).parent.parent / "samples" / "sample_000_neg.png",
        )
        corrected, _, _ = correct_scan(255 - negative, truth)
        decoded, _ = encode_decode(corrected, C.DEFAULT_CANDIDATES[0])
        psnr_vector = block_psnr(corrected, decoded)
        psnr_naive = block_psnr_naive(corrected, decoded)
        finite = np.isfinite(psnr_vector)
        np.testing.assert_allclose(
            psnr_vector[finite], psnr_naive[finite], atol=1e-10
        )
        np.testing.assert_allclose(
            block_ssim(corrected, decoded),
            block_ssim_naive(corrected, decoded),
            atol=1e-10,
        )

    def test_lossless_png_is_inf_psnr_and_unit_ssim(self):
        truth, negative = generator.load_sample(
            Path(__file__).parent.parent / "samples" / "sample_000_truth.npz",
            Path(__file__).parent.parent / "samples" / "sample_000_neg.png",
        )
        corrected, _, _ = correct_scan(255 - negative, truth)
        result = evaluate_candidate(
            corrected, truth["mask"], C.EncodingCandidate("png", C.FORMAT_PNG, 6)
        )
        self.assertTrue(np.isinf(result.global_psnr))
        self.assertEqual(result.global_ssim, 1.0)
        np.testing.assert_array_equal(result.decoded, corrected)

    def test_psnr_quality_monotonic(self):
        truth, negative = generator.load_sample(
            Path(__file__).parent.parent / "samples" / "sample_000_truth.npz",
            Path(__file__).parent.parent / "samples" / "sample_000_neg.png",
        )
        corrected, _, _ = correct_scan(255 - negative, truth)
        psnr_values = []
        for quality in (20, 40, 60, 80, 95):
            decoded, _ = encode_decode(
                corrected, C.EncodingCandidate("j", C.FORMAT_JPEG, quality)
            )
            psnr_values.append(float(np.min(block_psnr(corrected, decoded))))
        self.assertEqual(psnr_values, sorted(psnr_values))


class ArtifactTest(unittest.TestCase):
    def test_artifact_classes_disjoint_and_in_zones(self):
        truth, negative = generator.load_sample(
            Path(__file__).parent.parent / "samples" / "sample_000_truth.npz",
            Path(__file__).parent.parent / "samples" / "sample_000_neg.png",
        )
        corrected, _, _ = correct_scan(255 - negative, truth)
        decoded, _ = encode_decode(
            corrected, C.EncodingCandidate("j20", C.FORMAT_JPEG, 20)
        )
        records = locate_artifacts(corrected, decoded, truth["mask"])
        coords = {}
        for record in records:
            coords.setdefault((record["y"], record["x"]), set()).add(record["type"])
        self.assertFalse(any(len(types) > 1 for types in coords.values()))
        for record in records:
            self.assertIn(
                record["type"], {"blocking", "ringing", "banding"}
            )
            if record["type"] == "ringing":
                self.assertEqual(record["zone"], C.ZONE_EDGE)
            if record["type"] == "banding":
                self.assertEqual(record["zone"], C.ZONE_DARK_GRADIENT)
            if record["type"] == "blocking":
                self.assertTrue(record["x"] % 8 == 0 or record["y"] % 8 == 0)


class GradingTest(unittest.TestCase):
    def test_grading_and_fallback_reproducible(self):
        truth, negative = generator.load_sample(
            Path(__file__).parent.parent / "samples" / "sample_000_truth.npz",
            Path(__file__).parent.parent / "samples" / "sample_000_neg.png",
        )
        corrected, _, _ = correct_scan(255 - negative, truth)
        from filmarchive.codec import evaluate_all

        results = evaluate_all(corrected, truth["mask"])
        first = grade_results(results, list(C.DEFAULT_CANDIDATES), C.default_thresholds())
        second = grade_results(results, list(C.DEFAULT_CANDIDATES), C.default_thresholds())
        self.assertEqual(
            json.dumps(first, sort_keys=True, default=str),
            json.dumps(second, sort_keys=True, default=str),
        )
        purposes = {entry["combo_id"]: entry["purposes"] for entry in first}
        # 同一组合允许在一种用途合格、另一种不合格
        self.assertIn("jpeg_q95", purposes)


class ValidationTest(unittest.TestCase):
    def test_candidate_out_of_range(self):
        with self.assertRaises(PipelineError) as context:
            validate_candidates(
                [C.EncodingCandidate("bad", C.FORMAT_JPEG, 101)]
            )
        self.assertEqual(context.exception.code, "E_PARAM_OUT_OF_RANGE")

    def test_threshold_missing_zone(self):
        broken = C.ThresholdConfig(
            "broken",
            {
                "archive": C.PurposeThresholds(
                    "archive", {C.ZONE_FACE: C.ZoneRule(30.0, 0.9)}
                )
            },
        )
        with self.assertRaises(PipelineError) as context:
            validate_threshold_config(broken)
        self.assertEqual(context.exception.code, "E_THRESHOLD_MISSING_ZONE")

    def test_missing_gain_truth(self):
        with self.assertRaises(PipelineError) as context:
            validate_truth_shapes({"image_height": 240, "image_width": 320})
        self.assertEqual(context.exception.code, "E_MISSING_GAIN_TRUTH")

    def test_shape_mismatch(self):
        truth, _ = generator.load_sample(
            Path(__file__).parent.parent / "samples" / "sample_000_truth.npz"
        )
        with self.assertRaises(PipelineError) as context:
            validate_image_matches(np.zeros((4, 4, 3), np.uint8), truth)
        self.assertEqual(context.exception.code, "E_SHAPE_MISMATCH")


class EndToEndTest(unittest.TestCase):
    def test_full_run_persists_and_is_atomic(self):
        with tempfile.TemporaryDirectory() as tmp:
            summary = run_pipeline(tmp, count=2)
            db_path = Path(tmp) / "out" / "film_archive.db"
            self.assertTrue(db_path.exists())
            connection = sqlite3.connect(db_path)
            comparison = connection.execute("SELECT COUNT(*) FROM comparison").fetchone()[0]
            verdicts = connection.execute("SELECT COUNT(*) FROM verdicts").fetchone()[0]
            artifacts = connection.execute("SELECT COUNT(*) FROM artifacts").fetchone()[0]
            self.assertEqual(comparison, 2 * len(C.DEFAULT_CANDIDATES))
            self.assertEqual(verdicts, 2 * len(C.DEFAULT_CANDIDATES) * 2)
            self.assertGreater(artifacts, 0)
            stored_version = connection.execute(
                "SELECT threshold_version FROM runs WHERE run_id=?", (summary["run_id"],)
            ).fetchone()[0]
            self.assertEqual(stored_version, C.THRESHOLD_VERSION)
            connection.close()
            self.assertEqual(summary["sample_count"], 2)
            # 无残留临时文件
            self.assertEqual(list(Path(tmp).rglob("*.tmp")), [])


if __name__ == "__main__":
    unittest.main()
