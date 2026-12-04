import unittest

import numpy as np

from puppet_skinning.generator import make_sample, verify_rigid_cases
from puppet_skinning.weights import normalize_weight_table


class GeneratorTests(unittest.TestCase):
    def test_fixed_seed_is_reproducible(self) -> None:
        a = make_sample(seed=1234)
        b = make_sample(seed=1234)
        self.assertEqual(a.sample_id, b.sample_id)
        np.testing.assert_array_equal(a.vertices, b.vertices)
        np.testing.assert_array_equal(a.triangles, b.triangles)
        self.assertEqual(a.weights, b.weights)
        c = make_sample(seed=1235)
        self.assertNotEqual(a.sample_id, c.sample_id)

    def test_mesh_and_ring_invariants(self) -> None:
        sample = make_sample(seed=20260214)
        self.assertEqual(sample.vertex_count, 210)
        self.assertEqual(sample.triangle_count, 416)
        self.assertEqual(len(sample.rings), 13)
        self.assertTrue(np.all(sample.triangles >= 0))
        self.assertTrue(np.all(sample.triangles < sample.vertex_count))
        self.assertEqual(sample.twist_pair, ("upper_arm", "forearm"))
        # Every ring vertex is referenced by the tube triangles.
        referenced = set(int(i) for i in sample.triangles.reshape(-1))
        for ring in sample.rings:
            self.assertTrue(set(ring.vertex_indices).issubset(referenced))

    def test_rigid_truth_cases_pass(self) -> None:
        sample = make_sample(seed=20260214)
        reports = verify_rigid_cases(sample.rigid_cases)
        self.assertEqual(len(reports), 4)
        for report in reports:
            self.assertTrue(report["ok"], report)
            self.assertLessEqual(float(report["max_position_error"]), 1e-9)
            self.assertLessEqual(float(report["max_normal_error"]), 1e-9)

    def test_sample_contains_weight_and_removed_joint_anomalies(self) -> None:
        sample = make_sample(seed=20260214)
        raw_sums = np.array([sample.raw_weight_sum(i) for i in range(sample.vertex_count)])
        self.assertGreater(int(np.count_nonzero(np.abs(raw_sums - 1.0) > 1e-9)), 0)
        fallback = {
            k: (v.get("fallback") if isinstance(v, dict) else None)
            for k, v in sample.removed_joints.items()
        }
        norm = normalize_weight_table(sample.weights, sample.bones.keys(), fallback)
        reasons = {reason for entry in norm.degenerate_vertices for reason in entry.reason_codes}
        self.assertIn("E_WEIGHT_ZERO_SUM", reasons)
        self.assertIn("E_WEIGHT_NEGATIVE", reasons)
        self.assertIn("E_WEIGHT_MISSING_JOINT", reasons)
        self.assertGreaterEqual(len(norm.degenerate_vertices), 4)

    def test_frame_zero_is_bind_restatement(self) -> None:
        sample = make_sample(seed=20260214)
        frame = sample.frames[0]
        self.assertEqual(frame.twist_angle_deg, 0.0)
        self.assertEqual(frame.translations["shoulder"].tolist(), [-1.0, 0.0, 0.0])
        self.assertEqual(frame.translations["forearm"].tolist(), [1.0, 0.0, 0.0])


if __name__ == "__main__":
    unittest.main()

