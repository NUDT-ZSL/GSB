import unittest

import numpy as np

from puppet_skinning.constants import (
    E_WEIGHT_MISSING_JOINT,
    E_WEIGHT_NEGATIVE,
    E_WEIGHT_ZERO_SUM,
)
from puppet_skinning.weights import normalize_weight_table


class WeightTests(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = [
            [("a", 0.4), ("b", 0.6)],
            [("a", 2.0), ("b", 2.0)],
            [],
            [("a", -0.2), ("b", 0.7)],
            [("a", 0.4), ("ghost", 0.2), ("b", 0.4)],
            [("ghost_unmapped", 1.0)],
            [("ghost2", 0.3), ("a", 0.7)],
        ]
        self.norm = normalize_weight_table(
            self.raw,
            valid_joints={"a", "b"},
            fallback_map={"ghost": "b"},
        )

    def test_raw_sums_and_scale_factors(self) -> None:
        np.testing.assert_allclose(self.norm.raw_sums, [1.0, 4.0, 0.0, 0.5, 1.0, 1.0, 1.0])
        self.assertAlmostEqual(float(self.norm.scale_factors[1]), 0.25)
        self.assertEqual(float(self.norm.scale_factors[2]), 0.0)
        self.assertAlmostEqual(self.norm.normalized_weight_sum(1), 1.0)
        self.assertAlmostEqual(self.norm.normalized_weight_sum(0), 1.0)

    def test_repair_and_bind_pose_rules(self) -> None:
        # negative influence is dropped; remaining b weight is normalized.
        self.assertAlmostEqual(self.norm.normalized_weight_sum(3), 1.0)
        self.assertEqual(self.norm.normalized_weights[3], [("b", 1.0)])
        # explicit fallback: ghost -> b, then normalized.
        self.assertAlmostEqual(self.norm.normalized_weight_sum(4), 1.0)
        self.assertEqual([(b, round(w, 12)) for b, w in self.norm.normalized_weights[4]], [("a", 0.4), ("b", 0.6)])
        # no valid influence remains (and no fallback) -> bind pose.
        self.assertEqual(self.norm.normalized_weights[5], [])
        self.assertTrue(self.norm.bind_pose_mask[5])
        # proportional fallback when no explicit target exists.
        self.assertEqual(
            [(b, round(w, 12)) for b, w in self.norm.normalized_weights[6]],
            [("a", 1.0)],
        )

    def test_degenerate_reason_codes_and_eligibility(self) -> None:
        self.assertEqual(
            self.norm.reason_codes[2],
            [E_WEIGHT_ZERO_SUM],
        )
        self.assertEqual(
            self.norm.reason_codes[3],
            [E_WEIGHT_NEGATIVE],
        )
        self.assertEqual(
            self.norm.reason_codes[4],
            [E_WEIGHT_MISSING_JOINT],
        )
        self.assertEqual(
            self.norm.reason_codes[5],
            [E_WEIGHT_MISSING_JOINT],
        )
        self.assertEqual(self.norm.degenerate_indices, [2, 3, 4, 5, 6])
        self.assertFalse(self.norm.metrics_eligible[3])
        self.assertFalse(self.norm.metrics_eligible[4])
        self.assertTrue(self.norm.metrics_eligible[0])
        self.assertTrue(self.norm.metrics_eligible[1])
        self.assertFalse(self.norm.deformable[2])
        self.assertFalse(self.norm.deformable[5])

    def test_no_invalid_joint_survives_normalization(self) -> None:
        valid = {"a", "b"}
        for influences in self.norm.normalized_weights:
            for bone, _ in influences:
                self.assertIn(bone, valid)
            self.assertAlmostEqual(sum(w for _, w in influences), 1.0 if influences else 0.0)


if __name__ == "__main__":
    unittest.main()

