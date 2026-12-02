from __future__ import annotations

import json
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

from wildlife_loader.engine import run_simulation
from wildlife_loader.generator import apply_injection, generate_case
from wildlife_loader.reference import build_tick_ledger, verify_result
from wildlife_loader.validation import ValidationError, parse_case, topological_order


def generated_case(injection: str | None = None, boundary: str = "exact", recover: bool = False):
    raw = generate_case(seed=20261203, shard_count=8, batch_count=14)
    if injection:
        raw = apply_injection(raw, injection, boundary)
    case = parse_case(raw)
    result = run_simulation(case, recover_after_failure=recover)
    audit = verify_result(case, result)
    return raw, case, result, audit


class ValidationTests(unittest.TestCase):
    def test_generated_view_is_deterministic_and_order_is_unique(self):
        first = parse_case(generate_case())
        second = parse_case(generate_case())
        self.assertEqual(
            json.dumps(first.raw, sort_keys=True, ensure_ascii=False),
            json.dumps(second.raw, sort_keys=True, ensure_ascii=False),
        )
        order = topological_order(first.shards)
        self.assertEqual(len(order), len(set(order)))
        self.assertEqual(set(order), {shard.shard_id for shard in first.shards})

    def test_negative_size_has_field_error(self):
        raw = {
            "memory_lease": {"capacity_bytes": 100, "old_version_bytes": 10},
            "shards": [{"shard_id": "S1", "size_bytes": -1, "dependencies": [], "tensor": "t"}],
            "requests": [],
        }
        with self.assertRaises(ValidationError) as ctx:
            parse_case(raw)
        paths = [item.path for item in ctx.exception.field_errors]
        self.assertIn("shards[0].size_bytes", paths)
        self.assertEqual(ctx.exception.business_code, 1102)

    def test_missing_dependency_has_field_error(self):
        raw = {
            "memory_lease": {"capacity_bytes": 100, "old_version_bytes": 10},
            "shards": [{"shard_id": "S1", "size_bytes": 10, "dependencies": ["NOPE"], "tensor": "t"}],
            "requests": [],
        }
        with self.assertRaises(ValidationError) as ctx:
            parse_case(raw)
        self.assertTrue(any(item.code == 1104 and "NOPE" in item.message for item in ctx.exception.field_errors))

    def test_cycle_has_field_error(self):
        raw = {
            "memory_lease": {"capacity_bytes": 100, "old_version_bytes": 10},
            "shards": [
                {"shard_id": "A", "size_bytes": 10, "dependencies": ["C"], "tensor": "t"},
                {"shard_id": "B", "size_bytes": 10, "dependencies": ["A"], "tensor": "t"},
                {"shard_id": "C", "size_bytes": 10, "dependencies": ["B"], "tensor": "t"},
            ],
            "requests": [],
        }
        with self.assertRaises(ValidationError) as ctx:
            parse_case(raw)
        self.assertTrue(any(item.code == 1105 for item in ctx.exception.field_errors))

    def test_ready_set_order_size_desc_then_id_asc(self):
        raw = {
            "memory_lease": {"capacity_bytes": 10000, "old_version_bytes": 0},
            "shards": [
                {"shard_id": "SAME-B", "size_bytes": 100, "dependencies": [], "tensor": "t"},
                {"shard_id": "BIG", "size_bytes": 300, "dependencies": [], "tensor": "t"},
                {"shard_id": "SAME-A", "size_bytes": 100, "dependencies": [], "tensor": "t"},
                {"shard_id": "AFTER", "size_bytes": 200, "dependencies": ["BIG"], "tensor": "t"},
            ],
            "requests": [],
        }
        case = parse_case(raw)
        self.assertEqual(topological_order(case.shards), ["BIG", "AFTER", "SAME-A", "SAME-B"])

        tie_raw = {
            "memory_lease": {"capacity_bytes": 10000, "old_version_bytes": 0},
            "shards": [
                {"shard_id": "TIE-B", "size_bytes": 100, "dependencies": [], "tensor": "t"},
                {"shard_id": "TIE-A", "size_bytes": 100, "dependencies": [], "tensor": "t"},
                {"shard_id": "LAST", "size_bytes": 1, "dependencies": ["TIE-A", "TIE-B"], "tensor": "t"},
            ],
            "requests": [],
        }
        tie_case = parse_case(tie_raw)
        self.assertEqual(topological_order(tie_case.shards), ["TIE-A", "TIE-B", "LAST"])


class KernelScenarioTests(unittest.TestCase):
    def test_normal_sample_switch_boundary_and_reference(self):
        _, case, result, audit = generated_case()
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(result["status"], "SWITCHED")
        self.assertEqual(result["summary"]["switch_count"], 1)
        switch = result["version_events"][0]
        old_batches = [b for b in result["batches"] if b["used_version_id"] == case.lease.old_version_id]
        new_batches = [b for b in result["batches"] if b["used_version_id"] == case.new_version_id]
        self.assertTrue(old_batches and new_batches)
        self.assertTrue(all(b["version_attribution_count"] == 1 for b in result["batches"]))
        self.assertEqual(switch["last_old_arrival_batch"]["arrival_time"], max(b["arrival_time"] for b in old_batches))
        self.assertEqual(switch["first_new_arrival_batch"]["arrival_time"], min(b["arrival_time"] for b in new_batches))
        in_flight = [
            event for event in result["schedule"]["timeline"]
            if event["event_type"] == "BATCH_STARTED" and event["batch_id"] == "B-009"
        ]
        self.assertTrue(in_flight)

    def test_memory_block_resumes_same_shard_after_workspace_release(self):
        raw = {
            "memory_lease": {
                "capacity_bytes": 2000,
                "old_version_bytes": 1000,
                "load_bytes_per_tick": 1000,
                "inference_photos_per_tick": 4,
            },
            "shards": [{"shard_id": "S1", "size_bytes": 1000, "dependencies": [], "tensor": "tensor.one"}],
            "requests": [
                {"batch_id": "B1", "arrival_time": 0, "max_latency_ticks": 10, "photo_count": 1, "workspace_bytes": 500}
            ],
        }
        case = parse_case(raw)
        result = run_simulation(case)
        audit = verify_result(case, result)
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(result["status"], "SWITCHED")
        block = result["block_points"][0]
        self.assertEqual(block["shard_id"], "S1")
        self.assertEqual(block["required_bytes"], 1000)
        self.assertEqual(block["current_free_bytes"], 500)
        self.assertEqual(block["deficit_bytes"], 500)
        self.assertEqual(block["resumed_time"], 1)
        shard = result["schedule"]["shard_events"][0]
        self.assertEqual(shard["start_time"], 1)
        batch = result["batches"][0]
        self.assertEqual(batch["start_time"], 0)
        self.assertEqual(batch["finish_time"], 1)
        self.assertEqual(batch["used_version_id"], case.lease.old_version_id)

    def test_boundary_matrix_three_judgments(self):
        expected = {
            "exact": "SWITCHED",
            "minus-one": "BLOCKED_MEMORY",
            "shadow-only": "PUBLISH_BLOCKED_SHADOW_READY",
        }
        for boundary, status in expected.items():
            _, case, result, audit = generated_case("memory-boundary", boundary)
            self.assertTrue(audit["passed"], (boundary, audit["mismatches"]))
            self.assertEqual(result["status"], status, boundary)
            if boundary == "exact":
                self.assertEqual(len(result["version_events"]), 1)
                self.assertEqual(result["memory_ledger"]["peak_bytes"], 65404928)
            elif boundary == "minus-one":
                self.assertEqual(len(result["version_events"]), 0)
                block = result["block_points"][0]
                self.assertEqual(block["shard_id"], "SH-007")
                self.assertEqual(block["deficit_bytes"], 1)
                self.assertEqual(result["summary"]["new_version_batch_count"], 0)
            else:
                self.assertEqual(len(result["version_events"]), 0)
                self.assertEqual(result["memory_ledger"]["peak_bytes"], 51183616)
                self.assertEqual(result["publish_block"]["shortfall_bytes"], 14221312)

    def test_partial_failure_rollback_plan_preserves_ready(self):
        _, case, result, audit = generated_case("load-failure")
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(result["status"], "ROLLED_BACK_OLD_PARTIAL")
        rollback = result["rollback_records"][0]
        self.assertEqual(rollback["fallback_point"]["ready_shard_ids"], ["SH-001", "SH-004", "SH-008"])
        self.assertEqual(rollback["invalidated_shard_ids"], ["SH-003"])
        plan = result["recovery_plan"]
        self.assertFalse(set(plan["preserved_ready_shard_ids"]) & set(plan["replan_order"]))
        self.assertIn("SH-003", plan["replan_order"])
        self.assertTrue(all(b["used_version_id"] == case.lease.old_version_id for b in result["batches"]))

    def test_recovery_does_not_reload_ready_shards(self):
        _, case, result, audit = generated_case("load-failure", recover=True)
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(result["status"], "RECOVERED_SWITCHED")
        starts = [e["shard_id"] for e in result["schedule"]["timeline"] if e["event_type"] == "SHARD_STARTED"]
        self.assertEqual(starts.count("SH-001"), 1)
        self.assertEqual(starts.count("SH-004"), 1)
        self.assertEqual(starts.count("SH-008"), 1)
        self.assertEqual(starts.count("SH-003"), 2)
        self.assertEqual(len(result["rollback_records"]), 1)
        self.assertEqual(result["recovery_plan"]["status"], "EXECUTED")

    def test_first_shard_failure_abandons_switch_with_empty_fallback(self):
        raw = generate_case(shard_count=3, batch_count=2)
        raw["injection"] = {"type": "load-failure", "fail_shard_id": raw["shards"][0]["shard_id"]}
        case = parse_case(raw)
        result = run_simulation(case)
        audit = verify_result(case, result)
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(result["status"], "ABANDONED_SWITCH_NO_SHADOW")
        rollback = result["rollback_records"][0]
        self.assertEqual(rollback["fallback_point"]["ready_shard_ids"], [])
        self.assertEqual(rollback["invalidated_shard_ids"], [raw["shards"][0]["shard_id"]])
        self.assertEqual(len(result["version_events"]), 0)

    def test_deadline_miss_produces_starvation_warning(self):
        raw = {
            "memory_lease": {"capacity_bytes": 100000, "old_version_bytes": 1000},
            "shards": [{"shard_id": "S1", "size_bytes": 100, "dependencies": [], "tensor": "t"}],
            "requests": [
                {
                    "batch_id": "LATE",
                    "arrival_time": 0,
                    "max_latency_ticks": 1,
                    "photo_count": 12,
                    "workspace_bytes": 0,
                }
            ],
        }
        case = parse_case(raw)
        result = run_simulation(case)
        audit = verify_result(case, result)
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(len(result["starvation_warnings"]), 1)
        self.assertEqual(result["starvation_warnings"][0]["batch_id"], "LATE")
        self.assertFalse(result["batches"][0]["deadline_met"])
        self.assertEqual(result["batches"][0]["latency_ticks"], 3)

    def test_tick_ledger_expands_each_logical_tick(self):
        _, case, result, audit = generated_case()
        self.assertTrue(audit["passed"], audit["mismatches"])
        tick_ledger = build_tick_ledger(case, result)
        self.assertTrue(tick_ledger["included"])
        self.assertEqual(tick_ledger["snapshot_count"], tick_ledger["end_time"] + 1)
        self.assertEqual(tick_ledger["peak_bytes"], result["memory_ledger"]["peak_bytes"])
        self.assertTrue(all(row["free_bytes"] >= 0 for row in tick_ledger["snapshots"]))

    def test_empty_request_sequence_completes_and_switches(self):
        raw = {
            "memory_lease": {"capacity_bytes": 10000, "old_version_bytes": 1000},
            "shards": [{"shard_id": "S1", "size_bytes": 500, "dependencies": [], "tensor": "t"}],
            "requests": [],
        }
        case = parse_case(raw)
        result = run_simulation(case)
        audit = verify_result(case, result)
        self.assertTrue(audit["passed"], audit["mismatches"])
        self.assertEqual(result["status"], "SWITCHED")
        self.assertEqual(result["summary"]["batch_count"], 0)
        self.assertEqual(len(result["version_events"]), 1)


class CliTests(unittest.TestCase):
    def test_cli_generate_run_verify_and_invalid_exit(self):
        import subprocess

        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            sample_dir = tmp_path / "sample"
            gen = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "generate", "--seed", "7", "--shard-count", "4", "--batch-count", "5", "--out-dir", str(sample_dir)],
                cwd=ROOT, text=True, capture_output=True, env={**__import__("os").environ, "PYTHONPATH": str(SRC)},
            )
            self.assertEqual(gen.returncode, 0, gen.stderr)
            case_path = sample_dir / "case.json"
            run = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "run", "--case", str(case_path), "--output", str(tmp_path / "result.json")],
                cwd=ROOT, text=True, capture_output=True, env={**__import__("os").environ, "PYTHONPATH": str(SRC)},
            )
            self.assertEqual(run.returncode, 0, run.stderr)
            result = json.loads((tmp_path / "result.json").read_text())
            self.assertTrue(result["reference_check"]["passed"])

            verify = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "verify", "--case", str(case_path), "--result", str(tmp_path / "result.json")],
                cwd=ROOT, text=True, capture_output=True, env={**__import__("os").environ, "PYTHONPATH": str(SRC)},
            )
            self.assertEqual(verify.returncode, 0, verify.stderr)

            bad = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "run", "--case", str(case_path), "--inject", "cycle"],
                cwd=ROOT, text=True, capture_output=True, env={**__import__("os").environ, "PYTHONPATH": str(SRC)},
            )
            self.assertEqual(bad.returncode, 2)
            error = json.loads(bad.stdout)
            self.assertFalse(error["ok"])
            self.assertTrue(any(e["code"] == 1105 for e in error["error"]["field_errors"]))


if __name__ == "__main__":
    unittest.main(verbosity=2)
