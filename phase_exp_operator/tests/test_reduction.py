import math
import unittest

import numpy as np

from _path import ROOT  # noqa: F401  (sys.path setup)
from phase_exp.constants import CW_PI_OVER_2_TERMS
from phase_exp.reduction import cody_waite_reduce


class TestCodyWaiteReduction(unittest.TestCase):
    def test_integer_period_phases_collapse_to_quadrant_zero(self):
        ks = list(range(-4, 5))
        phases = np.asarray([k * (2.0 * math.pi) for k in ks], dtype=np.float64)
        red = cody_waite_reduce(phases, cw_terms=3)

        np.testing.assert_array_equal(red.quadrant, np.zeros(len(ks), dtype=np.int64))
        np.testing.assert_array_equal(red.q, 4 * np.asarray(ks, dtype=np.int64))
        self.assertLess(float(np.max(np.abs(red.cw_residual))), 1e-14)
        np.testing.assert_array_equal(red.sin_sign, np.ones(len(ks)))
        np.testing.assert_array_equal(red.cos_sign, np.ones(len(ks)))
        self.assertEqual(red.cw_term_count, 3)
        self.assertEqual(len(red.cw_terms), 3)

    def test_exact_quadrant_boundaries_signs(self):
        ms = list(range(-8, 9))
        phases = np.asarray([m * (math.pi / 2.0) for m in ms], dtype=np.float64)
        red = cody_waite_reduce(phases, cw_terms=2)

        expected_quad = np.mod(np.asarray(ms, dtype=np.int64), 4)
        np.testing.assert_array_equal(red.quadrant, expected_quad)
        self.assertLess(float(np.max(np.abs(red.cw_residual))), 1e-14)

        # 手工核对四个象限的符号因子
        by_quad = {}
        for i, m in enumerate(ms):
            by_quad[int(expected_quad[i])] = (
                float(red.sin_sign[i]),
                float(red.cos_sign[i]),
                bool(red.sin_from_cos[i]),
            )
        self.assertEqual(by_quad[0], (1.0, 1.0, False))
        self.assertEqual(by_quad[1], (1.0, -1.0, True))
        self.assertEqual(by_quad[2], (-1.0, -1.0, False))
        self.assertEqual(by_quad[3], (-1.0, 1.0, True))

    def test_reduced_angle_stays_in_small_interval(self):
        rng = np.random.default_rng(42)
        phases = rng.uniform(-30.0, 30.0, size=2000)
        red = cody_waite_reduce(phases, cw_terms=3)
        self.assertTrue(np.all(np.abs(red.reduced_angle) <= math.pi / 4 + 1e-10))

    def test_large_phase_reduction_remains_bounded(self):
        phases = np.asarray([0.0, 100.0, -100.0, 999.0, -999.0])
        red = cody_waite_reduce(phases, cw_terms=3)
        self.assertTrue(np.all(np.abs(red.reduced_angle) <= math.pi / 4 + 1e-9))

    def test_term_count_switch_changes_expansion(self):
        phases = np.asarray([7.0 * math.pi, -3.0 * math.pi / 2.0])
        r1 = cody_waite_reduce(phases, cw_terms=1)
        r3 = cody_waite_reduce(phases, cw_terms=3)
        self.assertEqual(r1.cw_term_count, 1)
        self.assertEqual(r3.cw_term_count, 3)
        self.assertEqual(r1.cw_terms, CW_PI_OVER_2_TERMS[:1])
        # 两种展开都把相位折进小角度区间
        self.assertTrue(np.all(np.abs(r1.reduced_angle) <= math.pi / 4 + 1e-12))
        self.assertTrue(np.all(np.abs(r3.reduced_angle) <= math.pi / 4 + 1e-12))

    def test_invalid_term_count_raises(self):
        with self.assertRaises(ValueError):
            cody_waite_reduce(np.asarray([1.0]), cw_terms=4)


if __name__ == "__main__":
    unittest.main()
