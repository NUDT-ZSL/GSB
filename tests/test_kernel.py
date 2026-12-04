"""flowkernel 核验内核单元/集成测试（仅标准库 unittest）。

运行：cd 仓库根 && python3 -m unittest discover -s tests -v
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from flowkernel.accounting import (  # noqa: E402
    connect,
    finished_query_ids,
    init_schema,
    list_accounts,
    persist_evaluation,
    replace_generated_data,
)
from flowkernel.config import GeneratorConfig  # noqa: E402
from flowkernel.engine import BandAgg, compare_paths, evaluate_query  # noqa: E402
from flowkernel.generator import build_templates, generate_records  # noqa: E402
from flowkernel.normalize import (  # noqa: E402
    MONTH_BARE_INT,
    MONTH_BARE_STRING,
    MONTH_CN_STRING,
    MONTH_DASH_STRING,
    MONTH_DOT_STRING,
    MONTH_YYYYMM_DIGITS,
    MONTH_YYYYMM_INT,
    MONTH_SLASH_STRING,
    ProvinceDictionary,
    normalize_month,
    normalize_query_params,
)
from flowkernel.partitions import build_partitions, load_registry  # noqa: E402
from flowkernel.prune import build_predicate_expr, decide_partitions  # noqa: E402
from flowkernel.report import crosscheck_accounts  # noqa: E402


def make_temp_config(tmp: Path, seed: int = 20230707, record_count: int = 480) -> GeneratorConfig:
    cfg = GeneratorConfig(
        seed=seed,
        record_count=record_count,
        config_path=str(tmp / "generator_config.json"),
        db_path=str(tmp / "kernel.db"),
        records_path=str(tmp / "records.jsonl"),
        templates_path=str(tmp / "query_templates.json"),
    )
    cfg.save(cfg.config_path)
    return cfg


class NormalizationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = GeneratorConfig()
        self.provinces = ProvinceDictionary(self.cfg.provinces)

    def test_month_accepted_forms(self) -> None:
        cases = [
            ("2023-07", 202307, MONTH_DASH_STRING),
            ("2023-7", 202307, MONTH_DASH_STRING),
            (202307, 202307, MONTH_YYYYMM_INT),
            ("202307", 202307, MONTH_YYYYMM_DIGITS),
            ("2023/07", 202307, MONTH_SLASH_STRING),
            ("2023.07", 202307, MONTH_DOT_STRING),
            ("2023年7月", 202307, MONTH_CN_STRING),
            (7, 202307, MONTH_BARE_INT),
            ("7", 202307, MONTH_BARE_STRING),
        ]
        for raw, expected_ym, expected_branch in cases:
            with self.subTest(raw=raw):
                step = normalize_month(raw, self.cfg.default_bare_month_year)
                self.assertTrue(step.ok, msg=step.reason)
                self.assertEqual(step.normalized, expected_ym)
                self.assertEqual(step.branch, expected_branch)

    def test_month_invalid_forms(self) -> None:
        for raw in ("2023-13", 202313, 13, "abc", "", "2023-00", 202399):
            with self.subTest(raw=raw):
                step = normalize_month(raw, self.cfg.default_bare_month_year)
                self.assertFalse(step.ok)
                self.assertEqual(step.code, "E_PARAM_UNNORMALIZED")
                self.assertIsNone(step.normalized)

    def test_month_absent(self) -> None:
        step = normalize_month(None, 2023)
        self.assertTrue(step.ok)
        self.assertIsNone(step.normalized)
        self.assertEqual(step.branch, "month_absent")

    def test_province_forms(self) -> None:
        ok_cases = [
            ("广东省", "44", "province_full_name"),
            ("广东", "44", "province_short_name"),
            ("广西壮族自治区", "45", "province_full_name"),
            ("广西", "45", "province_short_name"),
            ("北京市", "11", "province_full_name"),
            ("44", "44", "province_code_string"),
            (44, "44", "province_code_integer"),
            (11, "11", "province_code_integer"),
        ]
        for raw, code, branch in ok_cases:
            with self.subTest(raw=raw):
                step = self.provinces.normalize(raw)
                self.assertTrue(step.ok, msg=step.reason)
                self.assertEqual(step.normalized, code)
                self.assertEqual(step.branch, branch)

    def test_province_unknown(self) -> None:
        for raw in ("99", 99, "广东省份", "不存在省"):
            with self.subTest(raw=raw):
                step = self.provinces.normalize(raw)
                self.assertFalse(step.ok)
                self.assertEqual(step.code, "E_PROVINCE_UNKNOWN")

    def test_query_level_fallback_codes(self) -> None:
        bad_month = normalize_query_params({"month": "2023-13"}, self.cfg)
        self.assertTrue(bad_month.needs_fallback)
        self.assertEqual(bad_month.fallback_code, "E_PARAM_UNNORMALIZED")

        bad_province = normalize_query_params({"province": 99}, self.cfg)
        self.assertTrue(bad_province.needs_fallback)
        self.assertEqual(bad_province.fallback_code, "E_PROVINCE_UNKNOWN")

        mixed = normalize_query_params(
            {"province": "44", "month_start": "2023-02", "month_end": "2023-13"}, self.cfg
        )
        self.assertTrue(mixed.needs_fallback)
        self.assertEqual(mixed.fallback_code, "E_PARAM_UNNORMALIZED")
        self.assertEqual(mixed.province_code, "44")  # 已成功归一的条件保留


class PipelineTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = tempfile.TemporaryDirectory()
        cls.tmp_path = Path(cls.tmp.name)
        cls.cfg = make_temp_config(cls.tmp_path)
        cls.records = generate_records(cls.cfg)
        cls.templates = build_templates(cls.cfg)
        cls.conn = connect(cls.cfg.db_file)
        init_schema(cls.conn)
        replace_generated_data(cls.conn, cls.cfg, cls.records, cls.templates)
        cls.build_report = build_partitions(cls.conn, cls.cfg)
        cls.registry = load_registry(cls.conn)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.conn.close()
        cls.tmp.cleanup()

    def test_dataset_shape_and_skew(self) -> None:
        self.assertEqual(len(self.records), self.cfg.record_count)
        self.assertEqual(self.build_report["partition_count"], 12 * 8)
        self.assertEqual(self.build_report["total_rows"], self.cfg.record_count)
        codes = {r["province_code"] for r in self.records}
        self.assertEqual(len(codes), 12)

    def test_all_queries_match_baseline_and_ledger(self) -> None:
        for template in self.templates:
            with self.subTest(query=template["query_id"]):
                payload = evaluate_query(self.conn, self.cfg, template, self.registry)
                persist_evaluation(self.conn, payload)
                self.assertEqual(payload["verdict"], "MATCH", msg=payload["mismatches"])
                self.assertEqual(
                    payload["pruned_people_total"], payload["baseline_people_total"]
                )
                self.assertEqual(payload["pruned_age"], payload["baseline_age"])

        accounts = list_accounts(self.conn)
        self.assertEqual(len(accounts), 26)
        self.assertTrue(all(a["check_verdict"] == "MATCH" for a in accounts))
        self.assertTrue(all(a["result_released"] == 1 for a in accounts))

        cc = crosscheck_accounts(self.conn, self.cfg)
        self.assertTrue(all(item["ok"] for item in cc), msg=[i for i in cc if not i["ok"]])

    def test_fallback_queries_scan_all_and_record_codes(self) -> None:
        by_id = {a["query_id"]: a for a in list_accounts(self.conn)}
        param_fallbacks = {"Q020", "Q021", "Q022", "Q025", "Q026"}
        province_fallbacks = {"Q023", "Q024"}
        for qid in param_fallbacks:
            account = by_id[qid]
            self.assertEqual(account["fallback_code"], "E_PARAM_UNNORMALIZED")
            self.assertEqual(account["hit_partition_count"], 96)
            self.assertEqual(account["scanned_rows"], account["baseline_scanned_rows"])
            self.assertEqual(account["fallback_count"], 1)
        for qid in province_fallbacks:
            account = by_id[qid]
            self.assertEqual(account["fallback_code"], "E_PROVINCE_UNKNOWN")
            self.assertEqual(account["hit_partition_count"], 96)

    def test_q001_precise_partition_and_manual_recompute(self) -> None:
        template = next(t for t in self.templates if t["query_id"] == "Q001")
        payload = evaluate_query(self.conn, self.cfg, template, self.registry)
        self.assertEqual([h["partition_id"] for h in payload["hit_partitions"]], ["P_44_202307"])
        summary = next(r for r in self.registry if r["partition_id"] == "P_44_202307")
        self.assertEqual(payload["scanned_rows"], summary["row_count"])

        manual = self.conn.execute(
            "SELECT COUNT(*) n, COALESCE(SUM(person_count),0) people FROM flow_records "
            "WHERE province_code='44' AND stat_month=202307"
        ).fetchone()
        self.assertEqual(payload["pruned_people_total"], manual["people"])
        self.assertEqual(payload["scanned_rows"], manual["n"])

    def test_bare_month_converges_with_dash_string(self) -> None:
        q001 = next(t for t in self.templates if t["query_id"] == "Q001")
        q004 = next(t for t in self.templates if t["query_id"] == "Q004")
        p1 = evaluate_query(self.conn, self.cfg, q001, self.registry)
        p4 = evaluate_query(self.conn, self.cfg, q004, self.registry)
        self.assertEqual(
            [h["partition_id"] for h in p1["hit_partitions"]],
            [h["partition_id"] for h in p4["hit_partitions"]],
        )
        self.assertEqual(p1["pruned_age"], p4["pruned_age"])
        self.assertEqual(p1["pruned_people_total"], p4["pruned_people_total"])

    def test_predicate_expressions(self) -> None:
        cfg = self.cfg
        n1 = normalize_query_params({"province": "广东省", "month": "2023-07"}, cfg)
        expr1, kind1 = build_predicate_expr(n1)
        self.assertIn("province_code = '44'", expr1)
        self.assertIn("stat_month = 202307", expr1)
        self.assertEqual(kind1, "province_eq_month_eq")

        n9 = normalize_query_params(
            {"province": "32", "month_start": "2023-02", "month_end": 202306}, cfg
        )
        expr9, kind9 = build_predicate_expr(n9)
        self.assertIn("stat_month BETWEEN 202302 AND 202306", expr9)
        self.assertEqual(kind9, "province_eq_month_range")

        n20 = normalize_query_params({"month": "2023-13"}, cfg)
        expr20, kind20 = build_predicate_expr(n20)
        self.assertEqual(expr20, "1 = 1")
        self.assertEqual(kind20, "fallback_constant_true")

        n18 = normalize_query_params({"age_band": "18-29"}, cfg)
        expr18, kind18 = build_predicate_expr(n18)
        self.assertEqual(expr18, "1 = 1")
        self.assertEqual(kind18, "no_key_conditions")

    def test_mismatch_localization_and_rejection_flag(self) -> None:
        from flowkernel.prune import PartitionDecision

        band_keys = [b.key for b in self.cfg.age_bands]
        decision_a = PartitionDecision(
            partition_id="P_44_202301", table_name="rec_p44_202301",
            province_code="44", stat_month=202301, hit=True,
            province_ok=True, month_ok=True, scan_rows=10, reason="hit",
        )
        decision_b = PartitionDecision(
            partition_id="P_44_202307", table_name="rec_p44_202307",
            province_code="44", stat_month=202307, hit=True,
            province_ok=True, month_ok=True, scan_rows=20, reason="hit",
        )
        baseline_contrib = {
            "P_44_202301": BandAgg({"18-29": 5}, matched_rows=2),
            "P_44_202307": BandAgg({"18-29": 9, "30-44": 4}, matched_rows=3),
        }
        # 模拟裁剪错误地漏掉 P_44_202307：裁剪路径只保留 A 分区贡献
        pruned_contrib = {
            "P_44_202301": BandAgg({"18-29": 5}, matched_rows=2),
        }
        comparison = compare_paths(
            [decision_a, decision_b], pruned_contrib, baseline_contrib, band_keys
        )
        self.assertEqual(comparison["verdict"], "MISMATCH")
        located = {item["partition_id"]: item for item in comparison["mismatches"]}
        self.assertIn("P_44_202307", located)
        band_diffs = {
            (item["partition_id"], item["age_band"]): item
            for item in comparison["mismatches"]
        }
        self.assertEqual(band_diffs[("P_44_202307", "18-29")]["pruned_people"], 0)
        self.assertEqual(band_diffs[("P_44_202307", "18-29")]["baseline_people"], 9)
        self.assertEqual(band_diffs[("P_44_202307", "30-44")]["delta"], -4)

        # 账目落库时 MISMATCH 必须拒绝放行
        template = next(t for t in self.templates if t["query_id"] == "Q001")
        payload = evaluate_query(self.conn, self.cfg, template, self.registry)
        payload["verdict"] = "MISMATCH"
        payload["mismatches"] = comparison["mismatches"]
        persist_evaluation(self.conn, payload)
        account = list_accounts(self.conn, "Q001")[0]
        self.assertEqual(account["check_verdict"], "MISMATCH")
        self.assertEqual(account["result_released"], 0)


class ResumeTests(unittest.TestCase):
    def test_resume_skips_completed_and_retries_missing(self) -> None:
        import shutil
        from flowkernel.cli import run_queries

        tmp = tempfile.mkdtemp()
        try:
            cfg = make_temp_config(Path(tmp), seed=7, record_count=300)
            records = generate_records(cfg)
            templates = build_templates(cfg)
            conn = connect(cfg.db_file)
            init_schema(conn)
            replace_generated_data(conn, cfg, records, templates)
            build_partitions(conn, cfg)
            conn.close()

            outcome1 = run_queries(cfg, verbose=False)
            self.assertEqual(outcome1.processed, 26)
            self.assertEqual(outcome1.mismatched, 0)

            outcome2 = run_queries(cfg, verbose=False)
            self.assertEqual(outcome2.processed, 0)
            self.assertEqual(outcome2.skipped, 26)

            conn = connect(cfg.db_file)
            self.assertEqual(
                {a["query_id"] for a in list_accounts(conn)}, finished_query_ids(conn)
            )
            attempts_before = conn.execute(
                "SELECT attempts FROM query_account WHERE query_id='Q003'"
            ).fetchone()["attempts"]
            self.assertEqual(attempts_before, 1)
            conn.execute("DELETE FROM query_partition_decisions WHERE query_id='Q003'")
            conn.execute("DELETE FROM query_account WHERE query_id='Q003'")
            conn.commit()
            conn.close()

            outcome3 = run_queries(cfg, verbose=False)
            self.assertEqual(outcome3.processed, 1)
            self.assertEqual(outcome3.skipped, 25)

            conn = connect(cfg.db_file)
            attempts_after = conn.execute(
                "SELECT attempts FROM query_account WHERE query_id='Q003'"
            ).fetchone()["attempts"]
            self.assertEqual(attempts_after, 1)  # 重新插入的账目从第 1 次求值计
            conn.close()

            outcome4 = run_queries(cfg, query_id="Q001", verbose=False)
            self.assertEqual(outcome4.processed, 1)  # 显式 --query-id 强制重算单条
            conn = connect(cfg.db_file)
            self.assertEqual(
                conn.execute("SELECT attempts FROM query_account WHERE query_id='Q001'").fetchone()["attempts"],
                2,
            )
            conn.close()
        finally:
            shutil.rmtree(tmp, ignore_errors=True)


class CliSubprocessTests(unittest.TestCase):
    def test_cli_full_flow_with_temp_config(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            cfg = make_temp_config(tmp_path, seed=11, record_count=260)
            config_arg = str(cfg.config_path)

            def run_cli(*args: str) -> subprocess.CompletedProcess[str]:
                return subprocess.run(
                    [sys.executable, "-m", "flowkernel", *args, "--config", config_arg],
                    cwd=str(ROOT), capture_output=True, text=True, timeout=120,
                )

            for command in ("generate", "partition", "run", "crosscheck"):
                proc = run_cli(command)
                self.assertEqual(proc.returncode, 0, msg=proc.stderr + proc.stdout)
            report = run_cli("report", "--table")
            self.assertEqual(report.returncode, 0, msg=report.stderr)
            self.assertIn("Q001", report.stdout)
            self.assertIn("MATCH", report.stdout)
            cross = run_cli("crosscheck")
            self.assertIn("交叉核对通过 26/26", cross.stdout)
            parts = run_cli("partitions", "--province", "44", "--month", "202307")
            self.assertIn("P_44_202307", parts.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=2)
