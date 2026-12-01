"""声明自相矛盾/引用不存在行时的拒绝记录与故障隔离测试。"""

from __future__ import annotations

import unittest
from pathlib import Path

from handover_sim.model import load_config, load_handover_file, load_json
from handover_sim.planner import run_batch, run_manifest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "samples" / "isolation_config.json")
BAD = load_json(ROOT / "samples" / "manifests" / "ho_bad_declarations.json")


class DeclarationValidationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = run_manifest(BAD, CONFIG, source="ho_bad_declarations.json")

    def test_rejections_are_locatable_to_manifest_and_txn(self) -> None:
        rejections = self.report["validation"]["rejections"]
        pairs = {(r["txn_id"], r["code"]) for r in rejections}
        self.assertIn(("T22", "ORDER_TIMESTAMP_REVERSAL"), pairs)
        self.assertIn(("T22", "COMPLETION_BEFORE_OP"), pairs)
        self.assertIn(("T23", "UNKNOWN_ROW"), pairs)
        self.assertIn(("T23", "UNKNOWN_TABLE"), pairs)

        for rejection in rejections:
            self.assertEqual(rejection["manifest_id"], "HO-BAD-03")
            self.assertTrue(rejection["txn_id"])
            self.assertTrue(rejection["detail"])

        # UNKNOWN_ROW 明细必须包含不存在的行标识
        unknown_row = next(r for r in rejections if r["code"] == "UNKNOWN_ROW")
        self.assertIn("BC-GHOST", unknown_row["detail"])

    def test_invalid_txns_excluded_but_others_continue(self) -> None:
        validation = self.report["validation"]
        self.assertEqual(set(validation["invalid_txn_ids"]), {"T22", "T23"})
        self.assertEqual(validation["valid_txn_ids"], ["T21", "T24"])

        outcomes = {o["txn_id"]: o for o in self.report["txn_outcomes"]}
        self.assertNotIn("T22", outcomes)
        self.assertNotIn("T23", outcomes)
        # T21 正常完成；T24 按声明中止并释放 HR-G3
        self.assertEqual(outcomes["T21"]["simulated_status"], "committed")
        self.assertEqual(outcomes["T21"]["committed_at_ms"], 15)
        self.assertEqual(outcomes["T24"]["simulated_status"], "aborted")
        self.assertEqual(outcomes["T24"]["aborted_at_ms"], 12)

        edges = self.report["wait_graph"]["edges"]
        self.assertEqual(len(edges), 1)
        edge = edges[0]
        self.assertEqual(
            (edge["from_txn"], edge["to_txn"], edge["resource"]),
            ("T21", "T24", "record:HR-G3"),
        )
        self.assertEqual((edge["since_ms"], edge["until_ms"], edge["wait_ms"]),
                         (5, 12, 7))

        verdicts = {(v["txn_id"], v["verdict"]): v for v in self.report["lock_verdicts"]}
        self.assertIn(("T21", "GRANTED"), verdicts)
        self.assertIn(("T24", "GRANTED"), verdicts)

    def test_batch_run_continues_after_bad_manifest(self) -> None:
        docs = load_handover_file(ROOT / "samples" / "handover_batch_20261202.json")
        reports = run_batch(docs, CONFIG)
        self.assertEqual(len(reports), 3)
        by_id = {r["manifest_id"]: r for r in reports}
        self.assertEqual(len(by_id["HO-BAD-03"]["validation"]["rejections"]), 4)
        self.assertTrue(by_id["HO-REV-01"]["deadlock"]["detected"])
        self.assertFalse(by_id["HO-OK-02"]["deadlock"]["detected"])


if __name__ == "__main__":
    unittest.main()
