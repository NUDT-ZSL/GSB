from __future__ import annotations

import json
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from retail_backfill.analysis import analyze_bundle
from retail_backfill.cli import main as cli_main
from retail_backfill.errors import (
    E_CHECKPOINT_VERSION_MISMATCH,
    E_DIGEST_LENGTH_INVALID,
    E_MANIFEST_DUPLICATE_SHARD,
    E_SEQ_REGRESSION,
    BusinessError,
)
from retail_backfill.fault_check import run_fault_checks
from retail_backfill.generator import DEFAULT_SEED, expected_digest, generate_sample, write_cycle_fixture
from retail_backfill.ledger import BudgetLedger
from retail_backfill.loader import detect_dependency_cycle, load_input
from retail_backfill.model import read_json, write_json
from retail_backfill.planner import build_bandwidth_plan


class KernelTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = Path(tempfile.mkdtemp(prefix="rb-test-"))
        self.sample_dir = self.temp_dir / "sample"
        generate_sample(self.sample_dir, DEFAULT_SEED)
        self.bundle = load_input(self.sample_dir)
        self.analysis = analyze_bundle(self.bundle)

    def tearDown(self) -> None:
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_generator_is_deterministic_and_digest_truth_matches(self) -> None:
        second_sample = self.temp_dir / "sample-copy"
        generate_sample(second_sample, DEFAULT_SEED)
        for filename in ("manifest.json", "terminals.json", "policy.json", "events.jsonl", "transfer_faults.json"):
            self.assertEqual((self.sample_dir / filename).read_bytes(), (second_sample / filename).read_bytes())

        self.assertEqual(len(self.bundle.shards), 91)
        self.assertEqual(len(self.bundle.terminals), 7)
        self.assertEqual(sum(item.lag_count for item in self.analysis.terminals), 57)

        for shard in self.bundle.shards:
            self.assertEqual(
                shard.digest,
                expected_digest(self.bundle.seed, shard.shard_id, shard.commit_seq, shard.bytes, shard.category),
            )

    def test_lag_matrix_uses_per_shard_sequence_not_terminal_order(self) -> None:
        report_order = [item.terminal.terminal_id for item in self.analysis.ordered()]
        self.assertEqual(report_order, ["T04", "T02", "T07", "T01", "T03", "T05", "T06"])

        for terminal_analysis in self.analysis.terminals:
            terminal = terminal_analysis.terminal
            expected_lag = [
                shard.shard_id
                for shard in self.bundle.shards
                if shard.terminal_id == terminal.terminal_id and shard.commit_seq > terminal.last_commit_seq
            ]
            self.assertEqual([item.shard_id for item in terminal_analysis.lag_items], expected_lag)
            for item in terminal_analysis.lag_items:
                self.assertEqual(item.delta, item.commit_seq - terminal.last_commit_seq)
            for shard_id, cell in terminal_analysis.matrix.items():
                self.assertEqual(cell["is_lagging"], cell["sequence_delta"] > 0)

        t06 = self.analysis.by_id("T06")
        self.assertEqual(t06.level, "L4_CRITICAL")
        self.assertEqual(t06.lag_count, 12)
        t04 = self.analysis.by_id("T04")
        self.assertEqual(t04.level, "L3_HIGH")
        self.assertLess(t04.priority_key(), self.analysis.by_id("T01").priority_key())

    def test_bandwidth_plan_packs_all_shards_without_exceeding_cap(self) -> None:
        batches = build_bandwidth_plan(self.analysis)
        self.assertGreater(len(batches), 0)
        planned_ids: list[str] = []
        for batch in batches:
            self.assertLessEqual(batch.bandwidth_bytes, self.bundle.policy.batch_bandwidth_bytes)
            self.assertLessEqual(batch.bandwidth_requested_bytes, self.bundle.policy.batch_bandwidth_bytes)
            planned_ids.extend(str(item["shard_id"]) for item in batch.items)
            self.assertGreater(batch.rate_limit_bps, 0)

        expected_lag_ids = sorted(item.shard_id for item in self.analysis.lag_shards_all())
        self.assertEqual(sorted(planned_ids), expected_lag_ids)
        self.assertEqual(len(planned_ids), len(set(planned_ids)))
        self.assertEqual(batches[0].terminal_ids[:2], ["T04", "T02"])

    def test_budget_ledger_enforces_cap_and_replays(self) -> None:
        ledger = BudgetLedger(cap=1000)
        ledger.freeze("B-0001", 600, 0.0)
        release, settle = ledger.complete_freeze("B-0001", 600, 1.0)
        self.assertEqual(release.amount, 600)
        self.assertEqual(settle.amount, 600)
        ledger.append_budget(400, 2.0)
        ledger.freeze("B-0002", 800, 2.0)
        ledger.complete_freeze("B-0002", 800, 3.0)
        ledger.validate_invariants()

        with self.assertRaises(BusinessError) as context:
            BudgetLedger(cap=100).freeze("B-FAULT", 101, 0.0)
        self.assertEqual(context.exception.code, "E_BUDGET_OVER_LIMIT")

        replay_rows = []
        for entry in ledger.entries:
            row = entry.to_dict()
            row["cap_after"] = row.pop("budget_cap_after")
            replay_rows.append(row)
        replayed = BudgetLedger.from_rows(1000, replay_rows)
        replayed.validate_invariants()
        self.assertEqual(replayed.consumed, 1400)
        self.assertEqual(replayed.cap, 1400)

    def test_duplicate_shard_preserves_parsed_entries(self) -> None:
        case_dir = self.temp_dir / "duplicate"
        case_dir.mkdir()
        digest = "a" * 64
        write_json(case_dir / "manifest.json", {
            "seed": 1,
            "digest_hex_length": 64,
            "shards": [
                {"shard_id": "SH-DUP", "terminal_id": "T1", "category": "image", "bytes": 10, "digest": digest, "commit_seq": 1},
                {"shard_id": "SH-DUP", "terminal_id": "T2", "category": "image", "bytes": 11, "digest": digest, "commit_seq": 2},
            ],
        })
        write_json(case_dir / "terminals.json", {"terminals": [
            {"terminal_id": "T1", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []},
            {"terminal_id": "T2", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []},
        ]})
        write_json(case_dir / "policy.json", {"read_budget_bytes": 1000, "batch_bandwidth_bytes": 1000, "backfill_rate_bytes_per_sec": 100})
        (case_dir / "events.jsonl").write_text("", encoding="utf-8")
        write_json(case_dir / "transfer_faults.json", {"rules": []})

        with self.assertRaises(BusinessError) as context:
            load_input(case_dir)
        self.assertEqual(context.exception.code, E_MANIFEST_DUPLICATE_SHARD)
        self.assertGreaterEqual(len(context.exception.details["parsed_entries"]), 1)

    def test_sequence_regression_and_digest_length_codes(self) -> None:
        regression_dir = self.temp_dir / "regression"
        regression_dir.mkdir()
        digest = "b" * 64
        write_json(regression_dir / "manifest.json", {"digest_hex_length": 64, "shards": [
            {"shard_id": "SH-1", "terminal_id": "T1", "bytes": 10, "digest": digest, "commit_seq": 10},
            {"shard_id": "SH-2", "terminal_id": "T1", "bytes": 11, "digest": digest, "commit_seq": 9},
        ]})
        write_json(regression_dir / "terminals.json", {"terminals": [{"terminal_id": "T1", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []}]})
        write_json(regression_dir / "policy.json", {"read_budget_bytes": 1000, "batch_bandwidth_bytes": 1000, "backfill_rate_bytes_per_sec": 100})
        (regression_dir / "events.jsonl").write_text("", encoding="utf-8")
        write_json(regression_dir / "transfer_faults.json", {"rules": []})
        with self.assertRaises(BusinessError) as context:
            load_input(regression_dir)
        self.assertEqual(context.exception.code, E_SEQ_REGRESSION)

        bad_digest_dir = self.temp_dir / "bad-digest"
        bad_digest_dir.mkdir()
        write_json(bad_digest_dir / "manifest.json", {"digest_hex_length": 64, "shards": [
            {"shard_id": "SH-BAD", "terminal_id": "T1", "bytes": 10, "digest": "short", "commit_seq": 1},
        ]})
        write_json(bad_digest_dir / "terminals.json", {"terminals": [{"terminal_id": "T1", "urgency_weight": 1, "last_commit_seq": 0, "held_shards": []}]})
        write_json(bad_digest_dir / "policy.json", {"read_budget_bytes": 1000, "batch_bandwidth_bytes": 1000, "backfill_rate_bytes_per_sec": 100})
        (bad_digest_dir / "events.jsonl").write_text("", encoding="utf-8")
        write_json(bad_digest_dir / "transfer_faults.json", {"rules": []})
        with self.assertRaises(BusinessError) as context:
            load_input(bad_digest_dir)
        self.assertEqual(context.exception.code, E_DIGEST_LENGTH_INVALID)

    def test_dependency_cycle_returns_locatable_path(self) -> None:
        cycle_dir = self.temp_dir / "cycle"
        write_cycle_fixture(cycle_dir)
        cycle_bundle = load_input(cycle_dir)
        with self.assertRaises(BusinessError) as context:
            detect_dependency_cycle(cycle_bundle)
        self.assertEqual(context.exception.code, "E_DEPENDENCY_CYCLE")
        self.assertEqual(context.exception.details["cycle_path"], ["TC1", "TC2", "TC1"])

    def test_fault_checker_reports_all_stable_codes(self) -> None:
        report = run_fault_checks(self.temp_dir / "faults")
        self.assertTrue(report["all_passed"], report)
        codes = {case["case"]: case["observed_code"] for case in report["cases"]}
        self.assertEqual(codes["truncate_checkpoint"], "E_CHECKPOINT_TRUNCATED")
        self.assertEqual(codes["version_mismatch_snapshot"], E_CHECKPOINT_VERSION_MISMATCH)
        self.assertEqual(codes["dependency_cycle"], "E_DEPENDENCY_CYCLE")
        self.assertEqual(codes["over_limit_budget"], "E_BUDGET_OVER_LIMIT")

    def test_cli_run_resume_and_version_mismatch_recompute(self) -> None:
        workdir = self.temp_dir / "work"
        rc = cli_main(["run", "--input", str(self.sample_dir), "--workdir", str(workdir), "--restart"])
        self.assertEqual(rc, 0)
        report = read_json(workdir / "reports" / "diagnosis.json")
        self.assertTrue(report["gate"]["can_open"], report["gate"])
        self.assertTrue(all(item["lag_cleared"] for item in report["terminal_diagnostics"] if item["lag_shard_count"]))
        self.assertGreaterEqual(report["acceptance_checks"]["batch_bandwidth_respected"], True)
        self.assertTrue(report["ledger"]["invariants_valid"])

        result_rows = [result for batch in report["batches"] for result in batch["results"]]
        self.assertIn("DIGEST_MISMATCH", [row["outcome"] for row in result_rows])
        self.assertIn("MISSING", [row["outcome"] for row in result_rows])
        for terminal in report["terminal_diagnostics"]:
            self.assertEqual(terminal["digest_mismatch_current_count"], 0)
            self.assertEqual(terminal["missing_current_count"], 0)

        resume_rc = cli_main(["run", "--input", str(self.sample_dir), "--workdir", str(workdir)])
        self.assertEqual(resume_rc, 0)

        mismatch_work = self.temp_dir / "mismatch"
        shutil.copytree(workdir, mismatch_work)
        checkpoint_path = mismatch_work / "checkpoints" / "checkpoint.json"
        checkpoint = read_json(checkpoint_path)
        checkpoint["checkpoint_version"] = "rb-checkpoint/old"
        checkpoint["schema_version"] = 0
        write_json(checkpoint_path, checkpoint)
        mismatch_rc = cli_main(["run", "--input", str(self.sample_dir), "--workdir", str(mismatch_work)])
        self.assertEqual(mismatch_rc, 0)
        mismatch_report = read_json(mismatch_work / "reports" / "diagnosis.json")
        self.assertEqual(mismatch_report["runtime_notice"]["mode"], "recomputed_after_version_mismatch")
        self.assertTrue(mismatch_report["gate"]["can_open"])
        self.assertTrue(list((mismatch_work / "archive").glob("version-mismatch-*")))

    def test_terminal_added_event_is_applied_at_boundary(self) -> None:
        case_dir = self.temp_dir / "terminal-added"
        case_dir.mkdir()
        write_json(case_dir / "manifest.json", {
            "seed": 7,
            "digest_hex_length": 64,
            "shards": [
                {"shard_id": "SH-BASE-1", "terminal_id": "T1", "category": "image", "bytes": 1000, "digest": "c" * 64, "commit_seq": 100},
            ],
        })
        write_json(case_dir / "terminals.json", {"terminals": [
            {"terminal_id": "T1", "name": "基准店", "urgency_weight": 10, "last_commit_seq": 100, "held_shards": ["SH-BASE-1"]},
        ]})
        write_json(case_dir / "policy.json", {
            "read_budget_bytes": 100000,
            "batch_bandwidth_bytes": 100000,
            "backfill_rate_bytes_per_sec": 100000,
            "digest_hex_length": 64,
            "logical_batch_seconds": 1.0,
            "max_attempts": 3,
        })
        event = {
            "event_seq": 1,
            "logical_time": 0.0,
            "type": "terminal_added",
            "terminal": {
                "terminal_id": "T2",
                "name": "事件新接入店",
                "urgency_weight": 95,
                "last_commit_seq": 200,
                "held_shards": [],
                "source_id": "CENTRAL",
                "online": True,
            },
            "shards": [
                {"shard_id": "SH-NEW-1", "terminal_id": "T2", "category": "product_image", "bytes": 5000, "digest": "d" * 64, "commit_seq": 201},
            ],
        }
        (case_dir / "events.jsonl").write_text(json.dumps(event, ensure_ascii=False) + "\n", encoding="utf-8")
        write_json(case_dir / "transfer_faults.json", {"rules": []})

        workdir = self.temp_dir / "added-work"
        rc = cli_main(["run", "--input", str(case_dir), "--workdir", str(workdir), "--restart"])
        self.assertEqual(rc, 0)
        report = read_json(workdir / "reports" / "diagnosis.json")
        self.assertTrue(report["gate"]["can_open"], report["gate"])
        terminal_ids = {terminal["terminal_id"]: terminal for terminal in report["terminal_diagnostics"]}
        self.assertIn("T2", terminal_ids)
        self.assertTrue(terminal_ids["T2"]["lag_cleared"])
        self.assertEqual(report["events"][0]["type"], "terminal_added")
        self.assertEqual(report["initial_lag"]["priority_order"][0], "T2")

    @staticmethod
    def _read_shard_rows(workdir: Path) -> list[dict]:
        import sqlite3

        connection = sqlite3.connect(workdir / "state" / "backfill.db")
        connection.row_factory = sqlite3.Row
        try:
            return [dict(row) for row in connection.execute("SELECT * FROM shards")]
        finally:
            connection.close()


if __name__ == "__main__":
    unittest.main(verbosity=2)
