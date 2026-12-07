"""核心 invariants 的 unittest 套件（与 verify.py 互补，可直接运行）。

运行：
    cd fiber_platform
    python3 -m unittest discover -s tests -p 'test_*.py' -v
或：
    python3 tests/test_core.py
"""

from __future__ import annotations

import json
import math
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from fiberplatform.pipeline import run_pipeline  # noqa: E402
from fiberplatform.sample_generator import DEFAULT_SEED, generate_samples  # noqa: E402
from fiberplatform.scoring import (  # noqa: E402
    DIM_WEIGHTS, weighted_distance,
)
from fiberplatform.taxonomy import (  # noqa: E402
    LEAF_NODES, NODES, extract_material, normalize_manual_label,
)


class TaxonomyTests(unittest.TestCase):
    def test_tree_integrity(self):
        self.assertEqual(len(LEAF_NODES), 13)
        for nid in LEAF_NODES:
            node = NODES[nid]
            self.assertEqual(node.level, 2)
            self.assertIn(node.parent_id, NODES)
        for nid in ("BASALT_CONT", "BASALT_CHOP", "UHMWPE_HM"):
            self.assertIn(nid, LEAF_NODES)

    def test_extraction_hot_and_cold_layers(self):
        cases = [
            ("东丽 T700SC-12K 碳纤维 PAN基高强 连续长丝 12K",
             "CARBON_PAN_HS", "F_TORAY_T700"),
            ("杜邦 Kevlar 49 对位芳纶 芳纶1414 织造布",
             "ARAMID_PARA", "F_DUPONT_KEVLAR"),
            ("玄武岩连续纤维 BCF17-4800 无捻粗纱",
             "BASALT_CONT", "F_BASALT_BCF"),
            ("Dyneema SK75 超高分子量聚乙烯纤维 高强高模 长丝",
             "UHMWPE_HM", "F_DSM_DYNEEMA"),
            ("中碱 C玻璃纤维 C-glass 短切", "GLASS_C", "F_CGLASS"),
        ]
        for text, leaf, family in cases:
            with self.subTest(text=text):
                result = extract_material("T", text)
                self.assertTrue(result.normalized)
                self.assertEqual(result.leaf_node_id, leaf)
                self.assertEqual(result.family_id, family)
                self.assertTrue(result.hit_terms)

    def test_unmappable_material_marked_pending(self):
        result = extract_material("BAD", "新型智能合金纤维 ZXQ-0001 特种材料")
        self.assertFalse(result.normalized)
        self.assertTrue(result.pending_annotation)
        self.assertIn("ZXQ-0001", result.unmatched_terms)

    def test_empty_text(self):
        result = extract_material("E", "   ")
        self.assertFalse(result.normalized)
        self.assertEqual(result.path, [])

    def test_manual_label_normalization(self):
        self.assertEqual(normalize_manual_label("CARBON_PAN_HM"), "CARBON_PAN_HM")
        self.assertEqual(normalize_manual_label("对位芳纶"), "ARAMID_PARA")
        self.assertIsNone(normalize_manual_label("不存在的层级"))
        self.assertIsNone(normalize_manual_label(None))


class ScoringMathTests(unittest.TestCase):
    def test_weighted_distance_extremes(self):
        d, terms, delta = weighted_distance([0.0] * 6, [1.0] * 6)
        self.assertAlmostEqual(d, math.sqrt(float(DIM_WEIGHTS.sum())), places=9)
        self.assertAlmostEqual(d, 1.0, places=9)
        d0, _, _ = weighted_distance([0.5] * 6, [0.5] * 6)
        self.assertAlmostEqual(d0, 0.0, places=12)
        self.assertAlmostEqual(float(terms.sum()), d * d, places=12)


class EndToEndTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix="fiber_test_")
        cls.data_dir = Path(cls.tmp.name) / "data"
        cls.out_dir = Path(cls.tmp.name) / "out"
        cls.db_path = Path(cls.tmp.name) / "test.db"
        generate_samples(DEFAULT_SEED, str(cls.data_dir))
        cls.artifacts = run_pipeline(
            data_dir=str(cls.data_dir), output_dir=str(cls.out_dir),
            db_path=str(cls.db_path), reset_db=True, persist=True,
            write_reports=True, seed=DEFAULT_SEED)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_generator_files_written(self):
        for name in ("materials.json", "query_intents.json", "similarity_vectors.json",
                     "history_materials.json", "edge_cases.json", "batch_scenarios.json"):
            self.assertTrue((self.data_dir / name).exists())

    def test_extraction_truth_all(self):
        materials = json.loads((self.data_dir / "materials.json").read_text(encoding="utf-8"))["materials"]
        self.assertEqual(len(materials), 57)
        for record in materials:
            text = " ".join(str(x) for x in [record["name"], record["grade"],
                                             record["supplier_desc"]] if x)
            result = extract_material(record["material_id"], text)
            self.assertEqual(result.leaf_node_id, record["truth"]["node_id"])
            self.assertEqual(result.family_id, record["truth"]["family_id"])

    def test_reconciliation_all_batches(self):
        checks = self.artifacts["reconciliation"]["checks"]
        self.assertEqual(len(checks), 16)
        for check in checks:
            self.assertTrue(check["consumed_matches_entries"], check)
            self.assertTrue(check["count_matches"], check)
            self.assertTrue(check["remaining_matches"], check)

    def test_business_codes(self):
        codes = self.artifacts["exceptions"]["summary"]["by_code"]
        for code in ("E_EMPTY_TEXT", "E_MISSING_ID", "E_GRADE_UNRESOLVED",
                     "E_HIERARCHY_MISSING", "E_HIERARCHY_LABEL_INVALID",
                     "E_BUDGET_ZERO", "E_BUDGET_NEGATIVE"):
            self.assertIn(code, codes, f"缺少业务码 {code}")

    def test_main_covers_all_leaves(self):
        main = next(s for s in self.artifacts["scenarios"] if s["scenario_id"] == "MAIN")
        final = main["batches"][-1]
        covered = {r["node_id"] for r in final["coverage"]
                   if r["node_level"] == 2 and r["exposed_distinct"] > 0}
        self.assertEqual(covered, set(LEAF_NODES))

    def test_budget_boundary_batches(self):
        by_no = {b["batch_no"]: b for s in self.artifacts["scenarios"] for b in s["batches"]}
        self.assertEqual(by_no["EDGE-B00"]["reject_code"], "E_BUDGET_ZERO")
        self.assertEqual(by_no["EDGE-BN1"]["reject_code"], "E_BUDGET_NEGATIVE")
        tight = [b for s in self.artifacts["scenarios"] if s["scenario_id"] == "TIGHT"
                 for b in s["batches"]]
        self.assertTrue(all(b["budget_consumed"] == 1 and b["budget_remaining"] == 0
                            for b in tight))

    def test_no_duplicate_within_batch(self):
        for scenario in self.artifacts["scenarios"]:
            for batch in scenario["batches"]:
                ids = [it["material_id"] for it in batch["items"]]
                self.assertEqual(len(ids), len(set(ids)), batch["batch_no"])

    def test_reports_and_db_exist(self):
        for name in ("batch_lists.json", "budget_ledger.json", "coverage_curve.json",
                     "attribution.json", "exceptions.json", "score_report.json",
                     "run_summary.md"):
            self.assertTrue((self.out_dir / name).exists(), name)
        self.assertTrue(self.db_path.exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
