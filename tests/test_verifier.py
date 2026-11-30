from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from kb_verification.entailment import evaluate_entailment
from kb_verification.intent_rewrite import build_rewrites, classify_intent
from kb_verification.pipeline import load_inputs, VerificationPipeline, run_pipeline
from kb_verification.segmentation import extract_all_citation_ids, split_atomic_statements
from kb_verification.text_utils import TermStatistics, build_lexicon, tokenize


ROOT = Path(__file__).resolve().parents[1]
FRAGMENTS = ROOT / "data" / "fragments.json"
QUERIES = ROOT / "data" / "queries.json"
DRAFTS = ROOT / "data" / "drafts.json"


class IntentAndRewriteTests(unittest.TestCase):
    def test_four_intents_are_classified(self) -> None:
        cases = {
            "上季度差旅报销标准调整后，住宿费上限是否仍按城市分级？": "政策解释",
            "差旅报销申请流程和审批步骤是什么？": "流程查询",
            "一线城市和二线城市住宿费报销上限有何差异？": "对比查询",
            "差旅报销申请最晚何时提交？": "事实查询",
        }
        for query, expected in cases.items():
            with self.subTest(query=query):
                self.assertEqual(classify_intent(query)["label"], expected)

    def test_rewrites_have_at_least_three_typed_candidates(self) -> None:
        query = "住宿费上限是否仍按城市分级？"
        intent = classify_intent(query)
        rewrites = build_rewrites(query, intent, set())
        self.assertGreaterEqual(len(rewrites), 3)
        for candidate in rewrites:
            self.assertTrue(candidate["rewrite_type"])
            self.assertEqual(candidate["source_intent"], intent["label"])


class SegmentationTests(unittest.TestCase):
    def test_citation_is_a_boundary_and_attaches_to_preceding_text(self) -> None:
        answer = "结论一[F001]；结论二。[F002] 结论三[F001][F002]。"
        atoms = split_atomic_statements(answer)
        self.assertEqual(len(atoms), 3)
        self.assertEqual(atoms[0]["citation_ids"], ["F001"])
        self.assertEqual(atoms[1]["citation_ids"], ["F002"])
        self.assertEqual(atoms[2]["citation_ids"], ["F001", "F002"])
        self.assertIn("citation:F001", atoms[0]["split_basis"])
        self.assertIn("semicolon", atoms[0]["split_basis"])

    def test_citation_extraction_supports_chinese_brackets(self) -> None:
        self.assertEqual(
            extract_all_citation_ids("甲【F001、F002】；乙[F003]。"),
            ["F001", "F002", "F003"],
        )


class EntailmentTests(unittest.TestCase):
    def test_negation_and_numeric_conflicts_are_detected(self) -> None:
        fragments = [
            {
                "fragment_id": "F1",
                "text": "差旅报销申请由部门负责人审批，住宿费上限为每人每晚800元。",
            }
        ]
        lexicon, _ = build_lexicon({}, fragments)
        statistics = TermStatistics([tokenize(fragments[0]["text"], lexicon)])

        strong = evaluate_entailment(
            "住宿费上限为每人每晚800元。",
            fragments[0]["text"],
            statistics,
            lexicon,
        )
        contradiction = evaluate_entailment(
            "差旅报销申请无需部门负责人审批。",
            fragments[0]["text"],
            statistics,
            lexicon,
        )
        self.assertEqual(strong["support_level"], "强支持")
        self.assertEqual(contradiction["support_level"], "存在矛盾")
        self.assertIn("negation_polarity_mismatch", contradiction["gap_reasons"])

    def test_specific_unit_mismatch_is_a_conflict(self) -> None:
        fragments = [{"fragment_id": "F1", "text": "住宿费上限为800元/晚。"}]
        lexicon, _ = build_lexicon({}, fragments)
        statistics = TermStatistics([tokenize(fragments[0]["text"], lexicon)])
        result = evaluate_entailment(
            "住宿费上限为800元/天。",
            fragments[0]["text"],
            statistics,
            lexicon,
        )
        self.assertEqual(result["support_level"], "存在矛盾")
        self.assertTrue(result["conflict"])

    def test_terse_numeric_atom_can_be_fully_supported(self) -> None:
        fragments = [{"fragment_id": "F1", "text": "住宿费上限为800元。"}]
        lexicon, _ = build_lexicon({}, fragments)
        statistics = TermStatistics([tokenize(fragments[0]["text"], lexicon)])
        result = evaluate_entailment("800元。", fragments[0]["text"], statistics, lexicon)
        self.assertEqual(result["support_level"], "强支持")


class PipelineSampleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        fragments, inverted, vector_space, queries, drafts = load_inputs(
            str(FRAGMENTS), str(QUERIES), str(DRAFTS)
        )
        cls.pipeline = VerificationPipeline(
            fragments, inverted, vector_space, queries, drafts
        )
        cls.report, cls.errors = cls.pipeline.run(batch=True)
        cls.results = {
            result["query_id"]: result
            for result in cls.report["results"]
            if result["status"] == "ok"
        }

    def test_batch_isolates_expected_business_errors(self) -> None:
        errors = {
            result["query_id"]: result["error"]["code"]
            for result in self.report["results"]
            if result["status"] == "error"
        }
        self.assertEqual(
            errors,
            {
                "Q5": "E_NO_QUERY",
                "Q6": "E_EMPTY_ANSWER",
                "Q7": "E_UNKNOWN_FRAGMENT",
                "Q8": "E_MISSING_CITATION",
            },
        )
        self.assertEqual(self.report["summary"]["queries_succeeded"], 4)
        self.assertEqual(self.report["summary"]["queries_failed"], 4)

    def test_statement_level_support_and_mismatch(self) -> None:
        q1 = self.results["Q1"]
        levels = {
            statement["statement_id"]: statement["support_level"]
            for statement in q1["statement_support_table"]
        }
        self.assertEqual(levels["S1"], "强支持")
        self.assertEqual(levels["S2"], "不支持")
        self.assertEqual(levels["S3"], "存在矛盾")
        self.assertEqual(levels["S4"], "强支持")
        self.assertEqual(levels["S6"], "部分支持")
        self.assertEqual(levels["S7"], "存在矛盾")
        self.assertEqual(levels["S8"], "不支持")

        mismatch = next(
            item
            for item in q1["citation_mismatches"]
            if item["citation_id"] == "F002"
        )
        self.assertEqual(mismatch["mismatch_type"], "shared_citation_partial_support")
        self.assertIn("S2", mismatch["unobtained_statement_ids"])

        weak_ids = {
            item["statement_id"]
            for item in q1["unsupported_or_weak_statements"]
        }
        self.assertTrue({"S2", "S3", "S6", "S7", "S8"}.issubset(weak_ids))
        for item in q1["unsupported_or_weak_statements"]:
            self.assertIsNotNone(item["closest_evidence"])

    def test_trusted_answer_removes_bad_and_marks_partial(self) -> None:
        q1 = self.results["Q1"]
        trusted = q1["trusted_answer"]
        self.assertNotIn("900元", trusted)
        self.assertNotIn("无需部门负责人审批", trusted)
        self.assertNotIn("酒店水单", trusted)
        self.assertIn("餐饮补贴", trusted)
        self.assertIn("仅部分证据支持", trusted)
        self.assertIn("S2", q1["removed_statement_ids"])
        self.assertIn("S6", q1["kept_limited_statement_ids"])

    def test_rewrite_ranking_and_gold_recall(self) -> None:
        for query_id in ("Q1", "Q2", "Q3", "Q4"):
            with self.subTest(query_id=query_id):
                result = self.results[query_id]
                self.assertGreaterEqual(len(result["rewrites"]), 3)
                scores = [item["scores"]["total"] for item in result["rewrites"]]
                self.assertEqual(scores, sorted(scores, reverse=True))
                self.assertEqual(result["retrieval_evaluation"]["union_recall"], 1.0)

    def test_expected_intents_match(self) -> None:
        for query_id in ("Q1", "Q2", "Q3", "Q4"):
            with self.subTest(query_id=query_id):
                self.assertTrue(self.results[query_id]["intent_evaluation"]["correct"])


class CliAndFileTests(unittest.TestCase):
    def test_cli_writes_report_and_returns_batch_success(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "report.json"
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "kb_verify.py"),
                    "--fragments",
                    str(FRAGMENTS),
                    "--queries",
                    str(QUERIES),
                    "--drafts",
                    str(DRAFTS),
                    "--output",
                    str(output),
                    "--batch",
                    "--quiet",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(process.returncode, 0, process.stderr)
            report = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(report["mode"], "batch")
            self.assertEqual(report["summary"]["queries_total"], 8)

    def test_run_pipeline_writes_fatal_input_error_report(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "report.json"
            report, errors = run_pipeline(
                str(Path(temporary) / "missing.json"),
                str(QUERIES),
                str(DRAFTS),
                str(output),
                batch=True,
            )
            self.assertEqual(len(errors), 1)
            self.assertEqual(report["results"][0]["error"]["code"], "E_INPUT")
            self.assertTrue(output.exists())

    def test_cli_returns_two_for_fatal_input_error(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            output = Path(temporary) / "report.json"
            process = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "kb_verify.py"),
                    "--fragments",
                    str(Path(temporary) / "missing.json"),
                    "--queries",
                    str(QUERIES),
                    "--drafts",
                    str(DRAFTS),
                    "--output",
                    str(output),
                    "--batch",
                    "--quiet",
                ],
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(process.returncode, 2)
            self.assertIn("E_INPUT", process.stderr)
            self.assertTrue(output.exists())


if __name__ == "__main__":
    unittest.main()

