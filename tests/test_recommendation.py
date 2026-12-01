"""推荐交接顺序与隔离级别配置测试：规范序重放必须消除环且环上事务不再反向。"""

from __future__ import annotations

import unittest
from pathlib import Path

from handover_sim.model import load_config, load_json
from handover_sim.planner import _reorder_manifest_canonical, run_manifest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "samples" / "isolation_config.json")


class RecommendationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        golden = load_json(ROOT / "samples" / "manifests" / "ho_reversal_deadlock.json")
        cls.manifest = golden
        cls.report = run_manifest(golden, CONFIG, source="golden")
        cls.rec = cls.report["recommendations"]

    def test_cycle_inversion_fix_identifies_reversed_txn(self) -> None:
        fixes = {(f["cycle_id"], f["txn_id"]): f for f in self.rec["cycle_fixes"]}
        t1_fix = fixes[("C1", "T1")]
        t2_fix = fixes[("C1", "T2")]
        # T1 本来就是 barcode -> container，与规范序一致
        self.assertFalse(t1_fix["inversion_present"])
        self.assertEqual(
            t1_fix["recommended_cycle_order"],
            ["barcode:BC-A1001", "container:CT-B2002"],
        )
        # T2 是 container -> barcode 的反向顺序，必须调整
        self.assertTrue(t2_fix["inversion_present"])
        self.assertEqual(
            t2_fix["declared_cycle_order"],
            ["container:CT-B2002", "barcode:BC-A1001"],
        )
        self.assertEqual(
            t2_fix["recommended_cycle_order"],
            ["barcode:BC-A1001", "container:CT-B2002"],
        )

    def test_canonical_resimulation_is_cycle_free(self) -> None:
        resim = self.rec["recommended_resimulation"]
        self.assertTrue(resim["cycle_free_verified"])
        self.assertFalse(resim["has_cycle"])
        self.assertEqual(resim["cycles"], [])
        # 规范序下 T2 先请求 barcode 被 T1 阻塞，T1 提交后放行；
        # 等待关系变为单向，不再存在 T1->T2 的反向边。
        edge_pairs = {(e["from_txn"], e["to_txn"]) for e in resim["wait_edges"]}
        self.assertEqual(edge_pairs, {("T2", "T1")})
        outcomes = {o["txn_id"]: o for o in resim["txn_outcomes"]}
        self.assertEqual(outcomes["T1"]["simulated_status"], "committed")
        self.assertEqual(outcomes["T2"]["simulated_status"], "committed")

    def test_all_cycle_txns_share_same_canonical_pair_order(self) -> None:
        table_order = CONFIG["table_order"]
        rank = {name: index for index, name in enumerate(table_order)}
        for fix in self.rec["cycle_fixes"]:
            order = fix["recommended_cycle_order"]
            ranks = [rank[resource.split(":", 1)[0]] for resource in order]
            self.assertEqual(ranks, sorted(ranks))
        # 两个环上事务的推荐顺序对同一对资源完全一致：不再相反
        t1_order = next(
            item["recommended_order"]
            for item in self.rec["per_txn_order"] if item["txn_id"] == "T1"
        )
        t2_order = next(
            item["recommended_order"]
            for item in self.rec["per_txn_order"] if item["txn_id"] == "T2"
        )
        pair = ["barcode:BC-A1001", "container:CT-B2002"]
        self.assertEqual([r for r in t1_order if r in pair], pair)
        self.assertEqual([r for r in t2_order if r in pair], pair)

    def test_per_txn_order_reports_changed_flag(self) -> None:
        by_txn = {item["txn_id"]: item for item in self.rec["per_txn_order"]}
        self.assertFalse(by_txn["T1"]["changed"])
        self.assertTrue(by_txn["T2"]["changed"])
        self.assertEqual(
            by_txn["T2"]["recommended_order"],
            ["barcode:BC-A1001", "container:CT-B2002"],
        )

    def test_isolation_recommendations_cover_levels(self) -> None:
        by_level = {item["level"]: item for item in self.rec["isolation_recommendations"]}
        self.assertEqual(set(by_level), {"RU", "RC", "RR", "SERIALIZABLE"})
        self.assertFalse(by_level["RU"]["recommended_for_handover"])
        for level in ("RC", "RR", "SERIALIZABLE"):
            self.assertTrue(by_level[level]["recommended_for_handover"])
        # RR 建议必须引用实际可见性证据
        self.assertGreaterEqual(by_level["RR"]["changed_read_count"], 1)
        self.assertIn("死锁", by_level["RR"]["blocking_risk"])

    def test_reorder_helper_reassigns_times_by_position(self) -> None:
        reordered = _reorder_manifest_canonical(self.manifest, CONFIG["table_order"])
        t2 = next(txn for txn in reordered["transactions"] if txn["txn_id"] == "T2")
        resources = [f"{e['table']}:{e['row']}" for e in t2["lock_order"]]
        times = [e["at_ms"] for e in t2["lock_order"]]
        self.assertEqual(
            resources,
            ["barcode:BC-A1001", "container:CT-B2002"],
        )
        # 位置沿用原声明时间序列 [0, 10]，保证非递减
        self.assertEqual(times, [0, 10])


if __name__ == "__main__":
    unittest.main()
