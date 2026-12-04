import json
import tempfile
import unittest
from pathlib import Path

from lab_dispatch.audit import audit_idempotency
from lab_dispatch.cli import main
from lab_dispatch.config import load_config
from lab_dispatch.generator import generate_events
from lab_dispatch.kernel import adjudicate
from lab_dispatch.reconcile import ReconciliationError, assert_reconciled, collect_reconciliation_mismatches
from lab_dispatch.storage import connect_database, persist_result
from lab_dispatch.tasks import Task, TaskManifest, load_task_manifest
from lab_dispatch.verify import verify_database


ROOT = Path(__file__).resolve().parents[1]


class TaskManifestTests(unittest.TestCase):
    def test_valid_rows_and_line_numbered_rejections(self):
        manifest = load_task_manifest(ROOT / "config" / "tasks.csv")
        self.assertEqual(len(manifest.tasks), 6)
        self.assertEqual([item.line_no for item in manifest.rejections], [8, 9, 10, 11, 12])
        reasons = [";".join(item.reasons) for item in manifest.rejections]
        self.assertTrue(any("missing_fields:shard_key" in reason for reason in reasons))
        self.assertTrue(any("invalid_period" in reason for reason in reasons))
        self.assertTrue(any("invalid_priority" in reason for reason in reasons))
        self.assertTrue(any("missing_fields:idempotency_prefix" in reason for reason in reasons))
        self.assertTrue(any("duplicate_task_id_in_shard" in reason for reason in reasons))
        self.assertEqual(manifest.lookup("SHARD-UPLOAD", "T-UP-001").source_line, 2)


class DeterministicGeneratorTests(unittest.TestCase):
    def test_same_config_produces_byte_identical_stream(self):
        config = load_config(ROOT / "config" / "default.json")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            first = generate_events(
                config,
                events_path=tmp_path / "events-1.jsonl",
                truth_path=tmp_path / "truth-1.jsonl",
            )
            second = generate_events(
                config,
                events_path=tmp_path / "events-2.jsonl",
                truth_path=tmp_path / "truth-2.jsonl",
            )
            self.assertEqual(
                (first.events_path.read_bytes(), first.truth_path.read_bytes()),
                (second.events_path.read_bytes(), second.truth_path.read_bytes()),
            )
            events = [json.loads(line) for line in first.events_path.read_text(encoding="utf-8").splitlines()]
            request_ids = {event["request_id"] for event in events if event["type"] == "request"}
            self.assertIn("REQ-SW-UP-001-NEW", request_ids)
            self.assertIn("REQ-SW-UP-001-OLD", request_ids)
            self.assertEqual(first.seed, 20261205)


class DefaultScenarioTests(unittest.TestCase):
    def test_generated_scenario_passes_full_verification(self):
        config = load_config(ROOT / "config" / "default.json")
        manifest = load_task_manifest(ROOT / "config" / "tasks.csv")
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            generated = generate_events(
                config,
                events_path=tmp_path / "events.jsonl",
                truth_path=tmp_path / "truth.jsonl",
            )
            events = [json.loads(line) for line in generated.events_path.read_text(encoding="utf-8").splitlines()]
            result = adjudicate(
                manifest,
                events,
                observation_start=0,
                observation_end=2400,
                interval_boundary="half_open",
            )
            db_path = tmp_path / "dispatch.sqlite3"
            conn = connect_database(db_path, reset=True)
            try:
                persist_result(conn, config, manifest, result, config_path=ROOT / "config" / "default.json")
                assert_reconciled(conn)
                report = verify_database(
                    conn,
                    events,
                    manifest,
                    command="unittest",
                    truth_path=generated.truth_path,
                    mismatch_path=tmp_path / "mismatches.jsonl",
                )
                self.assertEqual(report["status"], "PASS", report["mismatches"])
                summary = {row["shard_key"]: dict(row) for row in conn.execute("SELECT * FROM summary")}
                self.assertGreaterEqual(summary["__ALL__"]["success_count"], 28)
                self.assertEqual(summary["__ALL__"]["duplicate_blocked_count"], 5)
                self.assertEqual(summary["__ALL__"]["switch_collision_blocked_count"], 3)
                self.assertEqual(summary["SHARD-UPLOAD"]["unowned_duration_seconds"], 250)
                self.assertEqual(summary["SHARD-ARCHIVE"]["unowned_duration_seconds"], 50)
                self.assertEqual(summary["SHARD-QC"]["unowned_duration_seconds"], 300)
            finally:
                conn.close()


class ManualSwitchFixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.manifest = load_task_manifest(ROOT / "fixtures" / "dual_master_tasks.csv")
        cls.events = [
            json.loads(line)
            for line in (ROOT / "fixtures" / "dual_master_events.jsonl").read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        cls.result = adjudicate(cls.manifest, cls.events, 0, 1000, "half_open")
        cls.decisions = {item["request_id"]: item for item in cls.result.decisions}

    def test_dual_master_switch_arbitration(self):
        winner = self.decisions["M-REQ-DUAL-NEW"]
        loser = self.decisions["M-REQ-DUAL-OLD"]
        self.assertEqual(winner["decision"], "ADMITTED")
        self.assertEqual(winner["exec_status"], "success")
        self.assertEqual(winner["winner_node_id"], "dual-b")
        self.assertEqual(loser["decision"], "SWITCH_LOSER_BLOCKED")
        self.assertEqual(loser["exec_status"], "blocked")
        self.assertEqual(loser["switch_window_start"], 200)
        self.assertEqual(loser["switch_window_end"], 400)
        self.assertEqual(loser["winner_request_id"], "M-REQ-DUAL-NEW")
        self.assertEqual(loser["winner_node_id"], "dual-b")

    def test_outside_window_old_master_and_duplicate(self):
        stale = self.decisions["M-REQ-DUAL-STALE"]
        duplicate = self.decisions["M-REQ-DUAL-DUP"]
        gap = self.decisions["M-REQ-DUAL-GAP"]
        self.assertEqual(stale["decision"], "OWNERSHIP_REJECTED")
        self.assertEqual(stale["decision_reason_code"], "old_primary_outside_switch_window")
        self.assertEqual(duplicate["decision"], "DUPLICATE_BLOCKED")
        self.assertEqual(duplicate["idem_check"], "duplicate")
        self.assertEqual(duplicate["first_receipt_no"], "M-RCPT-DUAL-NEW")
        self.assertEqual(duplicate["first_execution_node_id"], "dual-b")
        self.assertEqual(gap["decision_reason_code"], "lease_expired")

    def test_independent_audit_and_persistence_reconcile(self):
        audit = {row["request_id"]: row for row in audit_idempotency(self.events, self.manifest)}
        self.assertEqual(audit["M-REQ-DUAL-DUP"]["expected_idem_result"], "duplicate")
        self.assertEqual(audit["M-REQ-DUAL-DUP"]["first_receipt_no"], "M-RCPT-DUAL-NEW")
        self.assertEqual(audit["M-REQ-DUAL-OLD"]["expected_idem_result"], "new")

        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "manual.sqlite3"
            conn = connect_database(db_path, reset=True)
            try:
                persist_result(conn, load_config(ROOT / "config" / "manual_switch.json"), self.manifest, self.result)
                assert_reconciled(conn)
                report = verify_database(conn, self.events, self.manifest, command="unittest-manual")
                self.assertEqual(report["status"], "PASS", report["mismatches"])
                timeline = conn.execute(
                    "SELECT segment_start, segment_end, state, node_id FROM ownership_timeline "
                    "WHERE shard_key='SHARD-OTHER' ORDER BY segment_start"
                ).fetchall()
                self.assertEqual(len(timeline), 1)
                self.assertEqual(timeline[0]["state"], "primary")
                self.assertEqual(timeline[0]["node_id"], "other-c")
            finally:
                conn.close()

    def test_summary_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "tamper.sqlite3"
            conn = connect_database(db_path, reset=True)
            try:
                persist_result(
                    conn,
                    load_config(ROOT / "config" / "manual_switch.json"),
                    self.manifest,
                    self.result,
                )
                conn.execute("UPDATE summary SET success_count = 999 WHERE shard_key = 'SHARD-DUAL'")
                conn.commit()
                mismatches = collect_reconciliation_mismatches(conn)
                self.assertTrue(any(item["metric"] == "success_count" for item in mismatches))
                with self.assertRaises(ReconciliationError):
                    assert_reconciled(conn)
            finally:
                conn.close()


class ReverseArrivalSwitchTests(unittest.TestCase):
    def test_old_request_first_still_loses_to_current_new_primary(self):
        task = Task(
            task_id="T1", shard_key="S1", period_seconds=60, priority=10,
            idempotency_prefix="P", source_file="test", source_line=1,
        )
        manifest = TaskManifest(tasks=[task], rejections=[], source_file="test")
        events = [
            {"event_id": "U-A", "seq": 1, "time": 0, "type": "node_up", "node_id": "old-a", "priority": 100, "supports": ["S1"]},
            {"event_id": "U-B", "seq": 2, "time": 0, "type": "node_up", "node_id": "new-b", "priority": 90, "supports": ["S1"]},
            {"event_id": "L-A", "seq": 3, "time": 0, "type": "lease", "lease_id": "L-A", "action": "grant", "shard_key": "S1", "node_id": "old-a", "generation": 1, "start_time": 0, "end_time": 100},
            {"event_id": "L-B", "seq": 4, "time": 50, "type": "lease", "lease_id": "L-B", "action": "renew", "shard_key": "S1", "node_id": "new-b", "generation": 2, "start_time": 50, "end_time": 150},
            {"event_id": "R-OLD", "seq": 5, "time": 60, "type": "request", "request_id": "R-OLD", "task_id": "T1", "shard_key": "S1", "exec_seq": 1, "node_id": "old-a"},
            {"event_id": "R-NEW", "seq": 6, "time": 61, "type": "request", "request_id": "R-NEW", "task_id": "T1", "shard_key": "S1", "exec_seq": 1, "node_id": "new-b"},
            {"event_id": "RCP-NEW", "seq": 7, "time": 65, "type": "receipt", "receipt_id": "RCP-NEW", "request_id": "R-NEW", "receipt_no": "RCPT-NEW", "status": "success", "node_id": "new-b"},
        ]
        result = adjudicate(manifest, events, 0, 160, "half_open")
        decisions = {item["request_id"]: item for item in result.decisions}
        self.assertEqual(decisions["R-OLD"]["decision"], "SWITCH_LOSER_BLOCKED")
        self.assertEqual(decisions["R-OLD"]["winner_request_id"], "R-NEW")
        self.assertEqual(decisions["R-NEW"]["decision"], "ADMITTED")
        self.assertEqual(decisions["R-NEW"]["exec_status"], "success")
        self.assertEqual(len(result.idempotency_keys), 1)


class CliSmokeTests(unittest.TestCase):
    def test_cli_manual_run_and_query(self):
        with tempfile.TemporaryDirectory() as tmp:
            db_path = Path(tmp) / "cli-manual.sqlite3"
            rc = main(
                [
                    "run", "--config", str(ROOT / "config" / "manual_switch.json"),
                    "--db", str(db_path),
                ]
            )
            self.assertEqual(rc, 0)
            rc = main(
                [
                    "query", "interceptions", "--config", str(ROOT / "config" / "manual_switch.json"),
                    "--db", str(db_path), "--shard", "SHARD-DUAL",
                ]
            )
            self.assertEqual(rc, 0)
            rc = main(["check-env"])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
