import math
import tempfile
import unittest
from pathlib import Path

import numpy as np

from _path import ROOT  # noqa: F401
from phase_exp.generator import generate_dataset
from phase_exp.io_csv import load_dataset
from phase_exp.pipeline import evaluate_combo
from phase_exp.reduction import cody_waite_reduce
from phase_exp.reference import reference_complex_exp
from phase_exp.validation import validate_dataset


def _small_graph(tmp: Path, seed: int = 11):
    generate_dataset(
        tmp,
        seed=seed,
        n_normal=400,
        n_boundary=60,
        n_period=45,
        n_nodes=12,
    )
    dataset = load_dataset(tmp)
    graph = validate_dataset(dataset)
    assert not graph.issues
    return graph


class TestChunkedOperator(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.tmp = Path(cls._tmp.name)
        cls.graph = _small_graph(cls.tmp)
        cls.reduction = cody_waite_reduce(cls.graph.phases, cw_terms=3)
        cls.ref_re, cls.ref_im = reference_complex_exp(cls.graph.phases)

    @classmethod
    def tearDownClass(cls):
        cls._tmp.cleanup()

    def test_reference_matches_direct_libm_calls(self):
        np.testing.assert_array_equal(self.ref_re, np.cos(self.graph.phases))
        np.testing.assert_array_equal(self.ref_im, np.sin(self.graph.phases))

    def test_accuracy_improves_with_table_bits(self):
        c5 = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                            5, 32, 1e-8)
        c8 = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                            8, 32, 1e-8)
        c12 = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                             12, 32, 1e-8)
        self.assertGreater(c5.max_abs_err, 1e-8)
        self.assertLess(c8.max_abs_err, 1e-10)
        self.assertLess(c12.max_abs_err, 1e-14)
        self.assertGreater(c5.max_abs_err, c8.max_abs_err)
        self.assertGreater(c8.max_abs_err, c12.max_abs_err)

    def test_period_samples_match_reference_tightly(self):
        combo = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                               8, 32, 1e-8)
        kinds = np.asarray(self.graph.kinds)
        period_mask = kinds == "period"
        self.assertTrue(period_mask.any())
        self.assertLess(
            float(np.max(combo.errors.abs_err_complex[period_mask])), 1e-12
        )

    def test_quadrant_angles_hand_cases(self):
        angles = np.asarray(
            [0.0, math.pi / 2, math.pi, 3 * math.pi / 2,
             -math.pi / 2, -math.pi, 2 * math.pi, -2 * math.pi,
             math.pi / 4, -math.pi / 4],
            dtype=np.float64,
        )
        red = cody_waite_reduce(angles, cw_terms=3)
        ref_re, ref_im = reference_complex_exp(angles)
        graph_like = _GraphLite(angles)
        combo = evaluate_combo(graph_like, red, ref_re, ref_im, 10, 4, 1e-8)
        self.assertLess(combo.max_abs_err, 1e-12)

    def test_block_partition_and_indices(self):
        combo = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                                8, 37, 1e-8)
        self.assertEqual(combo.n_blocks, (self.graph.n_edges + 36) // 37)
        total = sum(c.edge_count for c in combo.chunks)
        self.assertEqual(total, self.graph.n_edges)
        self.assertEqual(combo.coverage["blocks_partition_edges"], True)
        self.assertTrue(combo.coverage["lut_index_in_range"])
        for chunk in combo.chunks:
            self.assertEqual(len(chunk.edge_ids), chunk.edge_count)
            self.assertTrue(np.all(np.isfinite(chunk.corr_sin)))
            self.assertTrue(np.all(np.isfinite(chunk.corr_cos)))
            self.assertTrue(np.all(np.isfinite(chunk.approx_re)))
            self.assertTrue(np.all(np.isfinite(chunk.approx_im)))

    def test_chunk_size_does_not_change_numerics(self):
        c16 = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                             8, 16, 1e-8)
        c256 = evaluate_combo(self.graph, self.reduction, self.ref_re, self.ref_im,
                              8, 256, 1e-8)
        np.testing.assert_allclose(c16.approx_re, c256.approx_re, rtol=0, atol=0)
        np.testing.assert_allclose(c16.approx_im, c256.approx_im, rtol=0, atol=0)
        self.assertEqual(c16.max_abs_err, c256.max_abs_err)


class _GraphLite:
    """evaluate_combo 只用到 edge_ids / n_edges / kinds / orig_indices。"""

    def __init__(self, phases: np.ndarray):
        self.phases = phases
        self.n_edges = int(phases.shape[0])
        self.edge_ids = [f"E{i + 1:06d}" for i in range(self.n_edges)]
        self.orig_indices = list(range(self.n_edges))
        self.kinds = ["normal"] * self.n_edges
        self.truth = [{} for _ in range(self.n_edges)]
        self.issues = []
        self.weights = np.zeros(self.n_edges)
        self.node_ids = []
        self.src = []
        self.dst = []


if __name__ == "__main__":
    unittest.main()
