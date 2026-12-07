from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from fishway_orchestrator.diagnostics import render_diagnostic_markdown
from fishway_orchestrator.generator import DEFAULT_SEED, generate_bundle, generate_sample
from fishway_orchestrator.ledger import empty_ledger, query_ledger
from fishway_orchestrator.lineage import build_lineage
from fishway_orchestrator.notifications import compute_notifications
from fishway_orchestrator.reconcile import build_reconciliation
from fishway_orchestrator.subscriptions import derive_subscriptions
from fishway_orchestrator.tombstones import apply_ledger, build_tombstone_report
from fishway_orchestrator.engine import run_pipeline


def run_notification_case(version_events, withdrawal_events, read_version, now=60):
    sample = {
        "evaluation_logical_time": now,
        "policy": {"tombstone_window_ticks": 40},
        "sections": [{"section_id": "S1", "name": "测试断面"}],
        "configs": [{"config_id": "C1", "section_id": "S1", "key": "k", "display_name": "测试项"}],
        "terminals": [
            {"terminal_id": "T1", "section_id": "S1", "name": "终端", "read_versions": {"C1": read_version}}
        ],
        "version_events": version_events,
        "withdrawal_events": withdrawal_events,
        "subscription_events": [
            {"event_id": "SUB1", "kind": "subscribe", "terminal_id": "T1", "config_id": "C1",
             "logical_time": 1, "expires_at": 100}
        ],
        "delivery_records": [],
        "terminal_snapshots": [],
    }
    lineage = build_lineage(sample, now)
    subscriptions = derive_subscriptions(sample, now)
    notifications = compute_notifications(sample, lineage, subscriptions)
    return sample, lineage, notifications


class LineageParserTests(unittest.TestCase):
    def test_three_rejection_codes_continue_processing(self):
        sample = {
            "evaluation_logical_time": 100,
            "version_events": [
                {"event_id": "V1", "kind": "version_submit", "config_id": "C1", "version": 1,
                 "logical_time": 10, "parent_version": None, "value": {"v": 1}},
                {"event_id": "V1DUP", "kind": "version_submit", "config_id": "C1", "version": 1,
                 "logical_time": 11, "parent_version": None, "value": {"v": 1}},
                {"event_id": "VPARENT", "kind": "version_submit", "config_id": "C1", "version": 2,
                 "logical_time": 12, "parent_version": 99, "value": {}},
                {"event_id": "VTIME", "kind": "version_submit", "config_id": "C1", "version": 3,
                 "logical_time": 5, "parent_version": 1, "value": {}},
                {"event_id": "VOK", "kind": "version_submit", "config_id": "C1", "version": 4,
                 "logical_time": 20, "parent_version": 1, "value": {"v": 4}},
            ],
        }
        report = build_lineage(sample)
        lineage = report["configs"]["C1"]
        self.assertEqual([node["version"] for node in lineage["accepted_versions"]], [1, 4])
        codes = {(item["event_id"], item["code"]) for item in report["rejections"]}
        self.assertIn(("V1DUP", "DUPLICATE_VERSION"), codes)
        self.assertIn(("VPARENT", "PARENT_UNRESOLVABLE"), codes)
        self.assertIn(("VTIME", "LOGICAL_TIME_REGRESSION"), codes)
        self.assertEqual(lineage["current_version"], 4)
        self.assertEqual(lineage["inheritance_chain"], [1, 4])


class NotificationAdjudicationTests(unittest.TestCase):
    def test_withdraw_then_recover_latest_submission_wins(self):
        versions = [
            {"event_id": "V1", "kind": "version_submit", "config_id": "C1", "version": 1,
             "logical_time": 10, "parent_version": None, "value": {}},
            {"event_id": "V2", "kind": "version_submit", "config_id": "C1", "version": 2,
             "logical_time": 50, "parent_version": 1, "value": {}},
        ]
        withdrawals = [
            {"event_id": "W1", "kind": "withdraw", "config_id": "C1", "logical_time": 30,
             "target_version": 1, "reason": "测试撤回"}
        ]
        _, _, report = run_notification_case(versions, withdrawals, read_version=1)
        self.assertEqual(report["summary"]["notification_count"], 1)
        notification = report["notifications"][0]
        self.assertEqual(notification["kind"], "modify")
        self.assertEqual(notification["to_version"], 2)
        self.assertEqual(notification["decision_event_id"], "V2")
        self.assertEqual(notification["decision_basis_code"], "WITHDRAW_THEN_RESUBMIT_WINS")
        self.assertIn("逻辑时刻", notification["decision_basis"])

    def test_resubmit_then_withdraw_latest_withdrawal_wins(self):
        versions = [
            {"event_id": "V1", "kind": "version_submit", "config_id": "C1", "version": 1,
             "logical_time": 10, "parent_version": None, "value": {}},
            {"event_id": "V2", "kind": "version_submit", "config_id": "C1", "version": 2,
             "logical_time": 20, "parent_version": 1, "value": {}},
        ]
        withdrawals = [
            {"event_id": "W1", "kind": "withdraw", "config_id": "C1", "logical_time": 40,
             "target_version": 2, "reason": "测试撤回"}
        ]
        _, _, report = run_notification_case(versions, withdrawals, read_version=1)
        notification = report["notifications"][0]
        self.assertEqual(notification["kind"], "withdraw")
        self.assertIsNone(notification["to_version"])
        self.assertEqual(notification["decision_event_id"], "W1")
        self.assertEqual(notification["decision_basis_code"], "WITHDRAW_AFTER_RESUBMIT_WINS")


class TombstoneBranchTests(unittest.TestCase):
    def _sample(self):
        return {
            "evaluation_logical_time": 100,
            "policy": {"tombstone_window_ticks": 40},
            "sections": [{"section_id": "S1", "name": "测试断面"}],
            "configs": [
                {"config_id": "PROT", "section_id": "S1", "key": "prot", "display_name": "保护项"},
                {"config_id": "CLEAN", "section_id": "S1", "key": "clean", "display_name": "清理项"},
                {"config_id": "DELAY", "section_id": "S1", "key": "delay", "display_name": "延迟项"},
            ],
            "terminals": [
                {"terminal_id": "TPROT", "section_id": "S1", "read_versions": {"PROT": 1}},
                {"terminal_id": "TCLEAN", "section_id": "S1", "read_versions": {}},
                {"terminal_id": "TDELAY", "section_id": "S1", "read_versions": {"DELAY": 1}},
            ],
            "version_events": [
                {"event_id": "VP1", "kind": "version_submit", "config_id": "PROT", "version": 1,
                 "logical_time": 10, "parent_version": None, "value": {}},
                {"event_id": "VC1", "kind": "version_submit", "config_id": "CLEAN", "version": 1,
                 "logical_time": 10, "parent_version": None, "value": {}},
                {"event_id": "VD1", "kind": "version_submit", "config_id": "DELAY", "version": 1,
                 "logical_time": 10, "parent_version": None, "value": {}},
            ],
            "withdrawal_events": [
                {"event_id": "WP", "kind": "withdraw", "config_id": "PROT", "logical_time": 20, "target_version": 1},
                {"event_id": "WC", "kind": "withdraw", "config_id": "CLEAN", "logical_time": 10, "target_version": 1},
                {"event_id": "WD", "kind": "withdraw", "config_id": "DELAY", "logical_time": 20, "target_version": 1},
            ],
            "subscription_events": [
                {"event_id": "SUBP", "kind": "subscribe", "terminal_id": "TPROT", "config_id": "PROT",
                 "logical_time": 1, "expires_at": 200},
                {"event_id": "SUBC", "kind": "subscribe", "terminal_id": "TCLEAN", "config_id": "CLEAN",
                 "logical_time": 1, "expires_at": 200},
                {"event_id": "SUBD", "kind": "subscribe", "terminal_id": "TDELAY", "config_id": "DELAY",
                 "logical_time": 1, "expires_at": 50},
            ],
            "delivery_records": [],
            "terminal_snapshots": [],
        }

    def test_protected_cleanable_delayed_and_idempotent_ledger(self):
        sample = self._sample()
        lineage = build_lineage(sample, 100)
        subscriptions = derive_subscriptions(sample, 100)
        report = build_tombstone_report(sample, lineage, subscriptions)
        by_id = {item["tombstone_id"]: item for item in report["tombstones"]}

        protected = by_id["TMB:PROT:WP"]
        cleanable = by_id["TMB:CLEAN:WC"]
        delayed = by_id["TMB:DELAY:WD"]
        self.assertEqual(protected["status"], "protected")
        self.assertEqual(protected["live_ref_count"], 1)
        self.assertEqual(protected["protection_reasons"][0]["terminal_id"], "TPROT")
        self.assertEqual(cleanable["status"], "cleanable")
        self.assertEqual(cleanable["live_ref_count"], 0)
        self.assertTrue(cleanable["window_elapsed"])
        self.assertEqual(delayed["status"], "delayed")
        self.assertEqual(delayed["decision_code"], "ALTERNATIVE_CONFIG_MISSING")
        self.assertEqual(delayed["delay_reasons"][0]["terminal_id"], "TDELAY")

        ledger = empty_ledger()
        apply_ledger(ledger, report, reused_existing_ledger=False)
        self.assertEqual(by_id["TMB:CLEAN:WC"]["status"], "cleaned")
        self.assertEqual(len(ledger["cleanup_records"]), 1)
        self.assertEqual(ledger["cleanup_records"][0]["cleaned_at_logical_time"], 100)

        second_report = build_tombstone_report(sample, lineage, subscriptions)
        apply_ledger(ledger, second_report, reused_existing_ledger=True)
        self.assertEqual(len(ledger["cleanup_records"]), 1)
        clean_again = next(item for item in second_report["tombstones"] if item["tombstone_id"] == "TMB:CLEAN:WC")
        self.assertTrue(clean_again["rerun_skipped_cleanup"])


class GeneratedEndToEndTests(unittest.TestCase):
    def test_fixed_seed_reproducible(self):
        self.assertEqual(generate_sample(DEFAULT_SEED), generate_sample(DEFAULT_SEED))
        sample, truth = generate_bundle(DEFAULT_SEED)
        self.assertEqual(sample["generator"]["seed"], DEFAULT_SEED)
        self.assertIn("expected_notifications", truth)

    def test_full_truth_verification_restart_and_diagnostic(self):
        sample, truth = generate_bundle(DEFAULT_SEED)
        with tempfile.TemporaryDirectory() as temporary:
            state_path = str(Path(temporary) / "ledger.json")
            first = run_pipeline(sample, truth, state_path=state_path)
            self.assertTrue(first["verification"]["passed"], msg=self._failed_checks(first))
            self.assertEqual(first["verification"]["check_failed"], 0)

            second = run_pipeline(sample, truth, state_path=state_path)
            self.assertTrue(second["verification"]["passed"])
            self.assertEqual(second["tombstones"]["summary"]["newly_cleaned_count"], 0)
            self.assertEqual(len(second["ledger"]["cleanup_records"]), 2)

            query = query_ledger(second["ledger"], terminal_id="T-S02-C")
            w201 = next(item for item in query["tombstones"] if item["tombstone_id"] == "TMB:S02.sampling_rate:W201")
            self.assertEqual(w201["cleanup_record"]["cleaned_at_logical_time"], 180)
            self.assertEqual(
                w201["cleanup_record"]["residual_references"][0]["alternative"]["event_id"], "V203"
            )

            markdown_s01 = render_diagnostic_markdown(second["diagnostic"], section_id="S01")
            self.assertIn("T-S01-A", markdown_s01)
            self.assertIn("通知遗漏或未达", markdown_s01)
            self.assertIn("READ_VERSION_ADAPTATION_FAILED", markdown_s01)
            markdown_all = render_diagnostic_markdown(second["diagnostic"])
            self.assertNotIn("vNone", markdown_all)
            self.assertIn("∅（无读版本） → v2", markdown_all)

            reconciliation = build_reconciliation(
                sample, second["lineage"], second["notifications"], second["subscriptions"]
            )
            attribution = {
                (item["terminal_id"], item["config_id"]): item["attribution"]
                for item in reconciliation["inconsistent_items"]
            }
            self.assertEqual(attribution[("T-S06-A", "S06.trigger_threshold")], "VERSION_SUBMISSION_MISSING")
            self.assertEqual(attribution[("T-S01-C", "S01.trigger_threshold")], "READ_VERSION_ADAPTATION_FAILED")

    @staticmethod
    def _failed_checks(bundle):
        verification = bundle.get("verification") or {}
        return "\n".join(
            f"{check['name']}: {check['message']} expected={check['expected']} actual={check['actual']}"
            for check in verification.get("checks", []) if not check["passed"]
        )


if __name__ == "__main__":
    unittest.main()
