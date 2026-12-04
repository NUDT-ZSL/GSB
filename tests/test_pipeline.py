"""处理台端到端与逐模块测试，仅依赖 NumPy 与标准库。"""

import unittest

import numpy as np

from jewelbench.acceptance import evaluate
from jewelbench.alpha import accumulate_alpha, estimate_coverage
from jewelbench.config import Config
from jewelbench.diagnostics import per_pixel_diagnostics, replay_consistency
from jewelbench.flatfield import flatfield_correct
from jewelbench.generator import generate_sample
from jewelbench.masks import build_masks
from jewelbench.morphology import distance_to_foreground, edt, gray_closing
from jewelbench.pipeline import Pipeline
from jewelbench.seam import analyze_seams


class TestGenerator(unittest.TestCase):
    def setUp(self):
        self.cfg = Config()
        self.sample = generate_sample(self.cfg)

    def test_shapes_and_dtype(self):
        s = self.sample
        self.assertEqual(s.images.shape, (self.cfg.n_focus, self.cfg.height,
                                          self.cfg.width, 3))
        self.assertTrue(np.issubdtype(s.images.dtype, np.integer))
        self.assertTrue(np.all((s.images >= 0) & (s.images <= 255)))

    def test_replay_byte_identical(self):
        report = replay_consistency(self.cfg)
        self.assertTrue(report["byte_identical"])
        self.assertTrue(all(report["field_equal"].values()))

    def test_injected_defects_exist(self):
        self.assertGreater(int(self.sample.bleed_truth.sum()), 0)
        self.assertGreater(int(self.sample.wrong_order_truth.sum()), 0)
        self.assertGreater(
            int((self.sample.repaint_mask & self.sample.protected_mask).sum()), 0
        )

    def test_protected_covers_bezel(self):
        self.assertTrue(
            np.all(self.sample.protected_mask[self.sample.bezel_mask])
        )


class TestMorphology(unittest.TestCase):
    def test_edt_and_foreground_distance(self):
        mask = np.zeros((10, 10), dtype=bool)
        mask[5, 5] = True
        d = edt(mask)
        self.assertEqual(d[5, 5], 0.0)
        self.assertAlmostEqual(d[5, 7], 2.0)
        df = distance_to_foreground(mask)
        self.assertEqual(df[5, 5], 0.0)
        self.assertAlmostEqual(df[5, 0], 5.0)

    def test_closing_smooths_spots(self):
        rng = np.random.default_rng(0)
        img = rng.normal(128, 5, size=(40, 40))
        closed = gray_closing(img, 5)
        self.assertEqual(closed.shape, img.shape)


class TestFlatField(unittest.TestCase):
    def test_nonuniformity_drops_and_peak_capped(self):
        cfg = Config()
        s = generate_sample(cfg)
        valid = s.facet_mask | s.bezel_mask
        for k in range(cfg.n_focus):
            r = flatfield_correct(s.images[k], cfg, valid, s.gain_truth_peak)
            self.assertLess(r.nu_after, r.nu_before)
            self.assertLessEqual(r.gain_peak, s.gain_truth_peak * 1.2 + 1e-9)
            self.assertEqual(r.corrected.dtype, np.uint8)


class TestMasks(unittest.TestCase):
    def test_overlap_report(self):
        s = generate_sample(Config())
        report = build_masks(s)
        self.assertEqual(report.overlap_count, report.overlap_positions.shape[0])
        self.assertGreater(report.overlap_count, 0)
        self.assertIsNotNone(report.repaint_bbox)
        self.assertGreater(report.repaint_area, 0)
        self.assertGreater(report.protected_area, 0)


class TestAlpha(unittest.TestCase):
    def test_alpha_range_monotonic_and_protected_clear(self):
        cfg = Config()
        s = generate_sample(cfg)
        coverage, _ = estimate_coverage(s, s.images[cfg.n_focus // 2])
        result = accumulate_alpha(s, coverage)
        alpha = result.alpha
        self.assertTrue(np.all(alpha >= 0.0) and np.all(alpha <= 1.0))
        # 存在次像素过渡值
        self.assertGreater(int(((alpha > 0) & (alpha < 1)).sum()), 0)
        # 外部衰减随距离单调不增
        dist = distance_to_foreground(s.repaint_mask)
        outside = (~s.repaint_mask) & (alpha > 0)
        means = [
            alpha[outside & (dist == b)].mean()
            for b in range(1, cfg.brush_radius + 1)
            if (outside & (dist == b)).any()
        ]
        self.assertTrue(all(means[i] >= means[i + 1] - 1e-9
                            for i in range(len(means) - 1)))


class TestCompositeAndSeam(unittest.TestCase):
    def setUp(self):
        self.pipe = Pipeline(Config())
        self.result = self.pipe.run_full()

    def test_protection_and_oob(self):
        s = self.result.sample
        comp = self.result.focus_results[0].composite_result
        self.assertTrue(np.all(comp.alpha_effective[s.protected_mask] == 0.0))
        overlap = np.argwhere(s.repaint_mask & s.protected_mask)
        oob = {tuple(p) for p in comp.out_of_bounds}
        self.assertTrue(all(tuple(p) in oob for p in overlap))

    def test_seam_attribution_three_classes(self):
        attr = self.result.focus_results[0].seam.attribution
        for label in ("coverage_estimation_error", "composite_order_error",
                      "flatfield_residual"):
            self.assertGreater(int((attr == label).sum()), 0, label)
        over = self.result.focus_results[0].seam.over_limit_segments
        self.assertGreater(over.size, 0)

    def test_diagnostics_bbox(self):
        d = per_pixel_diagnostics(self.result, 0)
        self.assertEqual(d["alpha"].shape, d["coverage_estimate"].shape)
        self.assertEqual(d["alpha"].shape, d["attribution"].shape)


class TestIncremental(unittest.TestCase):
    def test_incremental_matches_full(self):
        pipe = Pipeline(Config())
        pipe.run_full()
        pipe.mark_mask_changed()
        pipe.run_incremental()
        verify = pipe.verify_incremental()
        self.assertTrue(verify["all_consistent"])
        self.assertIsNone(verify["first_diff"])

    def test_gain_change_marks_all_focus(self):
        pipe = Pipeline(Config())
        pipe.run_full()
        pipe.mark_gain_changed()
        _, info = pipe.run_incremental()
        self.assertEqual(info["recomputed_focus"], list(range(Config().n_focus)))

    def test_mask_change_reuses_unaffected_focus(self):
        pipe = Pipeline(Config())
        pipe.run_full()
        pipe.mark_mask_changed(focus_range=range(1, 3))
        _, info = pipe.run_incremental()
        self.assertEqual(info["recomputed_focus"], [1, 2])
        self.assertEqual(info["reused_focus"], [0, 3])
        verify = pipe.verify_incremental()
        self.assertTrue(verify["all_consistent"])


class TestAcceptance(unittest.TestCase):
    def test_all_acceptance_checks_pass(self):
        pipe = Pipeline(Config())
        result = pipe.run_full()
        report = evaluate(result)
        self.assertTrue(report["passed"], [c["name"] for c in report["checks"]
                                            if not c["passed"]])


if __name__ == "__main__":
    unittest.main()
