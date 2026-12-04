"""核心链路不变量测试：生成可复现、检测约定、掩码对称、去条纹、修补保持、增量一致、判定逻辑。"""

import os
import sys
import tempfile
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from fabric_inspect.batch import judge_detection
from fabric_inspect.config import PipelineConfig, angle_circular_error
from fabric_inspect.destripe import apply_notch, measure_residuals, to_uint8_range
from fabric_inspect.fourier import analyze_spectrum, period_angle_from_bins
from fabric_inspect.generator import generate_sample, stripe_field, woven_base
from fabric_inspect.inpaint import inpaint_block_match, repair_to_uint8
from fabric_inspect.incremental import IncrementalNotch
from fabric_inspect.notch import build_notch_mask, centers_from_detection, mask_symmetry_error


class TestConvention(unittest.TestCase):
    def test_angle_period_roundtrip(self):
        for ky, kx in [(29, -22), (0, -42), (32, 0), (16, 12), (-20, 26)]:
            t, a = period_angle_from_bins(ky, kx, 512, 512)
            self.assertGreater(t, 5)
            self.assertGreaterEqual(a, 0.0)
            self.assertLess(a, 180.0)
            self.assertAlmostEqual(angle_circular_error(a, (a + 180) % 180), 0.0, places=9)

    def test_detect_bin_aligned_stripe(self):
        rng = np.random.default_rng(0)
        base = woven_base(256, rng)
        for ky, kx in [(15, -11), (0, 21), (20, 0), (-9, 17)]:
            img = np.clip(base + stripe_field(256, ky, kx, 26.0, {2: 9.0}), 0, 255)
            analysis = analyze_spectrum(img, top_k=8, dc_exclude_bins=3)
            main = analysis["main_peak"]
            det_bins = main["signed_bin_offset_yx"]
            self.assertTrue(det_bins == [ky, kx] or det_bins == [-ky, -kx],
                            f"主峰 {det_bins} 应为真值频点或其对称峰 [{ky},{kx}]")
            t_truth, a_truth = period_angle_from_bins(ky, kx, 256, 256)
            self.assertLess(abs(main["period_px"] - t_truth) / t_truth, 1e-4)
            self.assertLess(angle_circular_error(main["angle_deg"], a_truth), 1e-3)


class TestNotch(unittest.TestCase):
    def test_mask_symmetric_and_passband(self):
        h = w = 256
        analysis = analyze_spectrum(
            np.clip(128 + stripe_field(256, 18, -14, 25.0), 0, 255),
            dc_exclude_bins=3)
        centers = centers_from_detection(analysis, (1, 2))
        mask, coverages = build_notch_mask((h, w), centers, radius_bins=3.0)
        self.assertLess(mask_symmetry_error(mask), 1e-12)
        self.assertEqual(float(mask[mask > 0].min()), 1.0)
        self.assertTrue(np.any(mask == 0))
        self.assertGreaterEqual(len(coverages), 4)


class TestDestripe(unittest.TestCase):
    def test_bin_aligned_residual_and_mse(self):
        rng = np.random.default_rng(1)
        base = woven_base(384, rng)
        ky, kx = 21, -16
        fabric = np.clip(np.round(base + stripe_field(384, ky, kx, 26.0, {2: 9.0})),
                         0, 255).astype(np.uint8)
        analysis = analyze_spectrum(fabric, dc_exclude_bins=4)
        centers = centers_from_detection(analysis, (1, 2))
        mask, _ = build_notch_mask((384, 384), centers, radius_bins=3.0)
        out, _, _ = apply_notch(fabric, mask)
        out_u8 = to_uint8_range(out)
        self.assertEqual(out_u8.shape, fabric.shape)
        residual = measure_residuals(fabric.astype(float), out, analysis, (1, 2),
                                     residual_tol_gray=1.0, residual_relative_tol=0.05)
        self.assertTrue(residual["all_suppressed"], residual["warnings"])
        ref = np.clip(np.round(base), 0, 255).astype(np.uint8)
        mse = float(((out_u8.astype(float) - ref.astype(float)) ** 2).mean())
        self.assertLess(mse, 1.0, f"bin-aligned destripe MSE too high: {mse}")

    def test_narrow_notch_offbin_flags_insufficient(self):
        rng = np.random.default_rng(2)
        h = w = 256
        y = np.arange(h)[:, None]
        x = np.arange(w)[None, :]
        phase = 2 * np.pi * (29.4 * y / h + (-22.3) * x / w)
        img = np.clip(128 + 26 * np.cos(phase) + rng.normal(0, 1, (h, w)), 0, 255)
        analysis = analyze_spectrum(img, dc_exclude_bins=3)
        centers = centers_from_detection(analysis, (1,))
        mask, _ = build_notch_mask((h, w), centers, radius_bins=0.0)
        out, _, _ = apply_notch(img, mask)
        residual = measure_residuals(img, out, analysis, (1,),
                                     residual_tol_gray=1.0, residual_relative_tol=0.05)
        self.assertFalse(residual["all_suppressed"])
        self.assertTrue(residual["warnings"])


class TestInpaint(unittest.TestCase):
    def test_outside_preserved_and_stats(self):
        rng = np.random.default_rng(3)
        base = woven_base(256, rng)
        ref = np.clip(np.round(base), 0, 255).astype(np.uint8)
        mask = np.zeros((256, 256), dtype=bool)
        yy, xx = np.mgrid[0:256, 0:256]
        mask |= (xx - 128) ** 2 + (yy - 128) ** 2 <= 22 ** 2
        damaged = ref.copy().astype(float)
        damaged[mask] -= 40
        damaged_u8 = np.clip(np.round(damaged), 0, 255).astype(np.uint8)
        repaired_float, info = inpaint_block_match(damaged_u8, mask, patch=9, stride=3,
                                                   search_radius=60)
        repaired_u8 = repair_to_uint8(repaired_float)
        self.assertTrue(np.array_equal(repaired_u8[~mask], damaged_u8[~mask]))
        self.assertGreater(info["pixels_written"], 0)
        rep_mean = repaired_u8[mask].mean()
        ref_mean = ref[mask].mean()
        self.assertLess(abs(rep_mean - ref_mean), 3.0)
        self.assertLess(abs(repaired_u8[mask].std() - ref[mask].std()), 3.0)


class TestIncremental(unittest.TestCase):
    def test_delta_matches_full_recompute(self):
        rng = np.random.default_rng(4)
        fabric = np.clip(np.round(woven_base(256, rng)
                                  + stripe_field(256, 18, -14, 26.0, {2: 9.0})),
                         0, 255).astype(np.uint8)
        analysis = analyze_spectrum(fabric, dc_exclude_bins=3)
        engine = IncrementalNotch(fabric, analysis, bandwidth=2.0, harmonic_orders=(1,))
        result = engine.update(harmonic_orders=(1, 2), bandwidth=2.0)
        self.assertTrue(result["pixel_comparison_float"]["consistent"])
        self.assertTrue(result["pixel_comparison_uint8"]["identical"])
        result2 = engine.update(bandwidth=3.5, harmonic_orders=(1, 2))
        self.assertTrue(result2["pixel_comparison_float"]["consistent"])


class TestGeneratorAndJudgment(unittest.TestCase):
    def test_generator_reproducible(self):
        with tempfile.TemporaryDirectory() as tmp:
            a = generate_sample("a", os.path.join(tmp, "a"), seed=42, size=128)
            b = generate_sample("b", os.path.join(tmp, "b"), seed=42, size=128)
            self.assertTrue(np.array_equal(a.fabric, b.fabric))
            self.assertTrue(np.array_equal(a.mask, b.mask))
            self.assertEqual(a.params["stripe_truth"]["freq_bins_signed_yx"],
                             b.params["stripe_truth"]["freq_bins_signed_yx"])

    def test_judge_verdicts(self):
        config = PipelineConfig()
        truth = {"stripe_truth": {"period_px": 14.0, "angle_deg": 37.0,
                                  "freq_bins_signed_yx": [29, -22]}}
        good = {"period_px": 14.1, "angle_deg": 37.4, "amplitude_gray": 24.0,
                "signed_bin_offset_yx": [29, -22], "shifted_coord_yx": [285, 234],
                "symmetric_shifted_coord_yx": [227, 278]}
        bad = dict(good, period_px=19.0, angle_deg=80.0)
        self.assertEqual(judge_detection(truth, good, config)["verdict"], "PASS")
        self.assertEqual(judge_detection(truth, bad, config)["verdict"], "MISDETECTED")
        self.assertEqual(judge_detection(truth, None, config, peak_amplitude=0.2)["verdict"],
                         "MISSED")


if __name__ == "__main__":
    unittest.main(verbosity=2)
