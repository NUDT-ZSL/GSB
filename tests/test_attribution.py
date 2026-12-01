"""Requirement 4: coverage bookkeeping, ownership rule and diff list."""

import os
import sys
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from dentalpool.attribution import resolve_ownership
from dentalpool.config import PoolConfig
from dentalpool.engine import run_pipeline
from dentalpool.meshio import load_dataset

DATA = os.path.join(ROOT, "data")
MANIFEST = os.path.join(DATA, "inputs_manifest.json")


class TestAttributionReport(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        mesh, _m, _d = load_dataset(MANIFEST)
        cls.result = run_pipeline(mesh, PoolConfig())
        cls.attr = cls.result.record["attribution"]
        cls.by_vertex = {vr["vertex"]: vr for vr in cls.attr["vertex_reports"]}

    def test_every_vertex_has_coverage_and_owner(self):
        self.assertEqual(len(self.attr["vertex_reports"]), 30)
        for v in range(30):
            vr = self.by_vertex[v]
            self.assertEqual(vr["vertex"], v)
            self.assertIsInstance(vr["covered_windows"], list)
            self.assertEqual(vr["coverage_count"], len(vr["covered_windows"]))
            if vr["coverage_count"] > 0:
                self.assertIsNotNone(vr["attributed_window"])
                self.assertTrue(vr["coverages"])
                for cov in vr["coverages"]:
                    self.assertIn("window_id", cov)
                    self.assertIn("coverage_range", cov)
                    self.assertIn("avg_contribution_weight", cov)

    def test_default_overlap_layout_and_earliest_start_rule(self):
        # W=8 S=4 N=30 -> W0..W6; overlaps v4..v27 (24 vertices).
        self.assertEqual(self.attr["overlap_vertex_indices"], list(range(4, 28)))
        self.assertEqual(self.attr["overlap_vertex_count"], 24)
        self.assertEqual(self.attr["uncovered_vertex_indices"], [])
        expected_owner = {}
        for v in range(0, 4):
            expected_owner[v] = 0
        for v in range(4, 28):
            expected_owner[v] = (v - 4) // 4
        for v in range(28, 30):
            expected_owner[v] = 6
        for v, owner in expected_owner.items():
            vr = self.by_vertex[v]
            self.assertEqual(vr["attributed_window"], owner, msg=f"v{v}")
            self.assertEqual(vr["rule_decision"],
                             "single_coverage" if v < 4 or v >= 28 else "earliest_start")

    def test_owner_is_always_the_earliest_start_window(self):
        windows = self.result.record["windows"]
        start_by_kid = {w["window_id"]: w["start"] for w in windows}
        for vr in self.attr["vertex_reports"]:
            if vr["covered_windows"]:
                earliest = min(vr["covered_windows"], key=lambda k: start_by_kid[k])
                self.assertEqual(vr["attributed_window"], earliest)

    def test_diff_list_matches_overlap_vertices_with_signals(self):
        diff_vertices = [d["vertex"] for d in self.attr["diff_list"]]
        self.assertEqual(diff_vertices, list(range(4, 28)))
        self.assertEqual(self.attr["diff_summary"]["diff_entries"], 24)
        for diff in self.attr["diff_list"]:
            self.assertGreaterEqual(diff["coverage_count"], 2)
            self.assertEqual(diff["unified_attributed_window"],
                             min(diff["covered_windows"]))
            self.assertIn("max_pool", diff)
            self.assertIn("avg_pool", diff)
            self.assertIn("description", diff)
            # Average pool holds a weight in every covering window.
            self.assertEqual(
                sorted(diff["avg_pool"]["weights_by_window"].keys(), key=int),
                [str(k) for k in diff["covered_windows"]],
            )

    def test_max_conflict_flag_agrees_with_response_matrix(self):
        response = self.result.arrays["max_result"].response_index
        conflict_count = 0
        for diff in self.attr["diff_list"]:
            v = diff["vertex"]
            response_windows = set()
            for k in range(response.shape[0]):
                if v in set(response[k].tolist()):
                    response_windows.add(k)
            expected_conflict = any(k != diff["unified_attributed_window"]
                                    for k in response_windows)
            self.assertEqual(diff["max_pool"]["conflicts_with_unified_rule"],
                             expected_conflict)
            if expected_conflict:
                conflict_count += 1
        self.assertEqual(self.attr["diff_summary"]["max_response_conflicts"],
                         conflict_count)
        self.assertGreater(conflict_count, 0)


class TestSameStartPoolTie(unittest.TestCase):
    def _entries(self):
        return [
            {"vertex": 3, "window_id": 0, "start": 12, "pool_type": "avg"},
            {"vertex": 3, "window_id": 1, "start": 12, "pool_type": "max"},
            {"vertex": 4, "window_id": 0, "start": 0, "pool_type": "max"},
            {"vertex": 4, "window_id": 1, "start": 8, "pool_type": "avg"},
        ]

    def test_pool_priority_decides_same_start(self):
        winners = resolve_ownership(self._entries(), ["max", "avg"])
        self.assertEqual(winners[3]["attributed_window"], 1)
        self.assertEqual(winners[3]["attributed_pool_type"], "max")
        # Distinct starts: earliest start wins regardless of pool tag.
        self.assertEqual(winners[4]["attributed_window"], 0)
        self.assertEqual(winners[4]["attributed_pool_type"], "max")

    def test_reversed_priority_changes_same_start_winner(self):
        winners = resolve_ownership(self._entries(), ["avg", "max"])
        self.assertEqual(winners[3]["attributed_window"], 0)
        self.assertEqual(winners[3]["attributed_pool_type"], "avg")

    def test_window_id_is_final_tiebreaker(self):
        entries = [
            {"vertex": 9, "window_id": 2, "start": 5, "pool_type": None},
            {"vertex": 9, "window_id": 1, "start": 5, "pool_type": None},
        ]
        winners = resolve_ownership(entries, ["max", "avg"])
        self.assertEqual(winners[9]["attributed_window"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
