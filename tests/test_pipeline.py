"""Unit tests for the pottery LOF kernel (stdlib unittest, NumPy only).

These run offline against a freshly generated fixed-seed table in a temp
directory.  The end-to-end CLI acceptance lives in
``scripts/acceptance_check.py``.
"""

from __future__ import annotations
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from pottery_lof.cli import _core_projection  # noqa: E402
from pottery_lof.config import load_params  # noqa: E402
from pottery_lof.dataio import load_table  # noqa: E402
from pottery_lof.encoding import build_bundle  # noqa: E402
from pottery_lof.errors import Code, KernelError  # noqa: E402
from pottery_lof.generator import GENERATOR_SEED, write_dataset  # noqa: E402
from pottery_lof.pipeline import run_pipeline  # noqa: E402


class PipelineTestBase(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls._tmp = tempfile.TemporaryDirectory(prefix="pottery_test_")
        cls.tmp = Path(cls._tmp.name)
        cls.features = cls.tmp / "pottery.csv"
        cls.gt_path = cls.tmp / "gt.json"
        write_dataset(cls.features, cls.gt_path, GENERATOR_SEED)
        cls.gt = json.loads(cls.gt_path.read_text(encoding="utf-8"))
        cls.default_params = load_params(ROOT / "config" / "params_default.json")
        cls.sensitive_params = load_params(ROOT / "config" / "params_sensitive.json")

    @classmethod
    def tearDownClass(cls) -> None:
        cls._tmp.cleanup()

    def run_default(self, params=None):
        return run_pipeline(
            self.features,
            params or self.default_params,
            params_path=ROOT / "config" / "params_default.json",
            records_dir=self.tmp / "records",
            persist=False,
        ).result


class TestGenerationAndValidation(PipelineTestBase):
    def test_generator_is_deterministic(self) -> None:
        rows_a, gt_a = __import__("pottery_lof.generator", fromlist=["generate_dataset"]).generate_dataset(GENERATOR_SEED)
        rows_b, gt_b = __import__("pottery_lof.generator", fromlist=["generate_dataset"]).generate_dataset(GENERATOR_SEED)
        self.assertEqual(rows_a, rows_b)
        self.assertEqual(gt_a["roles"], gt_b["roles"])

    def test_skip_codes_and_raw_ids(self) -> None:
        result = self.run_default()
        skipped = {s["raw_id"]: s["code"] for s in result["skipped"]}
        for item in self.gt["expected_skips"]:
            self.assertEqual(skipped.get(item["raw_id"]), item["expected_code"], item["raw_id"])
        self.assertEqual(result["counts"]["processed"], 95)

    def test_missing_column_raises_business_code(self) -> None:
        with self.assertRaises(KernelError) as ctx:
            load_table(ROOT / "tests" / "fixtures" / "pottery_missing_column.csv", self.default_params)
        self.assertEqual(ctx.exception.code, Code.MISSING_COLUMN)

    def test_stable_integer_encoding(self) -> None:
        table = load_table(self.features, self.default_params)
        result = self.run_default()
        transforms = {c["column"]: c for c in result["transforms"]["columns"]}
        deco = transforms["纹饰类型"]
        codes = list(deco["code_map"].values())
        self.assertEqual(sorted(codes), list(range(deco["n_categories"])))
        ordered_categories = sorted(deco["code_map"], key=lambda v: deco["code_map"][v])
        self.assertEqual(ordered_categories, deco["categories"])
        self.assertIn("回纹", deco["code_map"])
        # Encoding is identical across independent loads/builds and configs.
        bundle_a = build_bundle(table, self.default_params, "group")
        table_b = load_table(self.features, self.sensitive_params)
        bundle_b = build_bundle(table_b, self.sensitive_params, "group")
        self.assertEqual(bundle_a.category_maps, bundle_b.category_maps)
        self.assertEqual(bundle_a.matrix[:, 0].tolist(), bundle_b.matrix[:, 0].tolist())

    def test_numeric_within_group_transform_records(self) -> None:
        result = self.run_default()
        arc = next(c for c in result["transforms"]["columns"] if c["column"] == "断面弧度")
        self.assertEqual(arc["standardization"], "zscore_within_group")
        self.assertIn("罐型", arc["groups"])
        stats = arc["groups"]["罐型"]
        self.assertGreater(stats["std_population"], 0)
        self.assertEqual(stats["n"], 50)  # 44 normal + 3 rare + 3 foreign, all labeled 罐型


class TestLofAndCandidates(PipelineTestBase):
    def test_foreign_intruders_top_ranked_and_mixed(self) -> None:
        result = self.run_default()
        foreign = self.gt["roles"]["foreign_mixed"]
        ids = [c["shard_id"] for c in result["candidates"]]
        self.assertEqual(set(ids[:3]), set(foreign))
        for cand in result["candidates"]:
            if cand["shard_id"] in foreign:
                self.assertEqual(cand["classification"]["verdict"], "different_type_mixed")
                basis = cand["classification_basis"]
                self.assertGreaterEqual(basis["cross_neighbor_ratio"], 0.6)
                self.assertTrue(basis["supporting_neighbors"])
                self.assertTrue(all("distance" in n for n in basis["supporting_neighbors"]))
                self.assertTrue(basis["cross_support_ids"])

    def test_rare_samples_have_low_lof_direction(self) -> None:
        result = self.run_default()
        by_id = {e["shard_id"]: e for e in result["evidence"]}
        foreign_min = min(by_id[s]["lof"] for s in self.gt["roles"]["foreign_mixed"])
        for rare_id in self.gt["roles"]["rare_same_group"]:
            self.assertLess(by_id[rare_id]["lof"], foreign_min)
        candidate_ids = {c["shard_id"] for c in result["candidates"]}
        self.assertFalse(set(self.gt["roles"]["rare_same_group"]) & candidate_ids)

    def test_sparse_group_not_ranked(self) -> None:
        result = self.run_default()
        baselines = {g["group"]: g for g in result["group_baselines"]}
        self.assertTrue(baselines["豆型"]["sparse"])
        self.assertEqual(baselines["豆型"]["candidate_count"], 0)
        self.assertTrue(all(c["group"] != "豆型" for c in result["candidates"]))

    def test_evidence_records_keep_neighbors_and_ratios(self) -> None:
        result = self.run_default()
        for ev in result["evidence"]:
            self.assertEqual(len(ev["neighbors"]), ev["k"])
            ratios = [n["density_ratio"] for n in ev["neighbors"]]
            self.assertAlmostEqual(sum(ratios) / len(ratios), ev["lof"], places=12)
            for n in ev["neighbors"]:
                self.assertIn("reach_distance", n)
                self.assertIn("distance", n)
                self.assertGreaterEqual(n["distance"], 0.0)

    def test_deterministic_across_runs(self) -> None:
        r1 = self.run_default()
        r2 = self.run_default()
        p1 = json.dumps(_core_projection(r1), ensure_ascii=False, sort_keys=True)
        p2 = json.dumps(_core_projection(r2), ensure_ascii=False, sort_keys=True)
        self.assertEqual(p1, p2)
        self.assertEqual(r1["snapshot_id"], r2["snapshot_id"])

    def test_sensitive_gate_classifies_rare_as_same_group(self) -> None:
        result = self.run_default(self.sensitive_params)
        by_id = {c["shard_id"]: c for c in result["candidates"]}
        surfaced_rare = [s for s in self.gt["roles"]["rare_same_group"] if s in by_id]
        self.assertGreaterEqual(len(surfaced_rare), 2)
        foreign_ranks = {s: by_id[s]["rank"] for s in self.gt["roles"]["foreign_mixed"] if s in by_id}
        for rare_id in surfaced_rare:
            cand = by_id[rare_id]
            self.assertEqual(cand["classification"]["verdict"], "same_group_rare")
            labels = {n["vessel_label"] for n in cand["classification_basis"]["supporting_neighbors"]}
            self.assertEqual(labels, {"罐型"})
            self.assertTrue(all(foreign_ranks[f] < cand["rank"] for f in foreign_ranks))

    def test_k3_and_k8_still_select_foreign_core(self) -> None:
        for name in ("params_k3.json", "params_k8.json", "params_group_fine.json"):
            params = load_params(ROOT / "config" / name)
            result = run_pipeline(
                self.features, params, params_path=ROOT / "config" / name,
                records_dir=self.tmp / f"records_{name}", persist=False,
            ).result
            ids = {c["shard_id"] for c in result["candidates"]}
            self.assertTrue(set(self.gt["roles"]["foreign_mixed"]).issubset(ids), name)
            for cand in result["candidates"]:
                if cand["shard_id"] in self.gt["roles"]["foreign_mixed"]:
                    self.assertEqual(cand["classification"]["verdict"], "different_type_mixed", name)


if __name__ == "__main__":
    unittest.main(verbosity=2)
