"""GSB 归档与回取内核测试。

运行：
    python -m pytest tests/
    或 python -m unittest discover -s tests -v
"""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

from seis_archive.archive import archive_sample, load_archive_manifest
from seis_archive.benchmark import run_baseline
from seis_archive.codec import decode_payload, encode_block, encode_bitpack, encode_delta
from seis_archive.index import BlockIndex, plan_block_ranges
from seis_archive.ledger import Ledger
from seis_archive.model import sample_index_to_time, time_to_sample_index
from seis_archive.report import write_run_report
from seis_archive.retrieve import run_query_all
from seis_archive.sample_gen import START_TIME, generate_sample
from seis_archive.verify import run_verification


class TimeIndexTests(unittest.TestCase):
    def test_grid_roundtrip(self):
        for index in (0, 1, 4096, 3800, 12345):
            moment = sample_index_to_time(START_TIME, index, 100)
            back = time_to_sample_index(START_TIME, moment, 100)
            self.assertEqual(back, index)

    def test_known_boundary_window(self):
        start = sample_index_to_time(START_TIME, 3800, 100)
        end = sample_index_to_time(START_TIME, 4500, 100)
        self.assertEqual(time_to_sample_index(START_TIME, start, 100), 3800)
        self.assertEqual(time_to_sample_index(START_TIME, end, 100), 4500)

    def test_out_of_order_rejected(self):
        earlier = "2025-12-31T23:59:59+08:00"
        with self.assertRaises(ValueError):
            time_to_sample_index(START_TIME, earlier, 100)
        self.assertEqual(time_to_sample_index(START_TIME, START_TIME, 100), 0)


class PlanAndIndexTests(unittest.TestCase):
    def test_overlap_plan_sta02(self):
        ranges = plan_block_ranges(9000, 2000, 256)
        self.assertEqual(len(ranges), 6)
        self.assertEqual((ranges[0].seq_start, ranges[0].seq_end), (0, 2000))
        self.assertEqual((ranges[1].seq_start, ranges[1].seq_end), (1744, 3744))
        self.assertEqual(ranges[-1].seq_end, 9000)
        # 相邻块重叠 [1744, 2000)
        self.assertGreater(ranges[1].seq_start, ranges[0].seq_start)
        self.assertLess(ranges[1].seq_start, ranges[0].seq_end)

    def test_invalid_overlap_rejected(self):
        with self.assertRaises(ValueError):
            plan_block_ranges(1000, 100, 100)
        with self.assertRaises(ValueError):
            plan_block_ranges(1000, 0, 0)

    def test_bisection_hits_overlap_window(self):
        ranges = plan_block_ranges(9000, 2000, 256)
        blocks = [
            SimpleNamespace(
                block_id=f"b{r.block_index:04d}",
                block_index=r.block_index,
                seq_start=r.seq_start,
                seq_end=r.seq_end,
            )
            for r in ranges
        ]
        index = BlockIndex(blocks)
        hits = index.hit_blocks(1900, 2100)
        self.assertEqual([b.block_id for b in hits], ["b0000", "b0001"])

    def test_bisection_boundary_window(self):
        ranges = plan_block_ranges(18000, 4096, 0)
        blocks = [
            SimpleNamespace(
                block_id=f"b{r.block_index:04d}",
                block_index=r.block_index,
                seq_start=r.seq_start,
                seq_end=r.seq_end,
            )
            for r in ranges
        ]
        index = BlockIndex(blocks)
        hits = index.hit_blocks(3800, 4500)
        self.assertEqual([b.block_id for b in hits], ["b0000", "b0001"])
        # 窗口外的块不命中
        self.assertEqual(index.hit_blocks(100000, 100100), [])


class CodecTests(unittest.TestCase):
    def _roundtrip(self, samples):
        for result in (encode_bitpack(samples), encode_delta(samples)):
            header = {
                "codec": result.codec,
                "sample_count": int(samples.size),
                "width": result.width,
                "bias": result.bias,
                "base": result.base,
            }
            decoded = decode_payload(header, result.payload)
            np.testing.assert_array_equal(decoded, samples)

    def test_roundtrip_various_ranges(self):
        rng = np.random.default_rng(42)
        self._roundtrip(np.array([], dtype=np.int32))
        self._roundtrip(np.array([123456], dtype=np.int32))
        self._roundtrip(rng.integers(-100, 100, size=500, dtype=np.int32))
        self._roundtrip(rng.integers(-2_000_000_000, 2_000_000_000, size=3000, dtype=np.int32))
        constant = np.full(1000, -777, dtype=np.int32)
        self._roundtrip(constant)

    def test_choose_smaller_and_spike_prefers_bitpack(self):
        rng = np.random.default_rng(7)
        smooth = np.cumsum(rng.integers(-20, 21, size=4096)).astype(np.int32)
        chosen, candidates = encode_block(smooth)
        self.assertEqual(chosen.payload_bytes, min(candidates.values()))
        decoded = decode_payload(
            {"codec": chosen.codec, "sample_count": smooth.size, "width": chosen.width,
             "bias": chosen.bias, "base": chosen.base},
            chosen.payload,
        )
        np.testing.assert_array_equal(decoded, smooth)

        spike = (rng.normal(0, 30000, size=4096)).astype(np.int32)
        spike[900] += 2_600_000
        chosen_spike, candidates_spike = encode_block(spike)
        # 大尖峰使差分需要更宽位宽，位宽打包载荷更小
        self.assertEqual(chosen_spike.codec, "bitpack")
        self.assertLessEqual(candidates_spike["bitpack"], candidates_spike["delta"])


class EndToEndSampleTests(unittest.TestCase):
    def test_full_pipeline_and_acceptance_on_tmp_sample(self):
        with tempfile.TemporaryDirectory(prefix="gsb-test-") as tmp:
            tmp_path = Path(tmp)
            sample_dir = tmp_path / "samples" / "demo"
            run_dir = tmp_path / "run" / "demo"

            manifest_info = generate_sample(sample_dir, seed=20261207)
            self.assertEqual(manifest_info["seed"], 20261207)

            # 同种子再次生成，波形数组必须逐点一致（固定种子可复现）
            with tempfile.TemporaryDirectory(prefix="gsb-test-gen2-") as tmp2:
                sample_dir_2 = Path(tmp2) / "demo"
                generate_sample(sample_dir_2, seed=20261207)
                first = np.load(sample_dir / "input" / "waveforms.npz")
                second = np.load(sample_dir_2 / "input" / "waveforms.npz")
                self.assertEqual(sorted(first.files), sorted(second.files))
                for key in first.files:
                    np.testing.assert_array_equal(first[key], second[key])

            archive_result = archive_sample(sample_dir, run_dir)
            self.assertEqual(len(archive_result["manifest"].blocks), 27)
            compression = archive_result["compression"]["overall"]
            self.assertGreater(compression["compression_ratio"], 1.0)
            self.assertIn("delta", compression["codec_counts"])
            self.assertIn("bitpack", compression["codec_counts"])

            baseline = run_baseline(run_dir)
            self.assertEqual(baseline["overall"]["total_blocks"], 27)
            self.assertEqual(baseline["overall"]["ok_blocks"], 24)
            self.assertEqual(baseline["overall"]["bad_blocks"], 3)

            outcomes = run_query_all(sample_dir, run_dir)
            self.assertEqual(len(outcomes), 11)

            # 台账重复执行签名一致
            ledger_path = run_dir / "ledger.sqlite3"
            with Ledger(ledger_path) as ledger:
                sig_before = ledger.account_signature("q05_sta02_overlap")
                self.assertTrue(sig_before)
            run_query_all(sample_dir, run_dir, query_ids=["q05_sta02_overlap"])
            with Ledger(ledger_path) as ledger:
                sig_after = ledger.account_signature("q05_sta02_overlap")
                snap = ledger.get_snapshot("q05_sta02_overlap")
                self.assertEqual(snap["run"]["execution_count"], 2)
            self.assertEqual(sig_before, sig_after)

            report = run_verification(sample_dir, run_dir)
            if not report["all_passed"]:
                for check in report["checks"]:
                    if not check["passed"]:
                        print("TOP FAIL", check)
                for qr in report["queries"]:
                    if not qr.get("passed"):
                        print("QUERY FAIL", qr["query_id"], qr.get("error"))
                        for check in qr.get("checks", []):
                            if not check["passed"]:
                                print("  ", check["id"], check["detail"][:300])
            self.assertTrue(report["all_passed"])
            report_path = write_run_report(run_dir, report)
            self.assertTrue(report_path.exists())

            # 关键产物文件存在
            manifest = load_archive_manifest(run_dir)
            self.assertEqual(len(manifest.blocks), 27)
            self.assertTrue((run_dir / "reports" / "verify_report.json").exists())
            for qid in (
                "q02_sta01_cross_boundary",
                "q05_sta02_overlap",
                "q06_sta03_corrupt_inner",
                "q08_sta04_repair",
                "q10_sta05_missing_inner",
            ):
                self.assertTrue((run_dir / "outputs" / f"retrieval_{qid}.json").exists())
                self.assertTrue((run_dir / "outputs" / "fragments" / f"{qid}.npz").exists())


if __name__ == "__main__":
    unittest.main(verbosity=2)
