#!/usr/bin/env python3
import json
import pathlib
import sqlite3
import subprocess
import sys
import tempfile
import unittest


ROOT = pathlib.Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "dlq_replay.py"
SAMPLES = ROOT / "samples"
RULES = SAMPLES / "replay_rules.json"


def batch_snapshot(report):
    return {
        batch["batch_id"]: {
            "status": batch["status"],
            "revision": batch["revision"],
            "items": [
                (
                    item["item_id"],
                    item["ledger_id"],
                    item["message_key"],
                    item["partition"],
                    item["event_time"],
                    item["item_state"],
                    item["item_revision"],
                    item["latest_evidence_id"],
                )
                for item in batch["approval_order"]
            ],
        }
        for batch in report["batches"]
    }


class DeadLetterReplayIntegrationTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.base = pathlib.Path(self.temp.name)
        self.db = self.base / "replay.sqlite3"

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *arguments, expected=0):
        command = [
            sys.executable,
            str(SCRIPT),
            "--db",
            str(self.db),
            "--samples",
            str(SAMPLES),
            "--rules",
            str(RULES),
            *arguments,
        ]
        completed = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(
            completed.returncode,
            expected,
            msg=f"stdout={completed.stdout}\nstderr={completed.stderr}",
        )
        self.assertEqual(completed.stderr, "")
        try:
            report = json.loads(completed.stdout)
        except json.JSONDecodeError as exc:
            self.fail(f"CLI 输出不是 JSON: {exc}\n{completed.stdout}")
        return report

    def test_end_to_end_incremental_workflow(self):
        initial = self.run_cli("plan", "--at", "2026-05-01T09:00:00Z")
        self.assertTrue(initial["ok"])
        summary = initial["ledger_summary"]
        self.assertEqual(summary["by_failure_type"]["temporary"], 9)
        self.assertEqual(summary["by_failure_type"]["format"], 5)
        self.assertEqual(summary["by_failure_type"]["business_rejected"], 2)
        self.assertGreaterEqual(summary["poison_evidence_count"], 4)

        entries = {(row["message_key"], row["failure_type"]): row for row in summary["entries"]}
        gas_entry = entries[("gas-001", "temporary")]
        gas_ledger_id = gas_entry["ledger_id"]
        self.assertEqual(gas_entry["evidence_count"], 4)
        self.assertEqual(gas_entry["dedup_incident_count"], 2)
        self.assertEqual(
            gas_entry["failure_codes"],
            ["BROKER_UNAVAILABLE", "CONSUMER_TIMEOUT"],
        )
        self.assertEqual(entries[("schema-001", "format")]["ledger_status"], "correction_required")
        self.assertEqual(
            entries[("policy-001", "business_rejected")]["ledger_status"],
            "business_blocked",
        )

        self.assertEqual(
            [batch["batch_id"] for batch in initial["batches"]],
            ["B-0001", "B-0002", "B-0003"],
        )
        critical = initial["batches"][0]
        self.assertEqual(critical["severity"], "critical")
        self.assertEqual(critical["parallel_partitions"], ["0", "1"])
        critical_order = [
            (item["position"], item["message_key"], item["partition"], item["event_time"])
            for item in critical["approval_order"]
        ]
        self.assertEqual(
            critical_order,
            [
                (1, "gas-002", "0", "2026-05-01T07:59:30.000000Z"),
                (2, "gas-001", "0", "2026-05-01T08:00:00.000000Z"),
                (3, "gas-tie-b", "1", "2026-05-01T08:01:00.000000Z"),
                (4, "gas-tie-a", "1", "2026-05-01T08:01:00.000000Z"),
                (5, "gas-001", "0", "2026-05-01T08:10:00.000000Z"),
            ],
        )
        gas_items = [
            item for item in critical["approval_order"] if item["message_key"] == "gas-001"
        ]
        self.assertEqual(len(gas_items[0]["dedup_reference_chain"]), 3)
        self.assertEqual(gas_items[0]["latest_evidence_id"], "failure:F1003")
        self.assertEqual(len(gas_items[1]["dedup_reference_chain"]), 1)
        self.assertEqual(gas_items[1]["latest_evidence_id"], "failure:F1004")
        self.assertTrue(
            all(
                reference["is_latest"] == (index == 2)
                for index, reference in enumerate(gas_items[0]["dedup_reference_chain"])
            )
        )

        high = initial["batches"][1]
        policy_item = next(
            item for item in high["approval_order"] if item["message_key"] == "policy-002"
        )
        self.assertEqual(policy_item["reason_category"], "business_rejected")
        self.assertTrue(policy_item["business_rejection_basis"])
        retry_item = next(
            item for item in high["approval_order"] if item["message_key"] == "retry-001"
        )
        self.assertIn("重试次数 9 超过上限 5", retry_item["reason"])
        correction_keys = {
            item["message_key"]
            for item in summary["correction_list"]
        }
        self.assertIn("schema-001", correction_keys)
        self.assertIn("poison-sample-001", correction_keys)

        before_no_change = batch_snapshot(initial)
        no_change = self.run_cli("plan", "--at", "2026-05-01T09:01:00Z")
        self.assertEqual(no_change["processed"]["affected_message_keys"], [])
        self.assertEqual(batch_snapshot(no_change), before_no_change)

        approved = self.run_cli(
            "approve",
            "--batch",
            "B-0003",
            "--actor",
            "dispatcher-01",
            "--reason",
            "水位告警审批通过",
            "--at",
            "2026-05-01T09:02:00Z",
        )
        self.assertEqual(approved["approval_conclusion"]["status"], "approved")
        persisted = self.run_cli("status")
        medium = next(batch for batch in persisted["batches"] if batch["batch_id"] == "B-0003")
        self.assertEqual(medium["status"], "approved")
        self.assertEqual(medium["decision"]["decided_by"], "dispatcher-01")

        before_supplement = batch_snapshot(persisted)
        supplemented = self.run_cli(
            "supplement",
            "--message-key",
            "gas-001",
            "--evidence",
            str(SAMPLES / "supplement_gas_001.jsonl"),
            "--reason",
            "补齐第三次消费失败证据",
            "--at",
            "2026-05-01T09:03:00Z",
        )
        self.assertTrue(supplemented["ok"])
        after_supplement = batch_snapshot(supplemented)
        self.assertEqual(
            after_supplement["B-0001"]["revision"],
            before_supplement["B-0001"]["revision"] + 1,
        )
        self.assertEqual(after_supplement["B-0002"], before_supplement["B-0002"])
        self.assertEqual(after_supplement["B-0003"], before_supplement["B-0003"])
        first_gas = next(
            item
            for item in supplemented["batches"][0]["approval_order"]
            if item["message_key"] == "gas-001" and item["position"] == 2
        )
        self.assertEqual(first_gas["latest_evidence_id"], "supplement:SUP-GAS-001")
        self.assertEqual(len(first_gas["dedup_reference_chain"]), 4)
        self.assertEqual(first_gas["ledger_id"], gas_ledger_id)

        before_reject = batch_snapshot(supplemented)
        tie_b_item = next(
            item
            for item in supplemented["batches"][0]["approval_order"]
            if item["message_key"] == "gas-tie-b"
        )
        rejected = self.run_cli(
            "reject",
            "--item",
            tie_b_item["item_id"],
            "--reason",
            "分区载荷与现场设备不匹配",
            "--actor",
            "safety-reviewer",
            "--at",
            "2026-05-01T09:04:00Z",
        )
        self.assertTrue(rejected["ok"])
        after_reject = batch_snapshot(rejected)
        self.assertEqual(
            after_reject["B-0001"]["revision"],
            before_reject["B-0001"]["revision"] + 1,
        )
        self.assertEqual(after_reject["B-0002"], before_reject["B-0002"])
        self.assertEqual(after_reject["B-0003"], before_reject["B-0003"])
        tie_b_entry = next(
            row
            for row in rejected["ledger_summary"]["entries"]
            if row["message_key"] == "gas-tie-b"
        )
        self.assertEqual(tie_b_entry["ledger_status"], "rejected")

        before_correction = batch_snapshot(rejected)
        corrected = self.run_cli(
            "correct",
            "--message-key",
            "schema-001",
            "--evidence",
            str(SAMPLES / "correction_schema_001.jsonl"),
            "--reason",
            "人工修正载荷后重新投递",
            "--at",
            "2026-05-01T09:05:00Z",
        )
        self.assertTrue(corrected["ok"])
        after_correction = batch_snapshot(corrected)
        self.assertEqual(
            after_correction["B-0001"]["revision"],
            before_correction["B-0001"]["revision"] + 1,
        )
        self.assertEqual(after_correction["B-0002"], before_correction["B-0002"])
        self.assertEqual(after_correction["B-0003"], before_correction["B-0003"])
        schema_entries = [
            row
            for row in corrected["ledger_summary"]["entries"]
            if row["message_key"] == "schema-001"
        ]
        self.assertEqual(
            {(row["failure_type"], row["ledger_status"]) for row in schema_entries},
            {
                ("format", "correction_required"),
                ("temporary", "candidate_pending"),
            },
        )
        schema_item = next(
            item
            for item in corrected["batches"][0]["approval_order"]
            if item["message_key"] == "schema-001"
        )
        self.assertEqual(schema_item["latest_evidence_id"], "correction:COR-SCHEMA-001")

        before_batch_reject = batch_snapshot(corrected)
        batch_rejected = self.run_cli(
            "reject",
            "--batch",
            "B-0001",
            "--reason",
            "瓦斯批次证据链需重新核对",
            "--actor",
            "shift-supervisor",
            "--at",
            "2026-05-01T09:06:00Z",
        )
        self.assertEqual(batch_rejected["ok"], True)
        critical_rejected = next(
            batch for batch in batch_rejected["batches"] if batch["batch_id"] == "B-0001"
        )
        self.assertEqual(critical_rejected["status"], "rejected")
        self.assertTrue(
            all(item["item_state"] == "rejected" for item in critical_rejected["approval_order"])
        )
        for batch_id in ("B-0002", "B-0003"):
            self.assertEqual(
                batch_snapshot(batch_rejected)[batch_id],
                before_batch_reject[batch_id],
            )
        stabilized = self.run_cli("plan", "--at", "2026-05-01T09:07:00Z")
        self.assertEqual(stabilized["processed"]["affected_message_keys"], [])
        self.assertEqual(batch_snapshot(stabilized), batch_snapshot(batch_rejected))
        self.assertEqual(
            next(
                batch for batch in stabilized["batches"] if batch["batch_id"] == "B-0003"
            )["status"],
            "approved",
        )

        with sqlite3.connect(self.db) as conn:
            actions = {
                row[0]
                for row in conn.execute("SELECT DISTINCT action FROM audit_log")
            }
            batch_status = conn.execute(
                "SELECT status FROM batches WHERE id = 3"
            ).fetchone()[0]
        self.assertTrue(
            {
                "classify",
                "collect",
                "deduplicate",
                "approval_sort",
                "approve",
                "reject_item",
                "supplement",
                "correction",
                "reject",
            }.issubset(actions)
        )
        self.assertEqual(batch_status, "approved")

    def test_poison_manual_evidence_is_reported_without_crash(self):
        self.run_cli("plan")
        poison_file = self.base / "poison_supplement.jsonl"
        poison_file.write_text(
            '{"message_key":"gas-002","partition":0,\n',
            encoding="utf-8",
        )
        report = self.run_cli(
            "supplement",
            "--message-key",
            "gas-002",
            "--evidence",
            str(poison_file),
        )
        self.assertTrue(report["ok"])
        rejected = report["evidence_operation"]["rejected_with_readable_reason"]
        self.assertEqual(len(rejected), 1)
        self.assertIn("JSON 解析失败", rejected[0]["business_rejection_reason"])

    def test_malformed_rules_are_json_business_errors(self):
        bad_rules = self.base / "bad_rules.json"
        bad_rules.write_text('{"business_time_window_seconds": 300,', encoding="utf-8")
        command = [
            sys.executable,
            str(SCRIPT),
            "--db",
            str(self.db),
            "--samples",
            str(SAMPLES),
            "--rules",
            str(bad_rules),
            "plan",
        ]
        completed = subprocess.run(command, capture_output=True, text=True)
        self.assertEqual(completed.returncode, 2)
        self.assertEqual(completed.stderr, "")
        report = json.loads(completed.stdout)
        self.assertFalse(report["ok"])
        self.assertEqual(report["error_type"], "business_rejection")
        self.assertIn("解析失败", report["error"])


if __name__ == "__main__":
    unittest.main()
