"""端到端与边界样本的标准库 unittest（运行：``python3 -m unittest discover -s tests -v``）。"""
from __future__ import annotations

import filecmp
import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from edgeops.catalog import build_catalog  # noqa: E402
from edgeops.engine import run_pipeline  # noqa: E402
from edgeops.generate import generate_dataset  # noqa: E402
from edgeops.store import load_dataset, read_json  # noqa: E402
from edgeops.verify import run_boundary_suite, verify_plan  # noqa: E402


class BoundarySamplesTest(unittest.TestCase):
    def test_all_handcrafted_cases_match_derivation(self):
        suite = run_boundary_suite(ROOT / "samples" / "boundary")
        for case in suite["cases"]:
            with self.subTest(case=case["case_id"]):
                self.assertTrue(case["passed"], msg="; ".join(case["diffs"]))
        self.assertTrue(suite["all_passed"])
        self.assertGreaterEqual(len(suite["cases"]), 5)


class DeterministicGenerationTest(unittest.TestCase):
    def test_byte_identical_repeat_runs_and_dirs(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            out_a = tmp_path / "a"
            out_b = tmp_path / "b"
            generate_dataset(out_a, seed=20261202)
            generate_dataset(out_b, seed=20261202)
            for name in ("packages.json", "terminals.json", "stations.json",
                         "events.json", "generation_manifest.json"):
                self.assertTrue(filecmp.cmp(out_a / name, out_b / name, shallow=False),
                                msg=f"{name} 两次生成不一致")

    def test_different_params_change_output_but_stable(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            generate_dataset(tmp_path / "x1", seed=7, n_packages=24)
            generate_dataset(tmp_path / "x2", seed=7, n_packages=24)
            generate_dataset(tmp_path / "x3", seed=8, n_packages=24)
            self.assertTrue(filecmp.cmp(tmp_path / "x1" / "packages.json",
                                        tmp_path / "x2" / "packages.json", shallow=False))
            self.assertFalse(filecmp.cmp(tmp_path / "x1" / "packages.json",
                                         tmp_path / "x3" / "packages.json", shallow=False))


class RainySeasonPipelineTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.input_dir = ROOT / "input" / "rainy_season"
        if not (cls.input_dir / "packages.json").is_file():
            generate_dataset(cls.input_dir, seed=20261202)
        dataset = load_dataset(cls.input_dir)
        cls.catalog = build_catalog(dataset)
        cls.plan = run_pipeline(cls.catalog)
        cls.report = verify_plan(cls.catalog, cls.plan)

    def test_replay_verification_passes(self):
        self.assertTrue(self.report["passed"],
                        msg=json.dumps(self.report["failed"], ensure_ascii=False)[:2000])

    def test_dedup_merge_happened(self):
        pkg_by_id = {p["package_id"]: p for p in self.catalog["packages"]}
        self.assertEqual(pkg_by_id["PKG-0003"]["declaration_count"], 2)
        self.assertEqual(pkg_by_id["PKG-0003"]["revision"], 2)
        station = {s["station_id"]: s for s in self.catalog["stations"]}["EDGE-01"]
        self.assertEqual(station["registration_count"], 2)
        # 最新快照标量生效：第二次登记 storage_used=320
        self.assertEqual(station["storage_used"], 320)
        self.assertEqual(station["storage_remaining_ledger"], 1600 - 320)

    def test_all_three_reason_classes_present(self):
        primaries = {u["primary_reason"] for u in self.plan["unmatched"]}
        self.assertIn("CAPABILITY_MISSING", primaries)
        self.assertIn("CAPACITY_INSUFFICIENT", primaries)
        self.assertIn("WINDOW_EXPIRED", primaries)

    def test_storage_fallback_recorded_with_reason(self):
        storage_fb = [fb for fb in self.plan["fallbacks"] if fb["trigger_code"] == "storage_overflow"]
        self.assertTrue(storage_fb, "应至少有一次存储突破触发的回退")
        fb = storage_fb[0]
        self.assertEqual(fb["package_id"], "PKG-0018")
        self.assertEqual(fb["preferred"]["station_id"], "EDGE-06")
        self.assertEqual(fb["selected"]["station_id"], "EDGE-07")
        self.assertIn("storage_overflow", fb["trigger_code"])
        self.assertTrue(fb["reason"])

    def test_no_account_overrun_or_duplicate(self):
        assigned = [d["assignment"]["package_id"] for d in self.plan["package_decisions"]
                    if d.get("assignment")]
        self.assertEqual(len(assigned), len(set(assigned)))
        for account in self.plan["station_accounts"]:
            self.assertTrue(account["storage_within_limit"], msg=account["station_id"])
        for term in self.plan["terminal_accounts"]:
            self.assertTrue(term["battery_within_limit"], msg=term["terminal_id"])

    def test_unmatched_have_notes_and_reason_lists(self):
        for item in self.plan["unmatched"]:
            self.assertIn(item["primary_reason"], item["all_reasons"])
            self.assertTrue(item["ops_note"].strip())


if __name__ == "__main__":
    unittest.main(verbosity=2)
