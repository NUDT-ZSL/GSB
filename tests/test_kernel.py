"""内核单元测试：自包含小规格，不依赖预生成工作区。"""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from battery_kernel.accounting import compare_full_runs, enrich_step_records
from battery_kernel.checkpoint import load_checkpoint_file, validate_checkpoint
from battery_kernel.codes import BusinessError, CKPT_CURSOR_OUT_OF_RANGE, CKPT_NOT_FOUND
from battery_kernel.engine import KernelEngine
from battery_kernel.generator import ScenarioSpec, generate_scenario
from battery_kernel.workspace import ScenarioBundle, tree_sha256


def make_spec(name="ut_case", *, interrupt=None, budget=1024 * 1024,
              read_us=100, decode_us=50, total_samples=8):
    return ScenarioSpec(
        name=name, title="单元测试场景", seed_offset=101,
        total_samples=total_samples, channels=2, points=16, shard_samples=4,
        samples_per_step=4,
        queues=[
            {"name": "io_l0", "level": 0, "stage": "shard_read",
             "capacity_samples": 4, "high_watermark_samples": 3, "low_watermark_samples": 1},
            {"name": "ready_l1", "level": 1, "stage": "decoded_ready",
             "capacity_samples": 4, "high_watermark_samples": 3, "low_watermark_samples": 2},
        ],
        timing={"read_us_per_sample": read_us, "shard_open_us": 10,
                "decode_us_per_sample": decode_us, "optimizer_us": 20},
        memory={"budget_bytes": budget, "threshold_bytes": budget, "resume_ratio": 0.5},
        comm={"bandwidth_bytes_per_us": 1000, "latency_us": 20, "batch_buckets": 1},
        compute={"forward_base": 500, "backward_base": 1000},
        bucket_bytes=[10_000, 20_000, 10_000],
        ready_fractions=[0.3, 0.65, 0.98],
        accum_size=4,
        interrupt=interrupt,
    )


class KernelTests(unittest.TestCase):
    def test_generator_byte_reproduction(self):
        spec = make_spec("ut_repro")
        with tempfile.TemporaryDirectory() as tmp:
            root_a = Path(tmp) / "a"
            root_b = Path(tmp) / "b"
            generate_scenario(root_a, spec)
            generate_scenario(root_b, spec)
            self.assertEqual(tree_sha256(root_a / "scenarios"),
                             tree_sha256(root_b / "scenarios"))

    def test_full_run_sequence_and_budget(self):
        sample_bytes = 2 * 16 * 4
        spec = make_spec("ut_full", budget=10 * sample_bytes)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_scenario(root, spec)
            bundle = ScenarioBundle(root / "scenarios" / spec.name)
            result = KernelEngine(bundle).run()
            self.assertEqual(result["stop_reason"], "completed")
            records = enrich_step_records(result["step_records"], result["bp_events"])
            self.assertEqual([r["step_index"] for r in records], [0, 1])
            consumed = [ref["order_index"] for r in records for ref in r["consumed_samples"]]
            self.assertEqual(consumed, list(range(spec.total_samples)))
            self.assertLessEqual(result["max_allocated_bytes"], result["budget_bytes"])
            # 首步计划起点为 0 且队列为空，冷启动样本全部属于未命中
            self.assertEqual(result["step_records"][0]["prefetch_hit_count"], 0)
            self.assertEqual(result["step_records"][0]["prefetch_hit_rate"], 0.0)
            for record in records:
                self.assertTrue(all(b["sent_after_ready"] for b in record["comm_timeline"]))

    def test_tiny_budget_backpressure(self):
        sample_bytes = 2 * 16 * 4
        spec = make_spec("ut_tiny", budget=5 * sample_bytes, read_us=1, decode_us=40)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_scenario(root, spec)
            bundle = ScenarioBundle(root / "scenarios" / spec.name)
            result = KernelEngine(bundle).run()
            mem_pauses = [
                event for event in result["bp_events"]
                if any(r["code"] == "MEM_BUDGET" for r in event["reasons"])
            ]
            self.assertTrue(mem_pauses)
            for event in result["bp_events"]:
                self.assertIsNotNone(event["resume_t_us"])
            self.assertLessEqual(result["max_allocated_bytes"], result["budget_bytes"])

    def test_interrupt_resume_equivalence(self):
        interrupt = {"enabled": True, "target_step": 1,
                     "target_event": "bucket_ready", "target_bucket": "grad_bucket_1"}
        spec = make_spec("ut_interrupt", interrupt=interrupt)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_scenario(root, spec)
            bundle = ScenarioBundle(root / "scenarios" / spec.name)
            reference = KernelEngine(bundle).run()
            phase = KernelEngine(bundle, interrupt=interrupt).run()
            self.assertEqual(phase["stop_reason"], "interrupt")
            self.assertEqual(phase["interrupt_point"]["payload"]["step"], 1)
            snapshot = validate_checkpoint(copy.deepcopy(phase["snapshot"]), bundle)
            resumed = KernelEngine.from_snapshot(snapshot, bundle).run()
            merged_trace = phase["trace"] + resumed["trace"]
            merged_raw = sorted(phase["step_records"] + resumed["new_step_records"],
                                key=lambda r: r["step_index"])
            merged_records = enrich_step_records(merged_raw, resumed["bp_events"])
            ref_records = enrich_step_records(reference["step_records"], reference["bp_events"])
            comparison = compare_full_runs(
                merged_trace, merged_records, reference["trace"], ref_records,
                resumed["bp_events"], reference["bp_events"])
            self.assertTrue(comparison["match"], comparison)
            merged_order = [r["sample_id"] for row in merged_records for r in row["consumed_samples"]]
            ref_order = [r["sample_id"] for row in ref_records for r in row["consumed_samples"]]
            self.assertEqual(merged_order, ref_order)

    def test_checkpoint_refuses(self):
        spec = make_spec("ut_ckpt")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_scenario(root, spec)
            bundle = ScenarioBundle(root / "scenarios" / spec.name)
            phase = KernelEngine(bundle, interrupt={
                "enabled": True, "target_step": 0,
                "target_event": "bucket_ready", "target_bucket": "grad_bucket_0"}).run()
            cp = root / "checkpoint.json"
            cp.write_text(json.dumps(phase["snapshot"]), encoding="utf-8")
            with self.assertRaises(BusinessError) as ctx:
                load_checkpoint_file(root / "nope.json", bundle)
            self.assertEqual(ctx.exception.code, CKPT_NOT_FOUND)
            tampered = copy.deepcopy(phase["snapshot"])
            tampered["consume_cursor"] = 10 ** 9
            with self.assertRaises(BusinessError) as ctx2:
                validate_checkpoint(tampered, bundle)
            self.assertEqual(ctx2.exception.code, CKPT_CURSOR_OUT_OF_RANGE)

    def test_cli_missing_checkpoint_code(self):
        spec = make_spec("ut_cli")
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generate_scenario(root, spec)
            env = {"PYTHONPATH": str(Path(__file__).resolve().parent.parent / "src")}
            proc = subprocess.run(
                [sys.executable, "-m", "battery_kernel.cli", "resume",
                 "--workspace", str(root), "--scenario", spec.name,
                 "--checkpoint", str(root / "missing.json"), "--out", str(root / "out")],
                capture_output=True, text=True, env=env)
            self.assertNotEqual(proc.returncode, 0)
            self.assertIn("BUSINESS_CODE=CKPT_NOT_FOUND", proc.stderr)


if __name__ == "__main__":
    unittest.main()
