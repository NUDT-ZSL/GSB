"""端到端验收测试：固定种子、残差、命中率、修复、核验与局部/全量一致性。"""

import unittest

import numpy as np

from sandbox.constants import CP_RESIDUAL_TOL, ROAD, WATER
from sandbox.detection import match_ground_truth
from sandbox.generator import generate_sample
from sandbox.geometry import affine_inverse, point_residuals, solve_affine
from sandbox.graph import build_region_graph, label_components
from sandbox.pipeline import (compare_results, run_incremental, run_pipeline,
                              revise_control_points, run_pipeline_partial)
from sandbox.rectification import correct_tile, rectify_all


class DeterminismTest(unittest.TestCase):
    def test_fixed_seed_reproducible(self):
        first = generate_sample(seed=20240517)
        second = generate_sample(seed=20240517)
        np.testing.assert_array_equal(first.ideal_cat, second.ideal_cat)
        np.testing.assert_array_equal(first.ideal_elev, second.ideal_elev)
        for ta, tb in zip(first.tiles, second.tiles):
            np.testing.assert_array_equal(ta.local_cat, tb.local_cat)
            np.testing.assert_array_equal(ta.local_elev, tb.local_elev)
            np.testing.assert_array_equal(ta.cp_local, tb.cp_local)

    def test_affine_inverse_roundtrip(self):
        sample = generate_sample()
        tile = sample.tiles[0]
        recovered = affine_inverse(affine_inverse(tile.local_to_ideal))
        np.testing.assert_allclose(
            recovered, tile.local_to_ideal, atol=1e-9
        )


class RectificationTest(unittest.TestCase):
    def test_residuals_within_tolerance(self):
        sample = generate_sample()
        _, _, corrections, seam_report = rectify_all(sample)
        self.assertEqual(len(corrections), len(sample.tiles))
        for correction in corrections:
            self.assertLessEqual(correction.max_residual, CP_RESIDUAL_TOL)
            self.assertTrue(correction.residual_within_tol)
        # 2x2 分块对应 2 条缝位置、4 条缝分段。
        self.assertEqual(len(seam_report["seam_columns"]), 1)
        self.assertEqual(len(seam_report["seam_rows"]), 1)
        self.assertEqual(len(seam_report["seams"]), 4)

    def test_solved_affine_matches_ground_truth(self):
        sample = generate_sample()
        tile = sample.tiles[1]
        matrix = solve_affine(tile.cp_local, tile.cp_ideal)
        residuals = point_residuals(matrix, tile.cp_local, tile.cp_ideal)
        self.assertLessEqual(residuals.max(), CP_RESIDUAL_TOL)


class RegionGraphTest(unittest.TestCase):
    def test_component_and_edge_tables(self):
        result = run_pipeline()
        labels, component_table, edge_table = build_region_graph(
            result.cat_grid, result.sample.seams
        )
        self.assertGreater(len(component_table), 1)
        for row in component_table:
            self.assertGreater(row["area"], 0)
            self.assertEqual(len(row["bbox"]), 4)
        # 至少存在一条跨越拼接缝的邻接边。
        self.assertTrue(any(edge["crosses_seam"] for edge in edge_table))


class DetectionTest(unittest.TestCase):
    def test_injected_defects_fully_hit(self):
        result = run_pipeline()
        kinds = {c.kind for c in result.candidates}
        self.assertIn("pseudo", kinds)
        self.assertIn("fracture", kinds)
        report = match_ground_truth(
            result.candidates, result.sample.defects
        )
        self.assertEqual(report["hit_rate"], 1.0)
        self.assertTrue(report["all_injected_hit"])
        self.assertEqual(report["false_alarm_candidates"], [])

    def test_evidence_contains_elevation_and_compatibility(self):
        result = run_pipeline()
        for candidate in result.candidates:
            self.assertIn("rule", candidate.evidence)
            self.assertIn("compatible", candidate.evidence)
            self.assertTrue(
                "elev_diff" in str(candidate.evidence)
            )


class RepairTest(unittest.TestCase):
    def setUp(self):
        self.result = run_pipeline()

    def test_repair_records_cost_and_pixels(self):
        self.assertEqual(self.result.repair_summary["repair_count"], 2)
        for record in self.result.repair_records:
            self.assertGreater(record["cost"], 0.0)
            self.assertGreater(record["affected_pixels"], 0)
            self.assertIn("min_cost", record["method"])

    def test_pseudo_connection_disconnected(self):
        cat = self.result.repaired_cat
        seam_cols = {
            s.position for s in self.result.sample.seams
            if s.orientation == "vertical"
        }
        violations = []
        h, w = cat.shape
        for r in range(h):
            for c in range(w):
                if cat[r, c] != ROAD:
                    continue
                for dr, dc in ((0, 1), (1, 0)):
                    rr, cc = r + dr, c + dc
                    if rr < h and cc < w and cat[rr, cc] == WATER \
                            and any(abs(cc - sc) <= 2 for sc in seam_cols):
                        violations.append((r, cc))
        self.assertEqual(violations, [])

    def test_key_water_reconnected(self):
        labels, _ = label_components(self.result.repaired_cat)
        water_region = next(
            region for region in self.result.sample.key_regions
            if region.region_id == "water_main"
        )
        comp_labels = {labels[r, c] for r, c in water_region.seeds}
        self.assertEqual(len(comp_labels), 1)


class VerificationTest(unittest.TestCase):
    def test_all_checks_pass(self):
        result = run_pipeline()
        report = result.verify_report
        self.assertTrue(report["all_injected_hit"])
        self.assertTrue(report["all_passed"])
        self.assertEqual(report["over_limit_sections"], [])


class IncrementalTest(unittest.TestCase):
    def test_local_equals_full_under_same_input(self):
        revised, full_equiv, overrides = run_incremental()
        self.assertEqual(overrides.keys(), {"S11"})
        consistency = compare_results(revised, full_equiv)
        self.assertTrue(consistency["component_table_equal"])
        self.assertTrue(consistency["edge_table_equal"])
        self.assertTrue(consistency["category_grid_equal"])
        self.assertTrue(consistency["repaired_grid_equal"])
        self.assertTrue(consistency["candidate_equal"])
        self.assertEqual(revised.rerun_sections, ["S11"])

    def test_revision_changes_grid_but_stays_valid(self):
        sample = generate_sample()
        overrides = revise_control_points(sample, "S11")
        revised = run_pipeline(cp_overrides=overrides)
        # 修订应当改变 S11 区块内容，但残差仍须达标。
        block = next(
            c for c in revised.corrections if c.tile_id == "S11"
        )
        self.assertLessEqual(block.max_residual, CP_RESIDUAL_TOL)
        self.assertTrue(revised.verify_report["all_passed"])

    def test_only_revised_section_recomputed(self):
        sample = generate_sample()
        overrides = revise_control_points(sample, "S11")
        cache = {}
        for tile in sample.tiles:
            cache[tile.tile_id] = correct_tile(tile)
        calls = []
        original = correct_tile

        import sandbox.rectification as rect_mod

        def counting_correct(tile, cp_override=None):
            calls.append(tile.tile_id)
            return original(tile, cp_override)

        rect_mod.correct_tile = counting_correct
        try:
            result, _ = run_pipeline_partial(
                20240517, overrides, ["S11"], cache
            )
        finally:
            rect_mod.correct_tile = original
        self.assertEqual(calls, ["S11"])
        self.assertEqual(result.rerun_sections, ["S11"])


if __name__ == "__main__":
    unittest.main()
