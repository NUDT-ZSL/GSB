"""验收核心：主引擎与独立调度模拟器对等待关系、死锁环、回滚集合、
隔离级别可见性差异逐项重算一致。
"""

from __future__ import annotations

import unittest
from pathlib import Path

from handover_sim.independent_recompute import compare_with_report, recompute
from handover_sim.model import load_config, load_handover_file, load_json
from handover_sim.planner import run_manifest

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"
CONFIG = load_config(SAMPLES / "isolation_config.json")


class IndependentRecomputeCrossCheckTests(unittest.TestCase):
    def _assert_matches_reference(self, manifest: dict, source: str) -> dict:
        report = run_manifest(manifest, CONFIG, source=source)
        self.assertEqual(
            report["validation"]["rejections"],
            [],
            msg=f"{source} 存在意外的声明拒绝",
        )
        reference = recompute(manifest, CONFIG)
        mismatches = compare_with_report(report, reference)
        self.assertEqual(
            mismatches,
            [],
            msg="主引擎与独立调度模拟器重算不一致:\n" + "\n".join(mismatches),
        )
        return report

    def test_reversal_manual_sample_matches_independent_scheduler(self) -> None:
        manifest = load_json(SAMPLES / "manifests" / "ho_reversal_deadlock.json")
        report = self._assert_matches_reference(manifest, "ho_reversal_deadlock.json")

        # 人工构造的相反顺序样本：两条等待边方向必须与加锁反转一致
        edges = {
            (edge["from_txn"], edge["to_txn"], edge["resource"]): edge
            for edge in report["wait_graph"]["edges"]
        }
        self.assertIn(("T1", "T2", "container:CT-B2002"), edges)
        self.assertIn(("T2", "T1", "barcode:BC-A1001"), edges)

        cycle = report["deadlock"]["cycles"][0]
        self.assertEqual(set(cycle["txns"]), {"T1", "T2"})
        self.assertEqual(
            set(cycle["resources"]),
            {"container:CT-B2002", "barcode:BC-A1001"},
        )
        self.assertEqual(report["deadlock"]["rollback_set"], ["T1"])

    def test_normal_flow_sample_matches_independent_scheduler(self) -> None:
        manifest = load_json(SAMPLES / "manifests" / "ho_normal_flow.json")
        report = self._assert_matches_reference(manifest, "ho_normal_flow.json")
        self.assertEqual(report["deadlock"]["cycles"], [])
        self.assertEqual(len(report["wait_graph"]["edges"]), 1)
        edge = report["wait_graph"]["edges"][0]
        self.assertEqual(
            (edge["from_txn"], edge["to_txn"], edge["resource"]),
            ("T12", "T11", "container:CT-C3003"),
        )
        self.assertEqual((edge["since_ms"], edge["until_ms"], edge["wait_ms"]),
                         (10, 20, 10))

    def test_every_valid_manifest_in_batch_matches_reference(self) -> None:
        docs = load_handover_file(SAMPLES / "handover_batch_20261202.json")
        self.assertEqual(len(docs), 3)
        checked = 0
        for source, manifest in docs:
            report = run_manifest(manifest, CONFIG, source=source)
            if report["validation"]["rejections"]:
                continue  # 异常声明样本由 test_validation 覆盖
            reference = recompute(manifest, CONFIG)
            self.assertEqual(
                compare_with_report(report, reference),
                [],
                msg=f"{manifest.get('manifest_id')} 与独立重算不一致",
            )
            checked += 1
        self.assertEqual(checked, 2)  # 死锁样本 + 常规样本


if __name__ == "__main__":
    unittest.main()
