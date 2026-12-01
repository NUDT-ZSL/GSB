"""Acceptance core: vectorized pooling vs the independent per-vertex reference."""

import os
import sys
import unittest
import json

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.config import PoolConfig
from dentalpool.engine import run_pipeline
from dentalpool.meshio import load_dataset, load_mesh
from dentalpool.reference import reference_pipeline

DATA = os.path.join(ROOT, "data")
MANIFEST = os.path.join(DATA, "inputs_manifest.json")
SYNTH = os.path.join(DATA, "synthetic", "overlap_windows.npz")


def _overlap_config():
    with open(os.path.join(DATA, "config", "overlap_config.json"),
              encoding="utf-8") as handle:
        raw = json.load(handle)
    return PoolConfig(**{k: v for k, v in raw.items()
                        if k in PoolConfig.__dataclass_fields__})


def assert_run_matches_reference(testcase, mesh, config):
    result = run_pipeline(mesh, config)
    arrays = result.arrays
    g_u = arrays["upstream_grad"]
    ref = reference_pipeline(
        mesh.features,
        config.window_size,
        config.stride,
        pool_types=config.pool_types,
        coordinate_mode=config.coordinate_mode,
        clamp_edges=config.clamp_edges,
        upstream_grad=g_u,
        priority=config.pool_type_priority,
    )

    if "max" in config.pool_types:
        max_res = arrays["max_result"]
        np.testing.assert_allclose(
            max_res.values, ref["max_values"], atol=1e-12,
            err_msg="max values mismatch",
        )
        np.testing.assert_array_equal(
            max_res.response_index, ref["max_response"],
            err_msg="max response indices mismatch (tie rule?)",
        )
        np.testing.assert_allclose(
            arrays["upsampled"]["max"], ref["upsample"]["max"], atol=1e-12,
        )
        np.testing.assert_allclose(
            arrays["gradient_results"]["max"].grad_vertices,
            ref["grad_vertices"]["max"], atol=1e-10,
        )

    if "avg" in config.pool_types:
        avg_res = arrays["avg_result"]
        np.testing.assert_allclose(
            avg_res.values, ref["avg_values"], atol=1e-12,
            err_msg="avg values mismatch",
        )
        for k, weights in enumerate(avg_res.weights):
            np.testing.assert_allclose(
                weights, np.asarray(ref["avg_weights"][k]), atol=1e-14,
            )
        np.testing.assert_allclose(
            arrays["upsampled"]["avg"], ref["upsample"]["avg"], atol=1e-12,
        )
        np.testing.assert_allclose(
            arrays["gradient_results"]["avg"].grad_vertices,
            ref["grad_vertices"]["avg"], atol=1e-10,
        )

    core_owner = {
        vr["vertex"]: vr["attributed_window"]
        for vr in result.record["attribution"]["vertex_reports"]
    }
    ref_owner = {
        v: (w if w >= 0 else None)
        for v, w in ref["attribution"]["attributed_window"].items()
    }
    testcase.assertEqual(core_owner, ref_owner)
    return result


class TestPoolingAgainstReference(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh, _manifest, _dir = load_dataset(MANIFEST)
        cls.synth = load_mesh(SYNTH)

    def test_default_config_matches_reference(self):
        assert_run_matches_reference(self, self.mesh, PoolConfig())

    def test_parameter_sets_match_reference(self):
        param_sets = [
            dict(window_size=6, stride=4, coordinate_mode="start_grid"),
            dict(window_size=10, stride=3, coordinate_mode="window_center"),
            dict(window_size=5, stride=7, coordinate_mode="start_grid"),
            dict(window_size=3, stride=2, coordinate_mode="window_center"),
            dict(window_size=8, stride=4, pool_types=["max"]),
            dict(window_size=8, stride=4, pool_types=["avg"]),
            dict(window_size=1, stride=1),
            dict(window_size=30, stride=8),
        ]
        for overrides in param_sets:
            with self.subTest(overrides=overrides):
                cfg = PoolConfig(**{
                    **PoolConfig().__dict__, **overrides,
                })
                assert_run_matches_reference(self, self.mesh, cfg)

    def test_synthetic_overlap_matches_reference(self):
        cfg = _overlap_config()
        assert_run_matches_reference(self, self.synth, cfg)

    def test_max_tie_breaks_to_smallest_vertex(self):
        cfg = _overlap_config()
        result = run_pipeline(self.synth, cfg)
        response = result.arrays["max_result"].response_index
        # W0: col1 tie value 7 at v3 only within [0,4); W1 col1 tie v3/v4 -> v3;
        # W3 col1 tie v9/v10 in tail -> smallest v9.
        np.testing.assert_array_equal(
            response,
            np.array([[2, 3], [5, 3], [7, 9], [10, 9]], dtype=np.int64),
        )
        # Tie columns are reported per window.
        tie_columns = result.arrays["max_result"].tie_columns
        self.assertIn(1, tie_columns[1])  # W1 col1 tie v3/v4
        self.assertIn(1, tie_columns[3])  # W3 tail col1 tie v9/v10

    def test_deterministic_repeat_runs(self):
        cfg = PoolConfig()
        first = run_pipeline(self.mesh, cfg)
        second = run_pipeline(self.mesh, cfg)
        np.testing.assert_array_equal(
            first.arrays["max_result"].response_index,
            second.arrays["max_result"].response_index,
        )
        np.testing.assert_allclose(
            first.arrays["max_result"].values,
            second.arrays["max_result"].values,
        )

    def test_tail_block_uses_real_count_no_zero_pad(self):
        result = run_pipeline(self.mesh, PoolConfig())
        record = result.record
        windows = record["windows"]
        self.assertEqual(len(windows), 7)
        tail = windows[-1]
        self.assertTrue(tail["is_tail"])
        self.assertEqual(tail["window_id"], 6)
        self.assertEqual(tail["coverage_range"], "v24..v29")
        self.assertEqual(tail["count"], 6)
        avg_windows = record["pooling"]["avg"]["windows"]
        tail_weights = avg_windows[-1]["contribution_weights"]
        self.assertEqual(len(tail_weights), 6)
        np.testing.assert_allclose(tail_weights, np.full(6, 1.0 / 6))
        self.assertAlmostEqual(sum(tail_weights), 1.0)
        # Full windows keep 1/8 weights.
        self.assertTrue(all(abs(w - 0.125) < 1e-12
                            for w in avg_windows[0]["contribution_weights"]))

    def test_gap_config_reports_uncovered_vertices(self):
        cfg = PoolConfig(window_size=5, stride=7)
        result = run_pipeline(self.mesh, cfg)
        attr = result.record["attribution"]
        self.assertEqual(
            attr["uncovered_vertex_indices"],
            [5, 6, 12, 13, 19, 20, 26, 27],
        )
        for vr in attr["vertex_reports"]:
            if vr["uncovered"]:
                self.assertIsNone(vr["attributed_window"])
                self.assertEqual(vr["rule_decision"], "no_coverage")


if __name__ == "__main__":
    unittest.main(verbosity=2)
