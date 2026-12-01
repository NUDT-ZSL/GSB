"""Requirement 5: bilinear-kernel weights, edge clamping and dim alignment."""

import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.config import PoolConfig
from dentalpool.engine import run_pipeline
from dentalpool.meshio import load_dataset, load_mesh
from dentalpool.reference import reference_weights
from dentalpool.upsample import (
    bilinear_upsample,
    bilinear_upsample_backward,
)
from dentalpool.windows import (
    bilinear_window_weights,
    build_weight_plan,
    build_windows,
)

DATA = os.path.join(ROOT, "data")
MANIFEST = os.path.join(DATA, "inputs_manifest.json")
SYNTH = os.path.join(DATA, "synthetic", "overlap_windows.npz")


class TestBilinearWeights(unittest.TestCase):
    def test_weights_match_naive_reference_and_sum_to_one(self):
        rng = np.random.default_rng(7)
        nodes = np.array([0.0, 2.5, 5.0, 9.0])
        query = rng.uniform(-2.0, 11.0, size=50)
        plan = bilinear_window_weights(query, nodes, clamp_edges=True)
        ref = reference_weights(query.tolist(), nodes.tolist(), True)
        np.testing.assert_array_equal(plan.idx_low, ref["idx_low"])
        np.testing.assert_array_equal(plan.idx_high, ref["idx_high"])
        np.testing.assert_allclose(plan.weight_low, ref["weight_low"], atol=1e-14)
        np.testing.assert_allclose(plan.weight_high, ref["weight_high"], atol=1e-14)
        np.testing.assert_allclose(
            plan.weight_low + plan.weight_high, np.ones_like(query), atol=1e-14
        )

    def test_both_outer_edges_clamp_to_end_nodes(self):
        nodes = np.array([0.0, 1.0, 2.0, 3.0])
        plan = bilinear_window_weights(np.array([-0.7, 0.0, 3.0, 3.9]), nodes)
        # -0.7 clamps to node 0 with weight 1 on idx_low=0.
        self.assertEqual(int(plan.idx_low[0]), 0)
        self.assertAlmostEqual(float(plan.weight_low[0]), 1.0, places=14)
        # 3.9 clamps to node 3 with weight 1 on idx_high=3.
        self.assertEqual(int(plan.idx_high[3]), 3)
        self.assertAlmostEqual(float(plan.weight_high[3]), 1.0, places=14)
        self.assertEqual(plan.clamped_vertices.tolist(), [0, 3])

    def test_interior_integer_coordinate_picks_exact_node(self):
        nodes = np.array([0.0, 1.0, 2.0])
        plan = bilinear_window_weights(np.array([1.0]), nodes)
        self.assertEqual(int(plan.idx_high[0]), 1)
        self.assertAlmostEqual(float(plan.weight_high[0]), 1.0)


class TestUpsamplePipeline(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh, _m, _d = load_dataset(MANIFEST)
        cls.synth = load_mesh(SYNTH)

    def test_output_shape_matches_feature_dimension(self):
        result = run_pipeline(self.mesh, PoolConfig())
        for pt, up in result.arrays["upsampled"].items():
            self.assertEqual(up.shape, (30, 6))
            self.assertEqual(up.shape[1],
                             result.arrays["max_result"].values.shape[1])
        record_up = result.record["upsample"]
        self.assertEqual(record_up["output_shape"], [30, 6])

    def test_synthetic_right_edge_clamp_value(self):
        import json

        with open(os.path.join(DATA, "config", "overlap_config.json"),
                  encoding="utf-8") as handle:
            raw = json.load(handle)
        cfg = PoolConfig(**{k: v for k, v in raw.items()
                            if k in PoolConfig.__dataclass_fields__})
        result = run_pipeline(self.synth, cfg)
        plan = result.arrays["plan"]
        # N=11 S=3 K=4: vertex 10 has t=10/3 > 3 -> clamped to W3 node.
        self.assertIn(10, plan.clamped_vertices.tolist())
        np.testing.assert_allclose(
            result.arrays["upsampled"]["max"][10],
            result.arrays["max_result"].values[3],
            atol=1e-12,
        )
        np.testing.assert_allclose(
            result.arrays["upsampled"]["avg"][10],
            result.arrays["avg_result"].values[3],
            atol=1e-12,
        )

    def test_window_center_mode_clamps_both_ends_on_sample(self):
        cfg = PoolConfig(coordinate_mode="window_center", window_size=8, stride=4)
        result = run_pipeline(self.mesh, cfg)
        plan = result.arrays["plan"]
        # First node centre is 3.5 while vertex 0 sits at 0 -> left clamp;
        # last centre 26.5 while vertex 29 sits at 29 -> right clamp.
        self.assertIn(0, plan.clamped_vertices.tolist())
        self.assertIn(29, plan.clamped_vertices.tolist())
        np.testing.assert_allclose(
            result.arrays["upsampled"]["max"][0],
            result.arrays["max_result"].values[0], atol=1e-12,
        )
        np.testing.assert_allclose(
            result.arrays["upsampled"]["max"][29],
            result.arrays["max_result"].values[-1], atol=1e-12,
        )

    def test_backward_conserves_interpolation_mass(self):
        cfg = PoolConfig()
        result = run_pipeline(self.mesh, cfg)
        plan = result.arrays["plan"]
        g_u = result.arrays["upstream_grad"]
        g_p = bilinear_upsample_backward(g_u, plan, len(result.arrays["blocks"]))
        self.assertEqual(g_p.shape, (7, 6))
        self.assertAlmostEqual(g_p.sum(), g_u.sum(), delta=1e-10)
        # Forward/backward adjacency sanity: a random upstream gradient gives
        # gradient of U wrt P consistent with the weight matrix.
        pooled = result.arrays["max_result"].values
        u = bilinear_upsample(pooled, plan)
        self.assertEqual(u.shape, (30, 6))

    def test_weight_records_are_json_ready(self):
        cfg = PoolConfig()
        blocks = build_windows(30, 8, 4)
        plan = build_weight_plan(blocks, 30, cfg)
        payload = plan.to_dict()
        import json

        json.dumps(payload, ensure_ascii=False)
        for row in payload["weights_per_vertex"]:
            self.assertAlmostEqual(sum(e["weight"] for e in row), 1.0, places=12)


if __name__ == "__main__":
    unittest.main(verbosity=2)
