"""人工反向加锁样本的等待图方向、死锁环、计时与回滚集合断言。"""

from __future__ import annotations

import unittest
from pathlib import Path

from handover_sim.model import load_config, load_json
from handover_sim.planner import run_manifest
from handover_sim.waitgraph import assert_rollback_subset_of_cycles

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "samples" / "isolation_config.json")
GOLDEN = load_json(ROOT / "samples" / "manifests" / "ho_reversal_deadlock.json")


class ReversalDeadlockTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.report = run_manifest(GOLDEN, CONFIG, source="ho_reversal_deadlock.json")

    def test_wait_edge_directions_and_integer_durations(self) -> None:
        edges = self.report["wait_graph"]["edges"]
        self.assertEqual(len(edges), 2)
        by_pair = {(e["from_txn"], e["to_txn"]): e for e in edges}

        edge_t1_to_t2 = by_pair[("T1", "T2")]
        self.assertEqual(edge_t1_to_t2["resource"], "container:CT-B2002")
        self.assertEqual((edge_t1_to_t2["since_ms"], edge_t1_to_t2["until_ms"]),
                         (10, 20))
        self.assertIsInstance(edge_t1_to_t2["wait_ms"], int)
        self.assertEqual(edge_t1_to_t2["wait_ms"], 10)
        self.assertEqual(edge_t1_to_t2["outcome"], "VICTIM_ABORTED")
        self.assertEqual(
            edge_t1_to_t2["wait_ms"],
            edge_t1_to_t2["until_ms"] - edge_t1_to_t2["since_ms"],
        )

        edge_t2_to_t1 = by_pair[("T2", "T1")]
        self.assertEqual(edge_t2_to_t1["resource"], "barcode:BC-A1001")
        self.assertEqual(edge_t2_to_t1["wait_ms"], 10)
        self.assertEqual(edge_t2_to_t1["outcome"], "GRANTED_AFTER_WAIT")

    def test_lock_verdicts_include_block_and_conflict_reject_with_opponent(self) -> None:
        verdicts = self.report["lock_verdicts"]
        blocked = [v for v in verdicts if v["verdict"] == "BLOCKED"]
        rejected = [v for v in verdicts if v["verdict"] == "REJECTED"]
        granted = [v for v in verdicts if v["verdict"] == "GRANTED"]

        self.assertEqual(
            {(v["txn_id"], v["resource"], v["opponent_txn"]) for v in blocked},
            {
                ("T1", "container:CT-B2002", "T2"),
                ("T2", "barcode:BC-A1001", "T1"),
            },
        )
        self.assertEqual(len(rejected), 1)
        victim_reject = rejected[0]
        self.assertEqual((victim_reject["txn_id"], victim_reject["resource"]),
                         ("T1", "container:CT-B2002"))
        self.assertEqual(victim_reject["opponent_txn"], "T2")
        self.assertEqual(victim_reject["reason"], "DEADLOCK_VICTIM")
        # 每次加锁都有成功判定，且带模式
        self.assertTrue(any(v["txn_id"] == "T1" and v["verdict"] == "GRANTED"
                            and v["mode"] == "X" for v in granted))

    def test_cycle_ring_transactions_and_resources(self) -> None:
        deadlock = self.report["deadlock"]
        self.assertTrue(deadlock["detected"])
        self.assertEqual(deadlock["detected_at_ms"], 20)
        self.assertEqual(len(deadlock["cycles"]), 1)
        cycle = deadlock["cycles"][0]
        self.assertEqual(cycle["cycle_id"], "C1")
        self.assertEqual(cycle["txns"], ["T1", "T2"])
        self.assertEqual(
            cycle["resources"],
            ["container:CT-B2002", "barcode:BC-A1001"],
        )
        edge_pairs = {(e["from_txn"], e["to_txn"], e["resource"]) for e in cycle["edges"]}
        self.assertEqual(
            edge_pairs,
            {
                ("T1", "T2", "container:CT-B2002"),
                ("T2", "T1", "barcode:BC-A1001"),
            },
        )

    def test_priority_based_rollback_set_is_exactly_cycle_members(self) -> None:
        deadlock = self.report["deadlock"]
        # T1 priority=3 低于 T2 priority=9，受害者必须是 T1
        self.assertEqual(deadlock["rollback_set"], ["T1"])
        self.assertTrue(
            assert_rollback_subset_of_cycles(
                deadlock["rollback_set"], deadlock["cycles"]
            )
        )
        plan = deadlock["rollback_plan"]
        self.assertEqual(len(plan), 1)
        entry = plan[0]
        self.assertEqual(entry["txn_id"], "T1")
        self.assertEqual(entry["priority"], 3)
        self.assertEqual(entry["cycle_id"], "C1")
        actions_text = "\n".join(entry["actions"])
        self.assertIn("REJECT_LOCK", actions_text)
        self.assertIn("RELEASE_LOCK T1 释放持有的 barcode:BC-A1001", actions_text)
        self.assertIn("ROLLBACK_WRITE T1", actions_text)

        outcomes = {o["txn_id"]: o for o in self.report["txn_outcomes"]}
        self.assertEqual(outcomes["T1"]["simulated_status"], "aborted")
        self.assertEqual(outcomes["T1"]["aborted_at_ms"], 20)
        self.assertEqual(outcomes["T1"]["abort_reason"], "DEADLOCK_VICTIM")
        self.assertEqual(outcomes["T2"]["simulated_status"], "committed")
        self.assertEqual(outcomes["T2"]["committed_at_ms"], 30)
        # 环外事务（T0/T3/读者）不受回滚影响
        for outside in ("T0", "T3", "R-RC1"):
            self.assertEqual(outcomes[outside]["simulated_status"], "committed")

    def test_no_fabricated_wait_when_logical_clock_does_not_advance(self) -> None:
        # T1 与 T2 在同一逻辑时刻 t=0 竞争同一行，T1 同刻提交释放：
        # 阻塞与放行时间戳相同，等待时长必须为整数 0。
        manifest = {
            "manifest_id": "HO-ZERO-WAIT",
            "tables": {
                name: {"rows": [{"row_id": f"{name.upper()}-Z",
                                 "initial_version": 1,
                                 "initial_committed_at_ms": 0}]}
                for name in ("barcode", "container", "record")
            },
            "transactions": [
                {
                    "txn_id": "T1", "priority": 5, "start_at_ms": 0,
                    "completion": {"status": "committed", "at_ms": 0},
                    "lock_order": [{"at_ms": 0, "table": "barcode",
                                    "row": "BARCODE-Z", "mode": "X"}],
                    "writes": [], "reads": [],
                },
                {
                    "txn_id": "T2", "priority": 5, "start_at_ms": 0,
                    "completion": {"status": "committed", "at_ms": 0},
                    "lock_order": [{"at_ms": 0, "table": "barcode",
                                    "row": "BARCODE-Z", "mode": "X"}],
                    "writes": [], "reads": [],
                },
            ],
        }
        # 修正行标识与样本一致
        manifest["tables"]["barcode"]["rows"][0]["row_id"] = "BC-Z"
        for txn in manifest["transactions"]:
            txn["lock_order"][0]["row"] = "BC-Z"

        report = run_manifest(manifest, CONFIG, source="zero-wait")
        self.assertEqual(report["validation"]["rejections"], [])
        edges = report["wait_graph"]["edges"]
        self.assertEqual(len(edges), 1)
        edge = edges[0]
        self.assertEqual((edge["since_ms"], edge["until_ms"]), (0, 0))
        self.assertEqual(edge["wait_ms"], 0)
        self.assertIsInstance(edge["wait_ms"], int)


if __name__ == "__main__":
    unittest.main()
