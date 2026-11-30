from __future__ import annotations

import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from audit_kernel.canonical import (
    GENESIS_HASH,
    compute_chain_hash,
)
from audit_kernel.engine import append_events, recover, verify
from audit_kernel.errors import AuditError

ROOT = Path(__file__).resolve().parents[1]
NORMAL_INPUT = ROOT / "samples" / "normal_events.json"


class AuditKernelTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary = tempfile.TemporaryDirectory(dir=ROOT, prefix=".test-audit-")
        self.work = Path(self._temporary.name)
        self.db = self.work / "audit.db"
        self.log = self.work / "audit.jsonl"
        self.report = self.work / "report.json"

    def tearDown(self) -> None:
        self._temporary.cleanup()

    def _append(self, input_path: Path = NORMAL_INPUT, *, reset: bool = False) -> dict:
        return append_events(
            self.db,
            self.log,
            input_path,
            cli_batch_size=3,
            reset=reset,
        )

    def _copy_baseline(self, target: Path) -> tuple[Path, Path]:
        target.mkdir(parents=True, exist_ok=True)
        db = target / "audit.db"
        log = target / "audit.jsonl"
        shutil.copy2(self.db, db)
        shutil.copy2(self.log, log)
        return db, log

    def _read_records(self) -> list[dict]:
        return [
            json.loads(line)
            for line in self.log.read_text(encoding="utf-8").splitlines()
        ]

    def _write_records(self, records: list[dict]) -> None:
        self.log.write_text(
            "\n".join(
                json.dumps(
                    record,
                    ensure_ascii=False,
                    sort_keys=True,
                    separators=(",", ":"),
                )
                for record in records
            )
            + "\n",
            encoding="utf-8",
        )

    def _assert_full_recompute(self, records: list[dict]) -> str:
        previous = GENESIS_HASH
        for index, record in enumerate(records, start=1):
            self.assertEqual(record["record_seq"], index)
            expected = compute_chain_hash(previous, record)
            self.assertEqual(record["chain_hash"], expected)
            previous = expected
        return previous

    def test_normal_chain_checkpoints_and_deterministic_report(self) -> None:
        summary = self._append()
        self.assertEqual(summary["total_record_count"], 7)
        records = self._read_records()
        self.assertEqual(
            [record["event_id"] for record in records],
            [
                "EVT-0001",
                "EVT-0002",
                "EVT-0003",
                "EVT-0004",
                "EVT-0005",
                "EVT-0006",
                "EVT-0007",
            ],
        )
        self._assert_full_recompute(records)

        with closing(sqlite3.connect(self.db)) as conn:
            rows = conn.execute(
                """
                SELECT batch_seq, first_seq, last_seq, cumulative_count,
                       end_chain_hash, chain_hashes, generated_at, status
                FROM checkpoints ORDER BY batch_seq
                """
            ).fetchall()
        self.assertEqual([row[0] for row in rows], [1, 2, 3])
        self.assertEqual([row[1] for row in rows], [1, 4, 7])
        self.assertEqual([row[2] for row in rows], [3, 6, 7])
        self.assertEqual([row[3] for row in rows], [3, 6, 7])
        self.assertTrue(all(row[6] for row in rows))
        self.assertTrue(all(row[7] == "valid" for row in rows))
        for row in rows:
            hashes = json.loads(row[5])
            self.assertEqual(len(hashes), row[2] - row[1] + 1)
            self.assertEqual(row[4], hashes[-1])

        first = verify(self.db, self.log, self.report)
        first_bytes = self.report.read_bytes()
        self.assertEqual(first["final_conclusion"], "complete")
        self.assertTrue(first["verification"]["passed"])
        self.assertEqual(first["audit_evidence"]["total_record_count"], 7)

        verify(self.db, self.log, self.report)
        self.assertEqual(self.report.read_bytes(), first_bytes)

    def test_tail_truncation_locates_missing_and_pending_ranges(self) -> None:
        self._append()
        db, log = self._copy_baseline(self.work / "truncated")
        lines = log.read_bytes().splitlines(keepends=True)
        log.write_bytes(b"".join(lines[:4]))
        report = verify(db, log, self.work / "truncated-report.json")

        self.assertEqual(report["final_conclusion"], "truncated")
        self.assertTrue(report["truncation"]["truncated_inside_batch"])
        self.assertEqual(report["truncation"]["unusable_batch_seq"], 2)
        self.assertEqual(report["truncation"]["last_trusted_record_seq"], 3)
        self.assertEqual(
            report["truncation"]["recovery_pending_range"],
            {"start_seq": 4, "end_seq": 4, "record_count": 1},
        )
        self.assertEqual(
            report["truncation"]["missing_record_seq"],
            {"start_seq": 5, "end_seq": 7, "record_count": 3},
        )
        statuses = {
            item["batch_seq"]: item["status"]
            for item in report["checkpoint_summary"]["statuses"]
        }
        self.assertEqual(statuses, {1: "valid", 2: "invalid", 3: "missing"})
        self.assertEqual(report["first_anomaly"]["record_seq"], 5)

        with closing(sqlite3.connect(db)) as conn:
            persisted = dict(
                conn.execute("SELECT batch_seq, status FROM checkpoints").fetchall()
            )
        self.assertEqual(persisted, {1: "valid", 2: "invalid", 3: "missing"})

    def test_middle_rewrite_forward_propagation_and_recovery(self) -> None:
        self._append()
        records = self._read_records()
        original_head = records[-1]["chain_hash"]
        records[1]["event_type"] = "ARCHIVED-BY-ATTACKER"
        self._write_records(records)
        tampered_head = records[-1]["chain_hash"]

        tampered_report = verify(self.db, self.log, self.report)
        self.assertEqual(tampered_report["final_conclusion"], "tampered")
        self.assertEqual(tampered_report["first_anomaly"]["record_seq"], 2)
        self.assertEqual(tampered_report["first_anomaly"]["field"], "chain_hash")
        self.assertEqual(
            tampered_report["affected_interval"],
            {"start_seq": 2, "end_seq": 7, "record_count": 6},
        )
        self.assertEqual(tampered_report["tampering"]["invalidated_checkpoint_batches"], [1, 2, 3])

        recovery = recover(self.db, self.log, self.work / "recovery.json")
        self.assertEqual(recovery["final_conclusion"], "recovery_success")
        self.assertEqual(recovery["recovery"]["trusted_record_seq"], 0)
        self.assertEqual(recovery["recovery"]["before_chain_head"], tampered_head)
        repaired = self._read_records()
        repaired_head = self._assert_full_recompute(repaired)
        self.assertEqual(recovery["recovery"]["after_chain_head"], repaired_head)
        self.assertNotEqual(tampered_head, repaired_head)
        self.assertNotEqual(original_head, repaired_head)

        with closing(sqlite3.connect(self.db)) as conn:
            history = conn.execute(
                "SELECT batch_seq, status FROM checkpoint_history ORDER BY batch_seq"
            ).fetchall()
            operations = conn.execute("SELECT COUNT(*) FROM recovery_operations").fetchone()[0]
            current = conn.execute("SELECT status FROM checkpoints").fetchall()
        self.assertEqual(history, [(1, "invalid"), (2, "invalid"), (3, "invalid")])
        self.assertEqual(operations, 1)
        self.assertTrue(all(row[0] == "valid" for row in current))

        first_recovery_bytes = (self.work / "recovery.json").read_bytes()
        recover(self.db, self.log, self.work / "recovery.json")
        self.assertEqual((self.work / "recovery.json").read_bytes(), first_recovery_bytes)

        after = verify(self.db, self.log, self.work / "after.json")
        self.assertEqual(after["final_conclusion"], "recovery_success")
        self.assertTrue(after["verification"]["passed"])

    def test_batch_boundary_rewrite_uses_last_complete_checkpoint(self) -> None:
        self._append()
        records = self._read_records()
        records[3]["operator_id"] = "EMP-REWRITER"
        self._write_records(records)

        report = verify(self.db, self.log, self.report)
        self.assertEqual(report["first_anomaly"]["record_seq"], 4)
        self.assertTrue(report["tampering"]["batch_boundary_rewrite"])
        self.assertEqual(report["audit_evidence"]["last_trusted_record_seq"], 3)
        self.assertEqual(report["tampering"]["invalidated_checkpoint_batches"], [2, 3])

        recovery = recover(self.db, self.log, self.work / "recovery.json")
        self.assertEqual(recovery["final_conclusion"], "recovery_success")
        self.assertEqual(recovery["recovery"]["trusted_checkpoint_batch_seq"], 1)
        self.assertEqual(recovery["recovery"]["trusted_record_seq"], 3)
        self._assert_full_recompute(self._read_records())

    def test_self_consistent_rehash_is_caught_by_checkpoint(self) -> None:
        self._append()
        records = self._read_records()
        records[1]["event_type"] = "silently-rewritten"
        previous = GENESIS_HASH
        for record in records:
            record["chain_hash"] = compute_chain_hash(previous, record)
            previous = record["chain_hash"]
        self._write_records(records)

        report = verify(self.db, self.log, self.report)
        self.assertEqual(report["final_conclusion"], "tampered")
        self.assertEqual(report["first_anomaly"]["record_seq"], 2)
        self.assertEqual(report["first_anomaly"]["field"], "checkpoint_chain_hash")
        self.assertEqual(
            report["affected_interval"],
            {"start_seq": 2, "end_seq": 7, "record_count": 6},
        )
        log_before_recovery = self.log.read_bytes()
        recovery = recover(self.db, self.log, self.work / "rehash-recovery.json")
        self.assertEqual(recovery["final_conclusion"], "recovery_success")
        self.assertEqual(
            recovery["recovery"]["before_chain_head"],
            recovery["recovery"]["after_chain_head"],
        )
        self.assertEqual(self.log.read_bytes(), log_before_recovery)
        self._assert_full_recompute(self._read_records())

    def test_recover_truncated_partial_batch_preserves_invalid_history(self) -> None:
        self._append()
        db, log = self._copy_baseline(self.work / "truncated-recovery")
        lines = log.read_bytes().splitlines(keepends=True)
        log.write_bytes(b"".join(lines[:4]))

        report = recover(db, log, self.work / "truncated-recovery.json")
        self.assertEqual(report["final_conclusion"], "recovery_success")
        self.assertEqual(report["recovery"]["trusted_record_seq"], 3)
        self.assertEqual(
            report["recovery"]["missing_record_seq"],
            {"start_seq": 5, "end_seq": 7},
        )
        records = [
            json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(len(records), 4)
        previous = GENESIS_HASH
        for index, record in enumerate(records, start=1):
            self.assertEqual(record["record_seq"], index)
            expected = compute_chain_hash(previous, record)
            self.assertEqual(record["chain_hash"], expected)
            previous = expected

        with closing(sqlite3.connect(db)) as conn:
            current = conn.execute(
                "SELECT batch_seq, first_seq, last_seq, status FROM checkpoints ORDER BY batch_seq"
            ).fetchall()
            history = conn.execute(
                "SELECT batch_seq, status FROM checkpoint_history ORDER BY batch_seq"
            ).fetchall()
            operation = conn.execute(
                "SELECT missing_seq_start, missing_seq_end FROM recovery_operations"
            ).fetchone()
        self.assertEqual(current, [(1, 1, 3, "valid"), (2, 4, 4, "valid")])
        self.assertEqual(history, [(2, "invalid"), (3, "missing")])
        self.assertEqual(operation, (5, 7))

    def test_invalid_input_does_not_create_database_or_log(self) -> None:
        document = json.loads(NORMAL_INPUT.read_text(encoding="utf-8"))
        del document["events"][0]["payload_digest"]
        invalid = self.work / "invalid.json"
        invalid.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")

        with self.assertRaises(AuditError) as caught:
            self._append(invalid)
        self.assertEqual(caught.exception.code, "E_AUDIT_EVENT_FIELD")
        self.assertFalse(self.db.exists())
        self.assertFalse(self.log.exists())

        document = json.loads(NORMAL_INPUT.read_text(encoding="utf-8"))
        document["events"][0]["logical_time"] = "2026-12-01 09:00:00"
        invalid.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        with self.assertRaises(AuditError) as caught:
            self._append(invalid)
        self.assertEqual(caught.exception.code, "E_AUDIT_TIME_FORMAT")
        self.assertFalse(self.db.exists())
        self.assertFalse(self.log.exists())

    def test_duplicate_append_leaves_existing_state_unchanged(self) -> None:
        self._append()
        log_before = self.log.read_bytes()
        with closing(sqlite3.connect(self.db)) as conn:
            checkpoints_before = conn.execute(
                "SELECT * FROM checkpoints ORDER BY batch_seq"
            ).fetchall()
        with self.assertRaises(AuditError) as caught:
            self._append()
        self.assertEqual(caught.exception.code, "E_AUDIT_DUPLICATE_EVENT")
        self.assertEqual(self.log.read_bytes(), log_before)
        with closing(sqlite3.connect(self.db)) as conn:
            checkpoints_after = conn.execute(
                "SELECT * FROM checkpoints ORDER BY batch_seq"
            ).fetchall()
        self.assertEqual(checkpoints_after, checkpoints_before)

    def test_append_file_failure_rolls_back_database_and_log(self) -> None:
        from audit_kernel import engine

        original_write = engine.atomic_write_bytes

        def fail_for_log(path: str | Path, data: bytes) -> None:
            if Path(path).resolve() == self.log.resolve():
                raise AuditError("E_AUDIT_IO", "simulated log write failure")
            original_write(path, data)

        with mock.patch.object(engine, "atomic_write_bytes", side_effect=fail_for_log):
            with self.assertRaises(AuditError) as caught:
                self._append()
        self.assertEqual(caught.exception.code, "E_AUDIT_IO")
        self.assertFalse(self.db.exists())
        self.assertFalse(self.log.exists())

    def test_append_report_failure_rolls_back_log_and_checkpoints(self) -> None:
        from audit_kernel import engine

        summary_path = self.work / "append-summary.json"
        with mock.patch.object(
            engine,
            "write_report",
            side_effect=AuditError("E_AUDIT_IO", "simulated report write failure"),
        ):
            with self.assertRaises(AuditError) as caught:
                append_events(
                    self.db,
                    self.log,
                    NORMAL_INPUT,
                    cli_batch_size=3,
                    report_path=summary_path,
                )
        self.assertEqual(caught.exception.code, "E_AUDIT_IO")
        self.assertFalse(self.db.exists())
        self.assertFalse(self.log.exists())
        self.assertFalse(summary_path.exists())

    def test_recovery_database_failure_rolls_back_log(self) -> None:
        self._append()
        records = self._read_records()
        records[1]["event_type"] = "rewritten"
        self._write_records(records)
        log_before = self.log.read_bytes()
        with closing(sqlite3.connect(self.db)) as conn:
            checkpoints_before = conn.execute(
                "SELECT * FROM checkpoints ORDER BY batch_seq"
            ).fetchall()
            operations_before = conn.execute(
                "SELECT COUNT(*) FROM recovery_operations"
            ).fetchone()[0]

        from audit_kernel import engine

        with mock.patch.object(
            engine,
            "insert_recovery_operation",
            side_effect=AuditError("E_AUDIT_SQLITE", "simulated checkpoint write failure"),
        ):
            with self.assertRaises(AuditError) as caught:
                recover(self.db, self.log, self.work / "failed-recovery.json")
        self.assertTrue(caught.exception.code.startswith("E_AUDIT_"))
        self.assertEqual(self.log.read_bytes(), log_before)
        with closing(sqlite3.connect(self.db)) as conn:
            checkpoints_after = conn.execute(
                "SELECT * FROM checkpoints ORDER BY batch_seq"
            ).fetchall()
            operations_after = conn.execute(
                "SELECT COUNT(*) FROM recovery_operations"
            ).fetchone()[0]
        self.assertEqual(checkpoints_after, checkpoints_before)
        self.assertEqual(operations_after, operations_before)

    def test_recovery_report_failure_rolls_back_log_and_checkpoints(self) -> None:
        self._append()
        records = self._read_records()
        records[1]["event_type"] = "rewritten"
        self._write_records(records)
        log_before = self.log.read_bytes()
        with closing(sqlite3.connect(self.db)) as conn:
            checkpoints_before = conn.execute(
                "SELECT * FROM checkpoints ORDER BY batch_seq"
            ).fetchall()

        from audit_kernel import engine

        with mock.patch.object(
            engine,
            "write_report",
            side_effect=AuditError("E_AUDIT_IO", "simulated report write failure"),
        ):
            with self.assertRaises(AuditError):
                recover(self.db, self.log, self.work / "failed-report.json")
        self.assertEqual(self.log.read_bytes(), log_before)
        with closing(sqlite3.connect(self.db)) as conn:
            checkpoints_after = conn.execute(
                "SELECT * FROM checkpoints ORDER BY batch_seq"
            ).fetchall()
            operations_after = conn.execute(
                "SELECT COUNT(*) FROM recovery_operations"
            ).fetchone()[0]
        self.assertEqual(checkpoints_after, checkpoints_before)
        self.assertEqual(operations_after, 0)

    def test_cli_error_code_and_integrity_exit_status(self) -> None:
        document = json.loads(NORMAL_INPUT.read_text(encoding="utf-8"))
        document["events"][0]["logical_time"] = "not-a-time"
        invalid = self.work / "invalid-time.json"
        invalid.write_text(json.dumps(document, ensure_ascii=False), encoding="utf-8")
        command = [
            sys.executable,
            str(ROOT / "audit.py"),
            "append",
            "--input",
            str(invalid),
            "--db",
            str(self.db),
            "--log",
            str(self.log),
        ]
        result = subprocess.run(command, capture_output=True, text=True, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("E_AUDIT_TIME_FORMAT", result.stderr)

        self._append()
        records = self._read_records()
        records[0]["event_type"] = "rewritten"
        self._write_records(records)
        result = subprocess.run(
            [
                sys.executable,
                str(ROOT / "audit.py"),
                "verify",
                "--db",
                str(self.db),
                "--log",
                str(self.log),
                "--report",
                str(self.report),
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 1)
        self.assertIn("E_AUDIT_INTEGRITY", result.stderr)
        self.assertTrue(self.report.exists())


if __name__ == "__main__":
    unittest.main()
