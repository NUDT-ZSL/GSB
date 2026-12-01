"""loanpack 核心不变量单元测试（python -m unittest discover -s tests）。"""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from loanpack import errors as ec  # noqa: E402
from loanpack.config import Config  # noqa: E402
from loanpack.mask import build_block_diagonal_mask, check_block_mask  # noqa: E402
from loanpack.packing import BatchBudget, Sample, pack_samples  # noqa: E402
from loanpack.pipeline import canonical_dumps, execute_pipeline, run_to_disk  # noqa: E402
from loanpack.positions import build_reset_position_ids, check_position_sequence  # noqa: E402
from loanpack.reference import compare_segment, standalone_forward  # noqa: E402
from loanpack.samples import (  # noqa: E402
    generate_manifest,
    illegal_probe_entries,
    validate_entries,
)
from loanpack.snapshot import list_versions, readback_version  # noqa: E402


def cfg(**overrides):
    base = Config(
        seed=11, task_types=("appearance_diff", "handover_qa"),
        target_ratio={"appearance_diff": 0.4, "handover_qa": 0.6},
        tiers=(), budget_plan=(), max_retries=2,
    )
    from dataclasses import replace

    return replace(base, **overrides)


def sample(sid, length, task="appearance_diff", ordinal=0):
    return Sample(sid, length, task, "LOAN-01", "tier", 0, ordinal)


class GenerationTests(unittest.TestCase):
    def test_seed_reproducible(self):
        config = Config.load(ROOT / "configs" / "default_config.json")
        m1 = generate_manifest(config)
        m2 = generate_manifest(config)
        self.assertEqual(canonical_dumps(m1.to_manifest_dict()),
                         canonical_dumps(m2.to_manifest_dict()))
        self.assertEqual([s.length for s in m1.samples], [s.length for s in m2.samples])
        self.assertEqual(len(m1.samples), config.n_samples)
        self.assertEqual(len(m1.budgets), config.n_batches)

    def test_interleaving_and_truth_fields(self):
        config = Config.load(ROOT / "configs" / "default_config.json")
        manifest = generate_manifest(config)
        tasks = [s.task_type for s in manifest.samples]
        self.assertIn("appearance_diff", tasks)
        self.assertIn("handover_qa", tasks)
        # 相邻样本不应全部同任务类型（交错）
        switches = sum(a != b for a, b in zip(tasks, tasks[1:]))
        self.assertGreater(switches, len(tasks) // 3)
        for s in manifest.samples:
            self.assertGreater(s.length, 0)
            self.assertIn(s.task_type, config.task_types)
            self.assertTrue(s.source_batch_id.startswith("LOAN-"))


class PositionMaskTests(unittest.TestCase):
    def test_position_reset(self):
        lengths = [12, 7, 30]
        pos = build_reset_position_ids(lengths)
        self.assertEqual(pos.tolist(), list(range(12)) + list(range(7)) + list(range(30)))
        check = check_position_sequence(lengths, pos)
        self.assertTrue(check["all_reset_contiguous"])

    def test_mask_block_diagonal_causal(self):
        lengths = [4, 3, 5]
        mask = build_block_diagonal_mask(lengths)
        self.assertEqual(mask.shape, (12, 12))
        check = check_block_mask(lengths, mask)
        self.assertTrue(check["full_matrix_matches_truth"])
        self.assertTrue(check["all_off_block_invisible"])
        # 具体越界点
        self.assertFalse(bool(mask[4, 0]))   # 第二段查询关注第一段键
        self.assertFalse(bool(mask[0, 4]))   # 第一段查询关注第二段键
        self.assertTrue(bool(mask[4, 4]))   # 段首对角可见
        self.assertTrue(bool(mask[6, 4]))   # 同段因果

    def test_empty_segments(self):
        pos = build_reset_position_ids([])
        mask = build_block_diagonal_mask([])
        self.assertEqual(pos.shape, (0,))
        self.assertEqual(mask.shape, (0, 0))
        self.assertTrue(check_position_sequence([], pos)["all_reset_contiguous"])
        self.assertTrue(check_block_mask([], mask)["full_matrix_matches_truth"])


class PackingTests(unittest.TestCase):
    def test_budget_never_exceeded_and_truth_consistent(self):
        config = Config.load(ROOT / "configs" / "default_config.json")
        manifest = generate_manifest(config)
        result = pack_samples(manifest.samples, manifest.budgets, config)
        for batch in result.batches:
            self.assertLessEqual(batch.used_tokens, batch.budget.budget)
            cursor = 0
            for seg in batch.segments:
                self.assertEqual(seg.start, cursor)
                self.assertEqual(seg.end, cursor + seg.length)
                truth = result.samples_by_id[seg.sample_id]
                self.assertEqual(seg.length, truth.length)
                self.assertEqual(seg.task_type, truth.task_type)
                self.assertEqual(seg.source_batch_id, truth.source_batch_id)
                cursor = seg.end
            self.assertEqual(cursor, batch.sequence_length)
        coverage = result.coverage_check()
        self.assertTrue(coverage["covers_all_valid"])
        self.assertTrue(coverage["lists_disjoint"])

    def test_exact_fill_and_boundaries(self):
        config = cfg(max_retries=3)
        samples = [sample("E1", 10, ordinal=0), sample("E2", 20, "handover_qa", 1),
                   sample("E3", 30, "handover_qa", 2)]
        budgets = [BatchBudget("B1", 0, 60)]
        bundle = execute_pipeline(config, samples, budgets)
        batch = bundle.packing.batches[0]
        self.assertEqual(batch.used_tokens, 60)
        self.assertEqual([(s.start, s.end) for s in batch.segments],
                         [(0, 10), (10, 30), (30, 60)])
        pos = bundle.batch_arrays["B1"].position_ids
        self.assertEqual(pos[10], 0)
        self.assertEqual(pos[30], 0)
        self.assertTrue(bundle.consistency_summary["all_match"])

    def test_oversize_retry_and_permanent_drop(self):
        config = cfg(max_retries=1)
        samples = [sample("BIG", 120, "handover_qa", 0),
                   sample("SMALL", 8, ordinal=1),
                   sample("HUGE", 500, "handover_qa", 2)]
        budgets = [BatchBudget("B0", 0, 64), BatchBudget("B1", 1, 256),
                   BatchBudget("B2", 2, 128)]
        result = pack_samples(samples, budgets, config)
        huge = next(r for r in result.dropped if r.sample_id == "HUGE")
        self.assertEqual(huge.reason_code, ec.E_OVERSIZE)
        self.assertEqual(huge.terminal_kind, "PERMANENT_OVERSIZE")
        # HUGE 在 SMALL(8) 落段之后才被扫描，记录的是当时实时剩余 64-8=56。
        self.assertEqual(huge.last_remaining_budget, 56)
        big_events = [e for e in result.events if e.sample_id == "BIG"]
        self.assertEqual(big_events[0].reason_code, ec.E_OVERSIZE)
        self.assertIn("BIG", result.placed_sample_ids)
        self.assertNotIn("HUGE", result.placed_sample_ids)
        self.assertEqual(result.deferred, [])

    def test_remaining_insufficient_class_b(self):
        config = cfg(max_retries=0)
        samples = [sample("A", 12, ordinal=0), sample("B", 12, "handover_qa", 1)]
        budgets = [BatchBudget("B0", 0, 20)]
        result = pack_samples(samples, budgets, config)
        event = next(e for e in result.events if e.sample_id == "B")
        self.assertEqual(event.reason_code, ec.E_REMAINING_INSUFFICIENT)
        self.assertEqual(event.remaining_budget, 8)
        dropped = next(r for r in result.dropped if r.sample_id == "B")
        self.assertEqual(dropped.last_remaining_budget, 8)

    def test_budget_zero_deterministic_and_retry(self):
        config = cfg(max_retries=5)
        validation = validate_entries(
            [{"sample_id": "Z1", "token_length": 10, "task_type": "appearance_diff"},
             {"sample_id": "Z2", "token_length": 20, "task_type": "handover_qa"}],
            config,
        )
        budgets = [BatchBudget("Z", 0, 0), BatchBudget("OK", 1, 100)]
        bundle = execute_pipeline(config, validation.samples, budgets, validation=validation)
        codes = [c.code for c in bundle.packing.capacity_events]
        self.assertEqual(codes, [ec.E_BUDGET_EMPTY_CAPACITY])
        self.assertEqual(bundle.packing.capacity_events[0].min_pending_length, 10)
        self.assertEqual(
            {s.sample_id for b in bundle.packing.batches if b.budget.batch_id == "OK"
             for s in b.segments},
            {"Z1", "Z2"},
        )
        zero_events = [e for e in bundle.packing.events if e.batch_id == "Z"]
        self.assertTrue(all(e.reason_code == ec.E_OVERSIZE
                            and e.outcome == ec.OUTCOME_DEFERRED
                            and e.remaining_budget == 0 for e in zero_events))
        self.assertEqual(bundle.report["outcome_code"], ec.OK)

    def test_negative_budget_is_distinguishable(self):
        config = cfg(max_retries=3)
        samples = [sample("N1", 10, ordinal=0)]
        result = pack_samples(samples, [BatchBudget("NEG", 0, -3)], config)
        self.assertEqual(result.capacity_events[0].code, ec.E_BUDGET_INVALID)
        self.assertEqual(result.events[0].reason_code, ec.E_BUDGET_INVALID)
        # 负预算是确定性异常边界：不崩溃，样本被终态记录并给出业务码。
        self.assertEqual(result.dropped[0].sample_id, "N1")
        self.assertEqual(result.dropped[0].reason_code, ec.E_BUDGET_INVALID)

    def test_illegal_entries_skipped_with_codes(self):
        config = cfg()
        entries = [
            {"sample_id": "OK", "token_length": 10, "task_type": "appearance_diff"},
            {"sample_id": "Z", "token_length": 0, "task_type": "appearance_diff"},
            {"sample_id": "N", "token_length": -3, "task_type": "appearance_diff"},
            {"sample_id": "T", "token_length": 10, "task_type": "nope"},
            {"sample_id": "D", "token_length": 10, "task_type": "appearance_diff"},
            {"sample_id": "D", "token_length": 11, "task_type": "appearance_diff"},
            {"sample_id": "S", "token_length": "x", "task_type": "appearance_diff"},
        ]
        result = validate_entries(entries, config)
        self.assertEqual(len(result.samples), 2)
        self.assertEqual(result.illegal_count, 5)
        codes = sorted(e.error_code for e in result.illegal)
        self.assertEqual(codes, [ec.E_LENGTH_MALFORMED, ec.E_LEN_NON_POSITIVE,
                                 ec.E_LEN_NON_POSITIVE, ec.E_TASK_TYPE_UNKNOWN,
                                 ec.E_DUPLICATE_SAMPLE_ID])

    def test_probe_set_validates(self):
        config = Config.load(ROOT / "configs" / "default_config.json")
        result = validate_entries(illegal_probe_entries(), config)
        self.assertEqual(result.illegal_count, 7)
        self.assertEqual(len(result.samples), 1)  # 首个 DUP-PROBE 保留


class ReferenceDiffTests(unittest.TestCase):
    def test_clean_segment_matches_reference(self):
        config = cfg()
        s = sample("R1", 16, ordinal=0)
        ref = standalone_forward(s, config)
        pos = build_reset_position_ids([16])
        mask = build_block_diagonal_mask([16])
        from loanpack.forward import features_for_sample, tiny_forward

        out, _ = tiny_forward(features_for_sample(s, config), pos, mask)
        seg = type("Seg", (), {"batch_id": "B", "segment_index": 0, "sample_id": "R1"})()
        cmp = compare_segment(seg, pos, mask, out, ref, config.output_tol)
        self.assertTrue(cmp.matched, cmp.first_diff)

    def test_position_fault_code_and_location(self):
        config = cfg()
        s = sample("R2", 10, ordinal=0)
        ref = standalone_forward(s, config)
        pos = build_reset_position_ids([10]).copy()
        pos[4] = 77
        mask = build_block_diagonal_mask([10])
        from loanpack.forward import features_for_sample, tiny_forward

        out, _ = tiny_forward(features_for_sample(s, config),
                              build_reset_position_ids([10]), mask)
        seg = type("Seg", (), {"batch_id": "B", "segment_index": 0, "sample_id": "R2"})()
        cmp = compare_segment(seg, pos, mask, out, ref, config.output_tol)
        self.assertFalse(cmp.matched)
        self.assertEqual(cmp.first_diff["code"], ec.E_DIFF_POS)
        self.assertEqual(cmp.first_diff["local_position"], 4)

    def test_mask_fault_code_and_location(self):
        config = cfg()
        s = sample("R3", 10, ordinal=0)
        ref = standalone_forward(s, config)
        pos = build_reset_position_ids([10])
        mask = build_block_diagonal_mask([10]).copy()
        mask[2, 1] = False
        from loanpack.forward import features_for_sample, tiny_forward

        out, _ = tiny_forward(features_for_sample(s, config), pos,
                               build_block_diagonal_mask([10]))
        seg = type("Seg", (), {"batch_id": "B", "segment_index": 0, "sample_id": "R3"})()
        cmp = compare_segment(seg, pos, mask, out, ref, config.output_tol)
        self.assertEqual(cmp.first_diff["code"], ec.E_DIFF_MASK)
        self.assertEqual((cmp.first_diff["block_row"], cmp.first_diff["block_col"]), (2, 1))


class SnapshotTests(unittest.TestCase):
    def test_sqlite_write_replace_and_readback(self):
        config = Config.load(ROOT / "configs" / "default_config.json")
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "out"
            db = Path(tmp) / "snap.db"
            bundle1 = run_to_disk(config, out, db, write_sqlite=True)
            versions = list_versions(db)
            self.assertEqual([v["version_id"] for v in versions], [config.version_id])
            bundle2 = run_to_disk(config, out, db, write_sqlite=True)
            self.assertEqual(bundle1.config.version_id, bundle2.config.version_id)
            versions = list_versions(db)
            self.assertEqual(len(versions), 1)  # 同版本整体替换，不新增版本
            rb = readback_version(db, config.version_id)
            self.assertTrue(rb["readback_all_ok"])
            self.assertEqual(len(rb["segments"] if "segments" in rb else rb["batches"]),
                             config.n_batches)
            # 丢弃原因可还原
            report_dropped = {r.sample_id: r for r in bundle2.packing.dropped}
            for row in rb["dropped_samples"]:
                original = report_dropped[row["sample_id"]]
                self.assertEqual(row["reason_code"], original.reason_code)
                self.assertEqual(row["last_remaining_budget"],
                                 original.last_remaining_budget)
            manifest = json.loads((out / "samples_manifest.json").read_text("utf-8"))
            self.assertEqual(manifest["config_digest"], config.digest())


if __name__ == "__main__":
    unittest.main(verbosity=2)
