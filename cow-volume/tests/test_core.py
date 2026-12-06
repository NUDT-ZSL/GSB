"""内核单元测试（python3 -m unittest，仅标准库）。"""

from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))
sys.path.insert(0, str(ROOT / "samples"))

import generate_samples  # noqa: E402
from cowv.engine import Engine  # noqa: E402
from cowv.errors import CowError  # noqa: E402
from cowv.loader import load_volume  # noqa: E402
from cowv.walker import reference_resolve  # noqa: E402


class CowVolumeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tmp = Path(tempfile.mkdtemp())
        cls.data = cls.tmp / "data"
        old_data = generate_samples.DATA
        generate_samples.DATA = cls.data
        generate_samples.main()
        generate_samples.DATA = old_data
        cls.volume_path = cls.data / "volume.json"

    @classmethod
    def tearDownClass(cls) -> None:
        shutil.rmtree(cls.tmp)

    def _engine(self) -> Engine:
        return Engine(self.tmp / "runtime")

    def test_01_invalid_volumes(self) -> None:
        cases = {
            "dup_snapshot.json": "E_DUPLICATE_SNAPSHOT",
            "missing_parent.json": "E_PARENT_MISSING",
            "cycle.json": "E_PARENT_CYCLE",
        }
        for name, code in cases.items():
            with self.assertRaises(CowError) as ctx:
                load_volume(self.data / "invalid" / name)
            self.assertEqual(ctx.exception.code, code)
            self.assertTrue(ctx.exception.context)

    def test_02_chain_backtrack_and_unallocated(self) -> None:
        volume = load_volume(self.volume_path)
        engine = self._engine()
        engine._bind_volume(self.volume_path)
        deleted, reclaimed = set(), set()

        r1 = engine.index.resolve("s1", 2, deleted, reclaimed)
        self.assertEqual((r1.owner, r1.via, r1.value),
                         ("s1", "own", "s1:预算表"))

        r2 = engine.index.resolve("s4", 2, deleted, reclaimed)
        self.assertEqual((r2.owner, r2.via), ("s2", "inherited"))
        self.assertEqual(r2.size, 3072)

        unalloc = engine.index.resolve("s1", 5, deleted, reclaimed)
        self.assertEqual(unalloc.status, "unallocated")
        self.assertIsNone(unalloc.value)

        self.assertEqual(
            engine.index.chain("s5"), ["s5", "s4", "s2", "s1"])

        # 独立遍历参考实现与索引逐块一致
        for sid in volume.snapshots:
            for lba in engine.index.all_lbas():
                ov = reference_resolve(volume, sid, lba)
                got = engine.index.resolve(sid, lba, deleted, reclaimed)
                if ov is None:
                    self.assertEqual(got.status, "unallocated")
                else:
                    self.assertEqual(got.block_id, ov.block_id)
                    self.assertEqual(got.value, ov.value)

    def test_03_refcount_and_retention(self) -> None:
        engine = self._engine()
        engine._bind_volume(self.volume_path)
        engine.process_reader_events([
            {"reader_id": "rd1", "action": "register", "view": "s3"}])
        refs = engine._current_refs()
        s3_lba3 = "s3#3"
        self.assertIn("rd1", refs[s3_lba3].reader_refs)
        self.assertGreaterEqual(refs[s3_lba3].refcount, 2)  # s3 自身 + 读者
        self.assertTrue(refs[s3_lba3].reason()["kept"])

    def test_04_delete_blocked_then_reclaim_and_reader_releases(self) -> None:
        engine = self._engine()
        engine._bind_volume(self.volume_path)
        engine.process_reader_events([
            {"reader_id": "rd1", "action": "register", "view": "s3"}])

        blocked_reader = engine.process_delete_orders(
            [{"order_id": "d1", "sid": "s3"}])[0]
        self.assertEqual(blocked_reader["code"], "E_DELETE_BLOCKED_READER")
        self.assertEqual(blocked_reader["blocking_readers"], ["rd1"])

        blocked_child = engine.process_delete_orders(
            [{"order_id": "d2", "sid": "s1"}])[0]
        self.assertEqual(blocked_child["code"], "E_DELETE_BLOCKED_CHILD")
        self.assertEqual(blocked_child["blocking_children"], ["s2", "s3"])

        not_found = engine.process_delete_orders(
            [{"order_id": "d3", "sid": "s99"}])[0]
        self.assertEqual(not_found["code"], "E_SNAPSHOT_NOT_FOUND")

        engine.process_reader_events([
            {"reader_id": "rd1", "action": "release", "view": "s3"}])
        # 深度排序：s5 先于 s4；父在前的乱序输入仍按依赖裁决
        adj = engine.process_delete_orders([
            {"order_id": "d4", "sid": "s1"},
            {"order_id": "d5", "sid": "s5"},
            {"order_id": "d6", "sid": "s4"},
        ])
        order = [item["sid"] for item in adj]
        self.assertEqual(order, ["s5", "s4", "s1"])
        self.assertFalse(adj[2]["allowed"])  # s1 仍被 s2/s3 阻断
        self.assertIn("s5#0", engine.state["reclaimed"])

    def test_05_reclaimed_block_unreadable(self) -> None:
        engine = self._engine()
        engine._bind_volume(self.volume_path)
        engine.process_delete_orders([{"order_id": "d", "sid": "s5"}])
        results = engine.process_requests(
            [{"request_id": "r", "view": "s5",
              "start_lba": 0, "end_lba": 6}])[0]
        self.assertEqual(results["code"], "E_BLOCK_RECLAIMED")
        statuses = [b["status"] for b in results["blocks"]]
        self.assertIn("reclaimed", statuses)
        self.assertIn("ok", statuses)  # 未被回收的继承块仍可读
        for block in results["blocks"]:
            if block["status"] == "reclaimed":
                self.assertIsNone(block["value"])

    def test_06_view_not_found_stable_code(self) -> None:
        engine = self._engine()
        engine._bind_volume(self.volume_path)
        result = engine.process_requests(
            [{"request_id": "r", "view": "s404",
              "start_lba": 0, "end_lba": 1}])[0]
        self.assertEqual(result["code"], "E_VIEW_NOT_FOUND")
        self.assertEqual(result["error"]["context"]["view"], "s404")

    def test_07_persistence_and_restart(self) -> None:
        runtime = self.tmp / "runtime-persist"
        engine = Engine(runtime)
        engine._bind_volume(self.volume_path)
        engine.process_requests([
            {"request_id": "r1", "view": "s3", "start_lba": 0, "end_lba": 2}])
        blocked = engine.process_delete_orders(
            [{"order_id": "d1", "sid": "s1"}])
        self.assertFalse(blocked[0]["allowed"])

        reborn = Engine(runtime)
        reborn._bind_volume(self.volume_path)
        self.assertEqual(len(reborn.state["requests"]), 1)
        self.assertEqual(reborn.state["adjudications"][0]["code"],
                         "E_DELETE_BLOCKED_CHILD")
        self.assertNotIn("s1", reborn.state["deleted"])

        reborn.process_delete_orders([
            {"order_id": "d2", "sid": "s5"},
            {"order_id": "d3", "sid": "s4"},
            {"order_id": "d4", "sid": "s2"},
            {"order_id": "d5", "sid": "s3"},
            {"order_id": "d6", "sid": "s1"},
        ])
        report = reborn.build_report()
        self.assertEqual(report["cross_check"]["mismatch_count"], 0)
        totals = report["accounts"]["totals"]
        self.assertTrue(totals["space_invariant_ok"])
        # 14 个物理块全部回收；按实际大小累计
        self.assertEqual(totals["reclaimed_block_count"], 13)
        self.assertEqual(
            totals["reclaimed_bytes"],
            totals["reclaimed_bytes_sum_per_snapshot"],
        )

    def test_08_source_volume_never_modified(self) -> None:
        before = self.volume_path.read_bytes()
        engine = self._engine()
        engine.run_phase(self.data / "phase1", self.volume_path)
        self.assertEqual(self.volume_path.read_bytes(), before)
        # 卷摘要写入状态，且状态文件是合法 JSON
        state = json.loads((self.tmp / "runtime" / "state.json").read_text())
        self.assertEqual(len(state["volume_digest"]), 64)


if __name__ == "__main__":
    unittest.main(verbosity=2)
