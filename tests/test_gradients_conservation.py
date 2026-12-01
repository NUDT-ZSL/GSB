"""Requirement 6/7: gradient routing, overlap accumulation and E_GRAD."""

import json
import os
import sys
import unittest

import numpy as np

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.config import PoolConfig
from dentalpool.conservation import check_conservation
from dentalpool.engine import run_pipeline
from dentalpool.errors import GradientConservationError
from dentalpool.gradients import allocate_pool_gradients
from dentalpool.meshio import load_dataset, load_mesh
from dentalpool.pooling import avg_pool, max_pool
from dentalpool.windows import build_windows

DATA = os.path.join(ROOT, "data")
MANIFEST = os.path.join(DATA, "inputs_manifest.json")
SYNTH = os.path.join(DATA, "synthetic", "overlap_windows.npz")


def _synth_config(**overrides):
    with open(os.path.join(DATA, "config", "overlap_config.json"),
              encoding="utf-8") as handle:
        raw = json.load(handle)
    raw.update(overrides)
    return PoolConfig(**{k: v for k, v in raw.items()
                        if k in PoolConfig.__dataclass_fields__})


class TestGradientAllocation(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.mesh, _m, _d = load_dataset(MANIFEST)
        cls.synth = load_mesh(SYNTH)
        cls.cfg = _synth_config()

    def test_max_routes_full_gradient_to_response(self):
        mesh = self.synth
        blocks = build_windows(mesh.n_vertices, 4, 3)
        max_res = max_pool(mesh.features, blocks)
        g_p = np.arange(4 * 2, dtype=np.float64).reshape(4, 2) + 1.0
        grad = allocate_pool_gradients(g_p, "max", max_res, blocks, mesh.n_vertices)
        # Each window-channel mass is recorded in full on its response vertex;
        # overlapping response vertices accumulate across windows.
        expected = np.zeros((mesh.n_vertices, 2), dtype=np.float64)
        for k in range(4):
            for d in range(2):
                v = int(max_res.response_index[k, d])
                expected[v, d] += g_p[k, d]
        for k, record in enumerate(grad.sources):
            routed = {
                allocation["vertex"]: list(zip(allocation["columns"],
                                                allocation["values"]))
                for allocation in record["allocations"]
            }
            for d in range(2):
                v = int(max_res.response_index[k, d])
                self.assertIn((d, float(g_p[k, d])), routed[v])
        np.testing.assert_allclose(grad.grad_vertices, expected)
        # Ledger sums equal pooled gradient sums per window.
        np.testing.assert_allclose(grad.ledger_window_sums, g_p.sum(axis=1))

    def test_avg_splits_by_weights_and_overlap_accumulates(self):
        mesh = self.synth
        blocks = build_windows(mesh.n_vertices, 4, 3)
        avg_res = avg_pool(mesh.features, blocks)
        g_p = np.ones((4, 2))
        grad = allocate_pool_gradients(g_p, "avg", avg_res, blocks, mesh.n_vertices)
        # Each member of a full window receives 1/4 per channel; tail W3 m=2
        # receives 1/2 per channel.
        np.testing.assert_allclose(grad.grad_vertices[0], np.full(2, 0.25))
        np.testing.assert_allclose(grad.grad_vertices[10], np.full(2, 0.5))
        # Vertex 3 belongs to W0 and W1 (both full): accumulates 0.25+0.25.
        np.testing.assert_allclose(grad.grad_vertices[3], np.full(2, 0.5))
        # Vertex 9 belongs to W2 (full, 1/4) and W3 (tail, 1/2): 0.75.
        np.testing.assert_allclose(grad.grad_vertices[9], np.full(2, 0.75))
        np.testing.assert_allclose(grad.ledger_window_sums, np.full(4, 2.0))

    def test_end_to_end_conservation_passes_on_correct_run(self):
        for mesh, cfg in ((self.mesh, PoolConfig()), (self.synth, self.cfg)):
            with self.subTest(mesh=mesh.name):
                result = run_pipeline(mesh, cfg)
                for pt, report in result.arrays["conservation"].items():
                    self.assertEqual(report["status"], "E_OK",
                                     msg=f"{pt}: {report['violations']}")
                    self.assertLess(abs(report["total_residual"]), cfg.tolerance)
                    self.assertEqual(
                        sum(1 for vc in report["vertex_checks"] if vc["ok"]),
                        mesh.n_vertices,
                    )

    def test_sources_preserve_each_window_allocation(self):
        result = run_pipeline(self.synth, self.cfg)
        for pt, grad in result.arrays["gradient_results"].items():
            self.assertEqual(len(grad.sources), 4)
            for record in grad.sources:
                self.assertIn("window_id", record)
                self.assertIn("allocations", record)
                self.assertGreater(len(record["allocations"]), 0)


class TestConservationFaultDrill(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.synth = load_mesh(SYNTH)

    def test_avg_zero_pad_fault_raises_E_GRAD_with_window_type_residual(self):
        cfg = _synth_config(fault_mode="avg_zero_pad")
        with self.assertRaises(GradientConservationError) as ctx:
            run_pipeline(self.synth, cfg)
        self.assertEqual(ctx.exception.code, "E_GRAD")
        report = ctx.exception.details["conservation"]
        violations = report["violations"]
        tail = [v for v in violations
                if v["kind"] == "pool_allocation_sum"
                and v["window_id"] == 3 and v["pool_type"] == "avg"]
        self.assertEqual(len(tail), 1)
        g_p_w3 = None
        # Reconstruct the expected residual sign/magnitude from a clean run's gP.
        clean = run_pipeline(self.synth, _synth_config())
        g_p_w3 = clean.arrays["grad_pooled"]["avg"][3].sum()
        # Wrong weights 1/W=1/4 over m=2 members -> allocated = 0.5 * gP.
        expected_residual = g_p_w3 - 0.5 * g_p_w3
        self.assertAlmostEqual(tail[0]["residual"], expected_residual, places=10)
        self.assertGreater(abs(tail[0]["residual"]), 0.1)
        self.assertEqual(tail[0]["tolerance"], 1e-10)

    def test_overwrite_overlap_fault_flags_overlap_vertices(self):
        cfg = _synth_config(fault_mode="overwrite_overlap")
        with self.assertRaises(GradientConservationError) as ctx:
            run_pipeline(self.synth, cfg)
        report = ctx.exception.details["conservation"]
        hit_vertices = {
            v.get("vertex") for v in report["violations"]
            if v["kind"] == "overlap_accumulation"
        }
        # Synthetic overlap vertices are v3 (W0/W1), v6 (W1/W2), v9 (W2/W3).
        self.assertTrue({3, 6, 9}.issubset(hit_vertices))

    def test_cli_fault_exit_code_is_E_GRAD(self):
        from dentalpool.cli import main as cli_main

        rc = cli_main([
            "run", "--manifest", MANIFEST,
            "--inject-fault", "avg_zero_pad",
            "--runs-dir", "/tmp/dentalpool-test-runs",
        ])
        self.assertEqual(rc, 5)

    def test_checker_reports_per_vertex_rows(self):
        mesh = self.synth
        cfg = _synth_config()
        result = run_pipeline(mesh, cfg)
        g_p = result.arrays["grad_pooled"]["avg"]
        grad = result.arrays["gradient_results"]["avg"]
        report = check_conservation(g_p, grad, tolerance=1e-10,
                                   upstream_grad=result.arrays["upstream_grad"])
        self.assertEqual(len(report["vertex_checks"]), 11)
        self.assertTrue(all(row["ok"] for row in report["vertex_checks"]))
        self.assertIsNotNone(report["upsample_layer"])
        self.assertTrue(report["upsample_layer"]["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
