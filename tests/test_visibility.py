"""隔离级别快照读/当前读可见性差异测试。"""

from __future__ import annotations

import unittest
from pathlib import Path

from handover_sim.model import load_config, load_json
from handover_sim.planner import run_manifest

ROOT = Path(__file__).resolve().parents[1]
CONFIG = load_config(ROOT / "samples" / "isolation_config.json")

ALLOWED_REASONS = {
    "WRITTEN_AFTER_READ",
    "WRITER_ABORTED",
    "UNCOMMITTED_AT_READ",
    "COMMIT_AFTER_SNAPSHOT",
}


class VisibilityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        golden = load_json(ROOT / "samples" / "manifests" / "ho_reversal_deadlock.json")
        cls.report = run_manifest(golden, CONFIG, source="golden")
        cls.reads = {item["read_id"]: item for item in cls.report["read_observations"]}

    def test_ru_snapshot_sees_dirty_uncommitted_version(self) -> None:
        read = self.reads["RU1-HR"]
        self.assertEqual(read["isolation"], "RU")
        self.assertTrue(read["snapshot_allow_dirty"])
        self.assertEqual(read["snapshot_boundary_ms"], 25)
        # t=25 时 T3 的 HR v3 已写入（t=24）但 30ms 才提交：RU 快照可见 v3
        self.assertEqual(read["snapshot_version"], 3)
        self.assertEqual(read["snapshot_skipped"], [])
        # 当前读只认已提交版本：v2（T0 在 t=8 提交），v3 被跳过
        self.assertEqual(read["current_version"], 2)
        self.assertEqual(
            read["current_skipped"],
            [{"version": 3, "reason": "COMMIT_AFTER_SNAPSHOT"}],
        )
        self.assertTrue(read["changed"])
        self.assertEqual(read["diff_kind"], "SNAPSHOT_DIRTY_UNCOMMITTED")

    def test_rc_snapshot_is_per_statement_read_time(self) -> None:
        early = self.reads["RC1-HR"]  # t=12
        self.assertEqual(early["isolation"], "RC")
        self.assertEqual(early["snapshot_boundary_ms"], 12)
        self.assertEqual(early["snapshot_version"], 2)
        self.assertEqual(
            early["snapshot_skipped"],
            [{"version": 3, "reason": "WRITTEN_AFTER_READ"}],
        )
        self.assertFalse(early["changed"])

        mid = self.reads["RC2-HR"]  # t=25，v3 已写入未提交
        self.assertEqual(mid["snapshot_version"], 2)
        self.assertEqual(
            mid["snapshot_skipped"],
            [{"version": 3, "reason": "COMMIT_AFTER_SNAPSHOT"}],
        )

        late = self.reads["RC3-HR"]  # t=35，v3 已在 t=30 提交
        self.assertEqual(late["snapshot_version"], 3)
        self.assertEqual(late["current_version"], 3)
        self.assertEqual(late["snapshot_skipped"], [])
        self.assertFalse(late["changed"])

    def test_rr_snapshot_fixed_at_txn_start(self) -> None:
        early = self.reads["RR1-HR"]  # start=2, read=12
        self.assertEqual(early["snapshot_boundary_ms"], 2)
        self.assertEqual(early["snapshot_version"], 1)
        self.assertEqual(
            early["snapshot_skipped"],
            [
                {"version": 3, "reason": "WRITTEN_AFTER_READ"},
                {"version": 2, "reason": "COMMIT_AFTER_SNAPSHOT"},
            ],
        )
        self.assertEqual(early["current_version"], 2)
        self.assertEqual(early["diff_kind"], "SNAPSHOT_OLDER_COMMITTED")

        confirm = self.reads["RR3-HR"]  # start=28, read=35
        self.assertEqual(confirm["snapshot_boundary_ms"], 28)
        self.assertEqual(confirm["snapshot_version"], 2)
        self.assertEqual(confirm["current_version"], 3)
        self.assertEqual(confirm["diff_kind"], "SNAPSHOT_OLDER_COMMITTED")

        late_start = self.reads["RR2-HR"]  # start=33
        self.assertEqual(late_start["snapshot_version"], 3)
        self.assertFalse(late_start["changed"])

    def test_same_isolation_different_terminals_see_different_versions(self) -> None:
        # 管理员发现的问题：同为 RR 配置，不同终端（事务启动时刻不同）
        # 读到的交接记录版本不一致
        rr_snapshot_versions = {
            read_id: item["snapshot_version"]
            for read_id, item in self.reads.items()
            if item["isolation"] == "RR" and read_id.startswith("RR")
        }
        self.assertEqual(
            rr_snapshot_versions,
            {"RR1-HR": 1, "RR2-HR": 3, "RR3-HR": 2},
        )

    def test_aborted_writer_version_is_skipped_with_reason(self) -> None:
        read = self.reads["BC1-READ"]  # 读 T1 曾写 v2 的条码行，T1 被回滚
        self.assertEqual(read["resource"], "barcode:BC-A1001")
        self.assertEqual(read["snapshot_version"], 1)
        self.assertEqual(read["current_version"], 1)
        self.assertEqual(
            read["snapshot_skipped"],
            [{"version": 2, "reason": "WRITER_ABORTED"}],
        )

    def test_container_rr_diff_and_difference_list(self) -> None:
        read = self.reads["CT-RR-READ"]
        self.assertEqual(read["resource"], "container:CT-B2002")
        self.assertEqual((read["snapshot_version"], read["current_version"]), (1, 2))
        self.assertEqual(read["diff_kind"], "SNAPSHOT_OLDER_COMMITTED")

        diff_ids = {item["read_id"] for item in self.report["visibility_differences"]}
        self.assertEqual(
            diff_ids,
            {"RU1-HR", "RR1-HR", "RR3-HR", "CT-RR-READ"},
        )

    def test_all_skip_reasons_are_known_and_versions_integer_or_none(self) -> None:
        for read in self.report["read_observations"]:
            for skipped in read["snapshot_skipped"] + read["current_skipped"]:
                self.assertIn(skipped["reason"], ALLOWED_REASONS)
                self.assertIsInstance(skipped["version"], int)
            for field in ("snapshot_version", "current_version"):
                value = read[field]
                self.assertTrue(value is None or isinstance(value, int))


if __name__ == "__main__":
    unittest.main()
