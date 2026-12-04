"""冰川融合裁决算子回归测试（标准库 unittest，无需 pytest）。"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from glacier_operator import generate
from glacier_operator.codes import CaseValidationError
from glacier_operator.engine import compare_paths, run_chunked, run_full
from glacier_operator.oracle import reference_case
from glacier_operator.pipeline import process_case
from glacier_operator.stats import build_group_statistics
from glacier_operator.validate import load_input, validate_case

RUN_PY = os.path.join(ROOT, "run.py")


def make_case(raw: dict) -> dict:
    return validate_case(raw, source="<test>")


class TestHandcraftedTruth(unittest.TestCase):
    def setUp(self) -> None:
        self.raw = {
            "case_id": "T-HAND",
            "candidates": [
                {"candidate_id": "A", "region": "r"},
                {"candidate_id": "B", "region": "r"},
                {"candidate_id": "C", "region": "r"},
            ],
            "metrics": ["m1", "m2"],
            "scores": {"m1": [0, 2, 4], "m2": [5, 5, 5]},
            "weights": {"m1": 1.0, "m2": 0.0},
            "k": 2,
            "chunk_size": 1,
        }

    def test_normalization_and_degenerate(self) -> None:
        case = make_case(self.raw)
        full = run_full(case)
        stats = full["stats"]
        self.assertAlmostEqual(stats["m1"]["min"], 0.0)
        self.assertAlmostEqual(stats["m1"]["max"], 4.0)
        self.assertAlmostEqual(stats["m1"]["range"], 4.0)
        self.assertAlmostEqual(stats["m1"]["std"], (8.0 / 3.0) ** 0.5, places=12)
        self.assertFalse(stats["m1"]["degenerate"])
        self.assertTrue(stats["m2"]["degenerate"])
        by_id = {r["candidate_id"]: r for r in full["records"]}
        self.assertEqual([by_id["A"]["normalized"]["m1"], by_id["B"]["normalized"]["m1"],
                          by_id["C"]["normalized"]["m1"]], [0.0, 0.5, 1.0])
        for cid in ("A", "B", "C"):
            self.assertEqual(by_id[cid]["normalized"]["m2"], 0.5)
            self.assertTrue(by_id[cid]["normalization_degenerate"]["m2"])

    def test_fusion_order_ranks_deltas(self) -> None:
        case = make_case(self.raw)
        full = run_full(case)
        order = [r["candidate_id"] for r in full["records"]]
        self.assertEqual(order, ["C", "B", "A"])
        ranks = {r["candidate_id"]: r["rank"] for r in full["records"]}
        self.assertEqual(ranks, {"C": 1, "B": 2, "A": 3})
        deltas = {r["candidate_id"]: r["delta_from_previous"] for r in full["records"]}
        self.assertIsNone(deltas["C"])
        self.assertAlmostEqual(deltas["B"], 0.5, places=15)
        self.assertAlmostEqual(deltas["A"], 0.5, places=15)
        decision = full["decision"]
        self.assertEqual(decision["selected_ids"], ["C", "B"])
        self.assertEqual(decision["cutoff_candidate_id"], "B")
        self.assertEqual(decision["tie_group_ids"], ["B"])
        self.assertEqual(decision["boundary_candidate_ids"], [])
        self.assertEqual(decision["conflict_level"], "no_tie")

    def test_contribution_reconstruction_and_weight_sum_convention(self) -> None:
        for weights in ({"m1": 1.0, "m2": 0.0}, {"m1": 2.0, "m2": 3.0},
                        {"m1": 0.5, "m2": 0.5}, {"m1": 0.3, "m2": 0.7}):
            raw = json.loads(json.dumps(self.raw))
            raw["weights"] = weights
            case = make_case(raw)
            full = run_full(case)
            for record in full["records"]:
                rebuilt = sum(record["contributions"][m] for m in case["metrics"])
                self.assertAlmostEqual(rebuilt, record["fused_score"], places=14)
                for metric in case["metrics"]:
                    self.assertAlmostEqual(
                        record["contributions"][metric],
                        weights[metric] * record["normalized"][metric],
                        places=15,
                    )
            self.assertEqual(
                [r["candidate_id"] for r in full["records"]], ["C", "B", "A"]
            )

    def test_oracle_matches_engine(self) -> None:
        case = make_case(self.raw)
        truth = reference_case(case)
        full = run_full(case)
        self.assertEqual([r["candidate_id"] for r in full["records"]], truth["order_ids"])
        self.assertEqual(full["decision"]["selected_ids"], truth["selected_ids"])
        self.assertEqual(full["decision"]["boundary_candidate_ids"], truth["boundary_ids"])


class TestGeneratedSuite(unittest.TestCase):
    def _cases(self) -> list[dict]:
        return [
            validate_case(generate.build_case(spec, seed=generate.FIXED_SEED + i * 7919 + 101),
                          source=f"spec-{spec['tag']}")
            for i, spec in enumerate(generate.CASE_SPECS)
        ]

    def test_seed_deterministic_generation(self) -> None:
        first = json.dumps(generate.generate_batch(generate.FIXED_SEED), ensure_ascii=False, sort_keys=True)
        second = json.dumps(generate.generate_batch(generate.FIXED_SEED), ensure_ascii=False, sort_keys=True)
        self.assertEqual(first, second)

    def test_every_case_matches_oracle_and_chunk_parity(self) -> None:
        for case, spec in zip(self._cases(), generate.CASE_SPECS):
            with self.subTest(case=case["case_id"]):
                truth = reference_case(case)
                full = run_full(case)
                self.assertEqual(
                    [r["candidate_id"] for r in full["records"]], truth["order_ids"]
                )
                self.assertEqual(full["decision"]["selected_ids"], truth["selected_ids"])
                self.assertEqual(
                    full["decision"]["tie_group_ids"], truth["tie_group_ids"]
                )
                self.assertEqual(
                    full["decision"]["boundary_candidate_ids"], truth["boundary_ids"]
                )
                n_candidates = len(case["candidate_ids"])
                for chunk_size in (1, 2, 3, spec["chunk_size"], n_candidates,
                                   n_candidates + 10):
                    chunked = run_chunked(case, chunk_size=chunk_size)
                    parity = compare_paths(full, chunked)
                    self.assertTrue(parity["passed"], msg=f"{case['case_id']} cs={chunk_size}: {parity}")

    def test_designed_tie_plans(self) -> None:
        cases = {c["case_id"]: c for c in self._cases()}
        a01 = run_full(cases["CASE-A01"])["decision"]
        self.assertEqual((a01["conflict_level"], a01["tie_group_size"],
                          len(a01["boundary_candidate_ids"]), a01["k"]),
                         ("tie_truncation", 4, 2, 8))
        self.assertIn("并列候选共 4 个", a01["reason"])
        self.assertIn("字典序", a01["reason"])
        d01 = run_full(cases["CASE-D01"])["decision"]
        self.assertEqual(d01["tie_group_size"], 5)
        self.assertEqual(len(d01["boundary_candidate_ids"]), 2)
        self.assertEqual(d01["selected_ids"][:1], ["CID-D01-0001"])
        e01 = run_full(cases["CASE-E01"])
        self.assertIn("shadow", e01["stats"] and [m for m in cases["CASE-E01"]["metrics"]
                                                  if e01["stats"][m]["degenerate"]])
        b02 = run_full(cases["CASE-B02"])["decision"]
        self.assertEqual(b02["conflict_level"], "tie_selected_only")
        self.assertEqual(b02["boundary_candidate_ids"], [])
        # 并列组内按 id 字典序：落选者一定是组内 id 最大的若干个
        for cid in ("CASE-A01", "CASE-C01", "CASE-F02"):
            decision = run_full(cases[cid])["decision"]
            tie_sorted = sorted(decision["tie_group_ids"])
            self.assertEqual(set(decision["boundary_candidate_ids"]),
                             set(tie_sorted[-len(decision["boundary_candidate_ids"]):]))

    def test_statistics_derived_from_trajectory(self) -> None:
        cases = self._cases()[:4]
        with tempfile.TemporaryDirectory() as tmp:
            entries = []
            for case in cases:
                run = process_case(
                    case,
                    out_dir=os.path.join(tmp, "out", case["case_id"]),
                    traj_dir=os.path.join(tmp, "traj", case["case_id"]),
                )
                entries.append({
                    "case": case,
                    "records": run["full"]["records"],
                    "decision": run["full"]["decision"],
                })
            stats = build_group_statistics(entries)
            self.assertGreaterEqual(len(stats["groups_by_combo_conflict"]), 1)
            # 从落盘 trajectory_by_id 回读后重建统计，必须与引擎记录统计一致
            reloaded_entries = []
            for case in cases:
                with open(os.path.join(tmp, "traj", case["case_id"], "trajectory_by_id.json"),
                          encoding="utf-8") as handle:
                    payload = json.load(handle)
                records = [item["trace"] for item in payload["records_by_id"].values()]
                decision = run_full(case)["decision"]
                reloaded_entries.append({"case": case, "records": records, "decision": decision})
            reloaded_stats = build_group_statistics(reloaded_entries)
            self.assertEqual(
                [g["case_count"] for g in stats["groups_by_combo_conflict"]],
                [g["case_count"] for g in reloaded_stats["groups_by_combo_conflict"]],
            )
            self.assertEqual(
                [g["boundary_candidate_total"] for g in stats["groups_by_combo_conflict"]],
                [g["boundary_candidate_total"]
                 for g in reloaded_stats["groups_by_combo_conflict"]],
            )


class TestBusinessCodes(unittest.TestCase):
    def test_fixture_codes_in_process(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture_dir = os.path.join(tmp, "invalid")
            fixtures = generate.build_invalid_fixtures(fixture_dir)
            expected = {item["file"]: item["expected_code"] for item in fixtures}
            for filename, code in expected.items():
                with self.subTest(file=filename):
                    if filename == "err_03_bad_json.json":
                        with self.assertRaises(CaseValidationError) as ctx:
                            load_input(os.path.join(fixture_dir, filename))
                        self.assertEqual(ctx.exception.code, 3)
                    else:
                        with self.assertRaises(CaseValidationError) as ctx:
                            load_input(os.path.join(fixture_dir, filename))
                        self.assertEqual(ctx.exception.code, code)
            with self.assertRaises(CaseValidationError) as ctx:
                load_input(os.path.join(tmp, "missing.json"))
            self.assertEqual(ctx.exception.code, 2)

    def test_cli_error_exit_codes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            fixture_dir = os.path.join(tmp, "invalid")
            fixtures = generate.build_invalid_fixtures(fixture_dir)
            for item in fixtures:
                if item["expected_code"] not in (10, 12, 13):
                    continue
                proc = subprocess.run(
                    [sys.executable, RUN_PY, "run", "-i",
                     os.path.join(fixture_dir, item["file"]),
                     "-o", os.path.join(tmp, "out"), "-r", os.path.join(tmp, "res")],
                    capture_output=True, text=True, cwd=ROOT, timeout=120,
                )
                self.assertEqual(
                    proc.returncode, item["expected_code"],
                    msg=f"{item['file']}: rc={proc.returncode}\n{proc.stderr}",
                )
                self.assertIn(f"BUSINESS_CODE={item['expected_code']}", proc.stderr + proc.stdout)

    def test_cli_happy_path(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            paths = generate.generate_all(base_dir=tmp, seed=generate.FIXED_SEED)
            out_dir = os.path.join(tmp, "out")
            res_dir = os.path.join(tmp, "res")
            proc = subprocess.run(
                [sys.executable, RUN_PY, "run", "-i", paths["single"],
                 "-o", out_dir, "-r", res_dir],
                capture_output=True, text=True, cwd=ROOT, timeout=180,
            )
            self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            for name in ("ranking.csv", "fusion_trajectory.csv", "selection.json",
                         "normalization.json", "chunk_trace.json", "parity.json"):
                self.assertTrue(os.path.exists(os.path.join(out_dir, name)), name)
            self.assertTrue(os.path.exists(os.path.join(out_dir, "group_statistics.json")))
            self.assertTrue(os.path.exists(os.path.join(out_dir, "group_statistics.csv")))
            self.assertTrue(os.path.exists(os.path.join(res_dir, "trajectory_by_id.json")))
            self.assertTrue(os.path.exists(os.path.join(res_dir, "index.json")))
            with open(os.path.join(out_dir, "selection.json"), encoding="utf-8") as handle:
                selection = json.load(handle)
            self.assertIn("reason", selection["decision"])
            self.assertGreaterEqual(selection["decision"]["tie_group_size"], 1)


if __name__ == "__main__":
    unittest.main(verbosity=2)
