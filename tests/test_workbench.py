"""工作台核心行为测试（unittest，仅依赖标准库 + NumPy）。"""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from recwb.acceptance import run_acceptance  # noqa: E402
from recwb.associations import build_association_table  # noqa: E402
from recwb.config import Config  # noqa: E402
from recwb.generator import DEFAULT_SEED, generate_dataset, write_dataset  # noqa: E402
from recwb.metrics import bootstrap_ci, dcg_at_k, ndcg_at_k  # noqa: E402
from recwb.parsing import validate_dataset  # noqa: E402
from recwb.pipeline import run_pipeline  # noqa: E402
from recwb.repro import compare_runs  # noqa: E402


def _generate_dir(tmp: Path, seed: int = DEFAULT_SEED, injections=None) -> Path:
    data_dir = tmp / "data"
    bundle = generate_dataset(seed, injections)
    write_dataset(bundle, data_dir)
    return data_dir


class GeneratorTests(unittest.TestCase):
    def test_seed_deterministic_file_bytes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            dir_a = _generate_dir(tmp_path / "a", seed=42)
            dir_b = _generate_dir(tmp_path / "b", seed=42)
            for name in sorted(p.name for p in dir_a.iterdir() if p.is_file()):
                self.assertEqual(
                    (dir_a / name).read_bytes(),
                    (dir_b / name).read_bytes(),
                    f"同一整数种子下 {name} 字节不一致",
                )

    def test_different_seed_changes_sample(self) -> None:
        bundle_a = generate_dataset(seed=1)
        bundle_b = generate_dataset(seed=2)
        self.assertNotEqual(
            [row["timestamp"] for row in bundle_a["practice_rows"]],
            [row["timestamp"] for row in bundle_b["practice_rows"]],
        )

    def test_injection_single_resource_and_cold(self) -> None:
        bundle = generate_dataset(seed=7, injections={
            "active_students": 10, "cold_students": 2,
            "single_resource_skill": "SK-CABLE-ROUTE", "bad_records": False,
        })
        tagged = [row for row in bundle["catalog_rows"]
                  if "SK-CABLE-ROUTE" in row["skill_tags"].split(";")]
        self.assertEqual(len(tagged), 1)
        self.assertEqual(tagged[0]["resource_id"], "RES-MID-CABLE")
        self.assertEqual(bundle["meta"]["counts"]["cold_students"], 2)
        self.assertEqual(bundle["bad_practice_rows"], [])

    def test_embedded_truth_matches_catalog_links(self) -> None:
        bundle = generate_dataset(seed=DEFAULT_SEED)
        for row in bundle["catalog_rows"]:
            rid = row["resource_id"]
            if rid == "RES-BAD-TAG":
                continue
            truth_links = bundle["truth"]["true_links"][rid]["links"]
            for sid, weight in zip(row["skill_tags"].split(";"),
                                   row["skill_weights"].split(";")):
                self.assertIn(sid, truth_links)
                self.assertAlmostEqual(
                    truth_links[sid]["strength"], float(weight), places=2)


class ValidationAndAssociationTests(unittest.TestCase):
    def test_quarantine_codes_isolated(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = _generate_dir(Path(tmp))
            result = validate_dataset(data_dir, Config())
            codes = {entry["code"] for entry in result["quarantine"]}
            for expected in {"E1002", "E1003", "E1004", "E2001", "E2002", "E2003"}:
                self.assertIn(expected, codes, f"缺少错误码 {expected}")
            report = result["report"]
            self.assertEqual(report["quarantine_total"], len(result["quarantine"]))
            self.assertGreaterEqual(report["valid_counts"]["practices"], 250)
            self.assertGreaterEqual(report["valid_counts"]["exposures"], 2000)

    def test_association_table_sources_and_frequency(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = _generate_dir(Path(tmp))
            validated = validate_dataset(data_dir, Config())
            table = build_association_table(validated)
            self.assertGreater(len(table), 500)
            for row in table:
                self.assertTrue(row["sources"])
                self.assertEqual(
                    row["frequency"],
                    row["catalog_freq"] + row["exposure_freq"] + row["practice_freq"],
                )
                self.assertIn(row["sources"].split(";")[0],
                              {"catalog_annotation", "exposure_log", "practice_signal"})
            keys = [(r["student_id"], r["skill_id"], r["resource_id"]) for r in table]
            self.assertEqual(len(keys), len(set(keys)), "关联表主键必须唯一")
            exposure_rows = [r for r in table if "exposure_log" in r["sources"]]
            self.assertTrue(any(r["exposure_freq"] > 0 for r in exposure_rows))
            practice_rows = [r for r in table if "practice_signal" in r["sources"]]
            self.assertTrue(any(r["practice_freq"] > 0 for r in practice_rows))


class SplitAndPipelineTests(unittest.TestCase):
    def test_time_split_masking_and_samples(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = _generate_dir(Path(tmp))
            run_dir = Path(tmp) / "run"
            result = run_pipeline(data_dir, Config().with_overrides(
                bootstrap_iterations=100), run_dir=run_dir)
            self.assertTrue((run_dir / "report.md").exists())
            manifest = list(csv_dicts(run_dir / "sample_manifest.csv"))
            active = [r for r in manifest if r["segment"] == "active"]
            cold = [r for r in manifest if r["segment"] == "cold_start"]
            self.assertGreater(len(active), 40)
            self.assertEqual(len(cold), 16)
            self.assertTrue(any(int(r["masked_total"]) > 0 for r in active))
            for row in manifest:
                self.assertTrue(row["split_ts"] >= row["holdout_timestamp"]
                                or not row["holdout_timestamp"])
            masked = list(csv_dicts(run_dir / "masked_events.csv"))
            self.assertTrue(all(m["timestamp"] > m["split_ts"] for m in masked))
            # 所有评价样本的切分点之前事件计数字段存在
            self.assertTrue(all(int(r["exposure_pre_count"]) >= 0 for r in manifest))
            student_metrics = list(csv_dicts(run_dir / "student_metrics.csv"))
            self.assertEqual(len(student_metrics), 28)
            self.assertEqual(
                sum(1 for r in student_metrics if r["segment"] == "cold_start"), 4)
            for row in student_metrics:
                self.assertGreaterEqual(float(row["our_coverage_mean"]), 0.0)
                self.assertLessEqual(float(row["our_ndcg_mean"]), 1.0)

    def test_rerun_itemwise_identical(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            data_dir = _generate_dir(tmp_path)
            config = Config().with_overrides(bootstrap_iterations=100)
            run_a = tmp_path / "a"
            run_b = tmp_path / "b"
            run_pipeline(data_dir, config, run_dir=run_a)
            run_pipeline(data_dir, config, run_dir=run_b)
            report = compare_runs(run_a, run_b)
            self.assertTrue(report["identical"],
                            msg=json.dumps(report["drift_entries"][:5], ensure_ascii=False))
            self.assertEqual(report["ranking_samples_compared"], 77)

    def test_persisted_score_components_traceable(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            data_dir = _generate_dir(Path(tmp))
            run_dir = Path(tmp) / "run"
            run_pipeline(data_dir, Config().with_overrides(bootstrap_iterations=50),
                         run_dir=run_dir)
            cand = list(csv_dicts(run_dir / "candidate_scores.csv"))
            self.assertTrue(cand)
            for row in cand:
                total = (float(row["topic_contribution"])
                         + float(row["prof_contribution"])
                         + float(row["heat_contribution"]))
                self.assertAlmostEqual(total, float(row["score"]), places=5)
                self.assertIn(row["coverage_priority"], {"0", "1", "2"})
            evidence = [json.loads(line) for line in
                        (run_dir / "recommendation_evidence.jsonl").read_text(
                            encoding="utf-8").splitlines()]
            self.assertEqual(len(evidence), 77)
            for item in evidence:
                self.assertIn("constraint", item)
                self.assertTrue(item["constraint"]["rule"])
                self.assertTrue(item["recommendation_basis"])


class MetricsMathTests(unittest.TestCase):
    def test_ndcg_known_values(self) -> None:
        ids = ["a", "b", "c"]
        rel = {"a": 2, "b": 1, "c": 0}
        self.assertAlmostEqual(ndcg_at_k(ids, rel, ids, 3), 1.0, places=9)
        reversed_ids = ["c", "b", "a"]
        ideal = ["a", "b", "c"]
        self.assertAlmostEqual(ndcg_at_k(reversed_ids, rel, ideal, 3),
                               dcg_at_k([0, 1, 2], 3) / dcg_at_k([2, 1, 0], 3),
                               places=9)
        self.assertLess(ndcg_at_k(reversed_ids, rel, ideal, 3), 0.6)

    def test_bootstrap_ci_deterministic_and_bounded(self) -> None:
        values = [1.0, 1.0, 0.0, 0.0, 1.0]
        ci1 = bootstrap_ci(values, 500, seed=123, ci=0.95)
        ci2 = bootstrap_ci(values, 500, seed=123, ci=0.95)
        self.assertEqual(ci1, ci2)
        mean, low, high = ci1
        self.assertAlmostEqual(mean, 0.6)
        self.assertLessEqual(low, mean)
        self.assertGreaterEqual(high, mean)
        singleton = bootstrap_ci([0.7], 100, seed=1)
        self.assertEqual(singleton, (0.7, 0.7, 0.7))


class AcceptanceSuiteTests(unittest.TestCase):
    def test_full_acceptance_scenarios_pass(self) -> None:
        report = run_acceptance()
        failed = [c for c in report["checks"] if not c["passed"]]
        self.assertTrue(report["all_passed"],
                        msg="验收失败项: " + json.dumps(failed, ensure_ascii=False, indent=2))
        self.assertGreaterEqual(report["total_checks"], 20)

    def test_cli_generate_and_run_smoke(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            env = os.environ.copy()
            env["PYTHONPATH"] = str(SRC) + os.pathsep + env.get("PYTHONPATH", "")
            gen = subprocess.run(
                [sys.executable, "-m", "recwb.cli", "generate",
                 "--seed", "321", "--out", str(tmp_path / "data")],
                env=env, capture_output=True, text=True, cwd=str(ROOT),
            )
            self.assertEqual(gen.returncode, 0, msg=gen.stderr)
            run = subprocess.run(
                [sys.executable, "-m", "recwb.cli", "run",
                 "--data", str(tmp_path / "data"),
                 "--config", str(ROOT / "configs" / "default.json"),
                 "--out", str(tmp_path / "run")],
                env=env, capture_output=True, text=True, cwd=str(ROOT),
            )
            self.assertEqual(run.returncode, 0, msg=run.stderr)
            self.assertTrue((tmp_path / "run" / "report.md").exists())
            acc = subprocess.run(
                [sys.executable, "-m", "recwb.cli", "compare",
                 "--a", str(tmp_path / "run"), "--b", str(tmp_path / "run")],
                env=env, capture_output=True, text=True, cwd=str(ROOT),
            )
            self.assertEqual(acc.returncode, 0, msg=acc.stdout + acc.stderr)


def csv_dicts(path: Path):
    import csv

    with path.open("r", encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


if __name__ == "__main__":
    unittest.main(verbosity=2)
