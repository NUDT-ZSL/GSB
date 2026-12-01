from __future__ import annotations

import json
import shutil
import sqlite3
import tempfile
import unittest
from pathlib import Path

from contract_review.graph import query_graph
from contract_review.pipeline import ReviewPipeline


ROOT = Path(__file__).resolve().parents[1]
SAMPLE = ROOT / "samples" / "lease_case"


class PipelineAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.work = Path(self.temp_dir.name)
        self.output = self.work / "review.json"
        self.db = self.work / "graph.sqlite3"
        self.snapshots = self.work / "snapshots"

    def tearDown(self) -> None:
        self.temp_dir.cleanup()

    def _run(
        self,
        contract_dir: Path = SAMPLE,
        topics: list[str] | None = None,
        output: Path | None = None,
    ) -> dict:
        return ReviewPipeline(
            contract_dir=contract_dir,
            topics=topics or ["all"],
            db_path=self.db,
            snapshot_dir=self.snapshots,
        ).run(output or self.output)

    def test_conflicts_current_versions_and_quotes(self) -> None:
        result = self._run(topics=["rent", "termination"])
        clauses = {clause["clause_id"]: clause for clause in result["clauses"]}

        self.assertEqual(clauses["main_contract:c003"]["effective_interval"]["end"], "2024-05-20")
        self.assertEqual(clauses["main_contract:c003"]["version_status"], "superseded")
        self.assertEqual(clauses["supplement_01:c002"]["version_status"], "current")
        self.assertEqual(
            clauses["supplement_01:c002"]["missing_elements"][0]["element"], "rent_amount"
        )

        triples = {
            (
                relation["triple"]["subject"],
                relation["triple"]["predicate"],
                relation["triple"]["object"],
            )
            for relation in result["relations"]
        }
        self.assertEqual(
            triples,
            {
                ("supplement_01:c002", "modify", "main_contract:c003"),
                ("supplement_01:c003", "replace", "main_contract:c005"),
            },
        )

        conflicts = {conflict["conflict_type"]: conflict for conflict in result["conflicts"]}
        self.assertEqual(
            set(conflicts),
            {"rent_adjustment_conflict", "termination_condition_conflict"},
        )
        rent = conflicts["rent_adjustment_conflict"]
        self.assertEqual(rent["side_a"]["clause_id"], "main_contract:c003")
        self.assertEqual(rent["side_b"]["clause_id"], "supplement_01:c002")
        self.assertIn("递增5%", rent["side_a"]["quote"])
        self.assertIn("市场评估价调整", rent["side_b"]["quote"])
        self.assertEqual(
            rent["current_version_conclusion"]["current_clause_ids"],
            ["supplement_01:c002"],
        )

        termination = conflicts["termination_condition_conflict"]
        self.assertIn("六十日", termination["side_a"]["quote"])
        self.assertIn("三十日", termination["side_b"]["quote"])
        self.assertEqual(
            termination["current_version_conclusion"]["current_clause_ids"],
            ["supplement_01:c003"],
        )

        self.assertEqual(result["evaluation"]["entities"]["overall"]["f1"], 1.0)
        self.assertEqual(result["evaluation"]["relations"]["overall"]["f1"], 1.0)
        self.assertEqual(result["snapshot"]["graph"], {"node_count": 10, "edge_count": 2})
        self.assertEqual(result["snapshot"]["conflict_count"], 2)

        connection = sqlite3.connect(self.db)
        try:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM clauses").fetchone()[0], 10)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM relations").fetchone()[0], 2)
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM conflicts").fetchone()[0], 2)
        finally:
            connection.close()

        all_result = self._run(topics=["all"], output=self.work / "review-all.json")
        self.assertEqual(len(all_result["relation_reviews"]), 1)
        self.assertIn(
            "模板匹配不完整",
            all_result["relation_reviews"][0]["missing_reasons"][0],
        )

    def test_same_contract_version_is_byte_stable(self) -> None:
        self._run(topics=["rent", "termination"])
        first_output = self.output.read_bytes()
        first_snapshot = (self.snapshots / "latest.json").read_bytes()

        self._run(topics=["rent", "termination"])
        second_output = self.output.read_bytes()
        second_snapshot = (self.snapshots / "latest.json").read_bytes()

        self.assertEqual(first_output, second_output)
        self.assertEqual(first_snapshot, second_snapshot)
        snapshot = json.loads(second_snapshot)
        self.assertEqual(snapshot["graph"]["node_count"], 10)
        self.assertEqual(snapshot["conflict_count"], 2)

    def test_version_change_reports_current_clause_changes(self) -> None:
        case_dir = self.work / "lease_case"
        shutil.copytree(SAMPLE, case_dir)
        self._run(contract_dir=case_dir, topics=["rent", "termination"])

        (case_dir / "contracts" / "supplement_02.txt").write_text(
            """标题: 商业地产租赁合同补充协议（二）
文档类型: 补充协议
合同编号: SUP-2024-002
主合同编号: MAIN-2023-001
文档别名: 补充协议二,补充协议（二）
版本号: 1
签署日期: 2024-09-10

第一条 租金调整
本补充协议第一条变更补充协议一第二条关于租金调整的约定。
自第三个租赁年度起，租金按市场评估价下浮5%调整。
""",
            encoding="utf-8",
        )
        result = self._run(
            contract_dir=case_dir,
            topics=["rent", "termination"],
            output=self.work / "review-v2.json",
        )

        comparison = result["snapshot_comparison"]
        self.assertEqual(comparison["status"], "version_changed")
        changes = {
            change["topic"]: change for change in comparison["changed_current_versions"]
        }
        self.assertEqual(changes["rent"]["before"], ["supplement_01:c002"])
        self.assertEqual(changes["rent"]["after"], ["supplement_02:c001"])
        self.assertEqual(changes["rent"]["added"], ["supplement_02:c001"])
        self.assertEqual(changes["rent"]["removed"], ["supplement_01:c002"])
        self.assertNotIn("termination", changes)

    def test_same_date_and_version_overlap_is_ambiguous(self) -> None:
        case_dir = self.work / "ambiguous"
        contracts = case_dir / "contracts"
        contracts.mkdir(parents=True)
        shutil.copy(SAMPLE / "clause_types.json", case_dir / "clause_types.json")
        shutil.copy(
            SAMPLE / "relation_templates.json", case_dir / "relation_templates.json"
        )
        common = """文档类型: {doc_type}
合同编号: {contract_no}
版本号: 1
签署日期: 2024-01-01

第一条 租金调整
首个租赁年度月租金为人民币50,000元。
自第二个租赁年度起，租金每年递增{rate}%。
"""
        (contracts / "main_contract.txt").write_text(
            "标题: 主合同\n" + common.format(doc_type="主合同", contract_no="M-1", rate=5),
            encoding="utf-8",
        )
        (contracts / "supplement_01.txt").write_text(
            "标题: 补充协议\n"
            + common.format(doc_type="补充协议", contract_no="S-1", rate=8),
            encoding="utf-8",
        )

        result = self._run(contract_dir=case_dir, topics=["rent"])
        resolution = result["version_resolution"]["topics"]["rent"]
        self.assertEqual(resolution["status"], "ambiguous")
        self.assertTrue(resolution["ambiguous"])
        self.assertEqual(
            resolution["current_clause_ids"],
            ["main_contract:c001", "supplement_01:c001"],
        )
        self.assertTrue(result["conflicts"])
        self.assertEqual(
            result["conflicts"][0]["current_version_conclusion"]["resolution_status"],
            "unresolved_overlap",
        )

    def test_graph_query_uses_as_of_time(self) -> None:
        self._run(topics=["rent", "termination"])
        before_amendment = query_graph(self.db, "rent", "2024-03-01")
        self.assertEqual(before_amendment["active_clause_ids"], ["main_contract:c003"])

        at_amendment = query_graph(self.db, "rent", "2024年5月20日")
        self.assertEqual(at_amendment["active_clause_ids"], ["supplement_01:c002"])
        self.assertEqual(
            at_amendment["snapshot_current_clause_ids"], ["supplement_01:c002"]
        )


if __name__ == "__main__":
    unittest.main()
