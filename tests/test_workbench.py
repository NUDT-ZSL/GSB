from __future__ import annotations

import unittest

import numpy as np

from embedding_workbench.chunking import build_chunks
from embedding_workbench.config import GeneratorConfig
from embedding_workbench.generator import Sample, generate_samples, sample_summary
from embedding_workbench.merging import merge_all, merge_chunk
from embedding_workbench.pipeline import run_pipeline, shuffle_merge_invariance
from embedding_workbench.reduction import build_tree_shape, reduction_from_merges
from embedding_workbench.reference import naive_gather_scatter_add
from embedding_workbench.verification import (
    compare_gradients,
    compare_merge_counts,
    shuffle_order_invariance,
    verify_cross_chunk_isolation,
)


def make_sample(sample_id: str, indices: list[int], bounds: tuple[int, ...], dim: int = 4) -> Sample:
    length = len(indices)
    rng = np.random.default_rng(abs(hash(sample_id)) % (2**32))
    grads = rng.integers(1, 10, size=(length, dim)).astype(np.int32) if length else np.empty((0, dim), dtype=np.int32)
    return Sample(sample_id, np.asarray(indices, dtype=np.int64), grads, bounds)


class ChunkingTests(unittest.TestCase):
    def test_empty_and_singleton_kept(self):
        samples = [
            make_sample("E", [], (0, 0)),
            make_sample("N", [3], (0, 1)),
            make_sample("L", [1, 2, 3, 4], (0, 2, 4)),
        ]
        chunks = build_chunks(samples)
        self.assertEqual([c.element_count for c in chunks], [0, 1, 2, 2])
        self.assertTrue(chunks[0].is_empty)
        self.assertEqual(chunks[1].indices.tolist(), [3])
        self.assertEqual(chunks[2].global_start, 1)


class MergeTests(unittest.TestCase):
    def setUp(self):
        self.dim = 4
        self.samples = [
            make_sample("SAME", [5, 5, 5, 5], (0, 2, 4), self.dim),
            make_sample("DISTINCT", [0, 1, 2, 3], (0, 2, 4), self.dim),
            make_sample("CROSS", [7, 8, 7, 8, 7], (0, 2, 5), self.dim),
        ]
        self.chunks = build_chunks(self.samples)
        self.merges = merge_all(self.chunks)

    def test_all_same_row_merge_order(self):
        entries = self.merges[0].entries
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0].index, 5)
        self.assertEqual(entries[0].count, 2)
        self.assertEqual(entries[0].positions, [0, 1])

    def test_distinct_rows_not_merged(self):
        entries = self.merges[2].entries
        self.assertEqual([entry.index for entry in entries], [0, 1])
        self.assertTrue(all(entry.count == 1 for entry in entries))

    def test_cross_chunk_duplicates_not_prematurely_merged(self):
        cross_merges = [merge for merge in self.merges if merge.sample_id == "CROSS"]
        first, second = cross_merges
        self.assertEqual([entry.index for entry in first.entries], [7, 8])
        self.assertEqual([entry.index for entry in second.entries], [7, 8])
        self.assertTrue(verify_cross_chunk_isolation(self.merges)["isolated"])

    def test_arrival_shuffle_invariant(self):
        rng = np.random.default_rng(7)
        report = shuffle_merge_invariance(self.chunks, 7)
        self.assertTrue(report["within_chunk_shuffle_stable"])
        chunk = self.chunks[3]
        baseline = merge_chunk(chunk)
        from embedding_workbench.merging import shuffled_merge_signature

        sig, _ = shuffled_merge_signature(chunk, rng)
        sig = [(idx, count, tuple(sorted(positions))) for idx, count, positions in sig]
        base_sig = [(e.index, e.count, tuple(sorted(e.positions))) for e in baseline.entries]
        self.assertEqual(sig, base_sig)


class ReductionTests(unittest.TestCase):
    def test_tree_shape_follows_leaf_count(self):
        shape = build_tree_shape(6)
        self.assertEqual(shape.nodes_per_level, [6, 3, 2, 1])
        self.assertEqual(shape.pairings[0], [(0, 1), (2, 3), (4, 5)])

    def test_matches_naive_reference_for_acceptance_cases(self):
        dim = 4
        samples = [
            make_sample("SAME", [5, 5, 5, 5], (0, 2, 4), dim),
            make_sample("DISTINCT", [0, 1, 2, 3], (0, 2, 4), dim),
            make_sample("CROSS", [7, 8, 7, 8, 7], (0, 2, 5), dim),
        ]
        chunks = build_chunks(samples)
        merges = merge_all(chunks)
        table, _, _, _, participation = reduction_from_merges(chunks, merges, 9, dim)
        ref, _, _ = naive_gather_scatter_add(samples, 9, dim)
        report = compare_gradients(table, ref)
        self.assertTrue(report["elementwise_identical"], report["mismatches"])
        counts = compare_merge_counts(merges, samples)
        self.assertTrue(counts["counts_identical"])
        self.assertEqual(len(participation[7]), 2)


class GeneratorAndPipelineTests(unittest.TestCase):
    def test_fixed_seed_is_deterministic(self):
        cfg = GeneratorConfig(num_samples=8, max_length=30)
        first = generate_samples(cfg)
        second = generate_samples(cfg)
        for a, b in zip(first, second):
            np.testing.assert_array_equal(a.indices, b.indices)
            np.testing.assert_array_equal(a.grads, b.grads)
            self.assertEqual(a.chunk_bounds, b.chunk_bounds)

    def test_summary_reports_forced_edge_cases(self):
        cfg = GeneratorConfig(num_samples=10)
        samples = generate_samples(cfg)
        summary = sample_summary(samples, cfg)
        self.assertEqual(summary["empty_samples"], ["S0000", "S0001"])
        self.assertEqual(summary["singleton_samples"], ["S0002", "S0003"])
        self.assertEqual(summary["total_tokens"], sum(s.length for s in samples))

    def test_full_pipeline_consistency_and_invariance(self):
        cfg = GeneratorConfig(num_samples=12, max_length=40, num_shuffles=2)
        result = run_pipeline(cfg, "output/test_workbench")
        bundle = result["bundle"]
        self.assertTrue(bundle["gradient_comparison"]["elementwise_identical"])
        self.assertTrue(bundle["merge_comparison"]["counts_identical"])
        self.assertTrue(bundle["isolation"]["isolated"])
        self.assertTrue(bundle["shuffle"]["order_invariant"])
        self.assertTrue(bundle["shuffle_merge"]["within_chunk_shuffle_stable"])
        bands = bundle["low_precision"]["band_totals"]
        self.assertEqual(sum(bands.values()), cfg.vocab_size * cfg.embed_dim)


if __name__ == "__main__":
    unittest.main()
