from __future__ import annotations

import copy
import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from quota_kernel.cli import _verify, run_replay
from quota_kernel.comparison import first_record_difference
from quota_kernel.engine import ReplayEngine
from quota_kernel.generator import build_sample_scenario, build_truth
from quota_kernel.incremental import run_incremental_adjustment
from quota_kernel.model import InputError, load_scenario


def scenario(
    *,
    tenants: list[dict[str, Any]],
    groups: list[dict[str, Any]],
    events: list[dict[str, Any]],
    cycles: list[dict[str, Any]] | None = None,
    max_lease: int = 50,
    scenario_id: str = "unit-test",
) -> dict[str, Any]:
    return {
        "schema_version": 1,
        "scenario_id": scenario_id,
        "max_lease": max_lease,
        "cycles": cycles
        or [
            {"cycle_id": "C1", "start_at": 0, "end_at": 100},
            {"cycle_id": "C2", "start_at": 100, "end_at": 200},
        ],
        "tenants": tenants,
        "device_groups": groups,
        "events": events,
    }


def tenant(
    tenant_id: str,
    base: int,
    borrow_limit: int,
    guarantee: int,
) -> dict[str, Any]:
    return {
        "tenant_id": tenant_id,
        "base_quota": base,
        "borrow_limit": borrow_limit,
        "guarantee_min": guarantee,
    }


def group(
    group_id: str,
    tenant_id: str,
    units_per_message: int = 1,
    capacity: int = 10000,
) -> dict[str, Any]:
    return {
        "group_id": group_id,
        "tenant_id": tenant_id,
        "channel_id": f"channel-{group_id}",
        "channel_capacity": capacity,
        "unit": {"name": "u", "units_per_message": units_per_message},
    }


def report(
    seq: int,
    at: int,
    group_id: str,
    messages: int,
    cycle_id: str = "C1",
) -> dict[str, Any]:
    return {
        "seq": seq,
        "at": at,
        "type": "report",
        "cycle_id": cycle_id,
        "group_id": group_id,
        "messages": messages,
    }


def borrow_apply(
    seq: int,
    at: int,
    lender: str,
    borrower: str,
    amount: int,
    start_at: int,
    end_at: int,
    *,
    priority: int = 0,
    loan_id: str | None = None,
    cycle_id: str = "C1",
) -> dict[str, Any]:
    application_id = f"APP-{seq}"
    return {
        "seq": seq,
        "at": at,
        "type": "borrow_apply",
        "cycle_id": cycle_id,
        "application_id": application_id,
        "loan_id": loan_id or f"LOAN-{seq}",
        "lender_id": lender,
        "borrower_id": borrower,
        "amount": amount,
        "guarantee_return": amount,
        "priority": priority,
        "start_at": start_at,
        "end_at": end_at,
    }


class QuotaKernelTests(unittest.TestCase):
    def replay(self, raw: dict[str, Any]) -> dict[str, Any]:
        return ReplayEngine(load_scenario(raw)).run()

    def test_same_timestamp_uses_input_order(self) -> None:
        base = scenario(
            tenants=[
                tenant("L", 100, 0, 0),
                tenant("B", 0, 100, 0),
            ],
            groups=[group("gl", "L", 2)],
            events=[
                borrow_apply(1, 10, "L", "B", 80, 10, 50),
                report(2, 10, "gl", 15),
            ],
        )
        result = self.replay(base)
        self.assertEqual(len(result["borrow_grants"]), 1)
        account = next(
            item
            for item in result["accounts"]
            if item["cycle_id"] == "C1" and item["tenant_id"] == "L"
        )
        self.assertEqual(account["reported_units"], 30)
        self.assertEqual(account["admitted_usage_units"], 20)
        self.assertEqual(account["suppressed_units"], 10)

        reversed_order = copy.deepcopy(base)
        reversed_order["events"] = list(reversed(reversed_order["events"]))
        reversed_result = self.replay(reversed_order)
        self.assertEqual(len(reversed_result["borrow_grants"]), 0)
        self.assertEqual(
            reversed_result["borrow_rejections"][0]["reason_code"],
            "lender_lendable_exhausted",
        )

    def test_unit_conversion_and_cycle_isolation(self) -> None:
        raw = scenario(
            tenants=[tenant("A", 100, 10, 0)],
            groups=[group("ga", "A", units_per_message=3)],
            events=[
                report(1, 95, "ga", 2, "C1"),
                report(2, 100, "ga", 4, "C2"),
            ],
        )
        result = self.replay(raw)
        c1 = result["usage_ledger"][0]
        c2 = result["usage_ledger"][1]
        self.assertEqual(c1["reported_units"], 6)
        self.assertEqual(c2["reported_units"], 12)
        self.assertEqual(c1["report_event_count"], 1)
        self.assertEqual(c2["report_event_count"], 1)
        self.assertEqual(result["channel_usage"][0]["unit_name"], "u")
        self.assertEqual(result["channel_usage"][0]["units_per_message"], 3)

    def test_lendable_constraints_and_binding_reason(self) -> None:
        unavailable = scenario(
            tenants=[
                tenant("L", 100, 0, 20),
            ],
            groups=[group("gl", "L")],
            events=[
                report(1, 10, "gl", 20),
                report(2, 20, "gl", 60),
            ],
        )
        unavailable_result = self.replay(unavailable)
        final = next(
            item
            for item in unavailable_result["lendable_upper"]
            if item["cycle_id"] == "C1" and item["tenant_id"] == "L"
        )
        self.assertEqual(final["used_quota_units"], 80)
        self.assertEqual(final["lendable_upper_units"], 0)
        self.assertEqual(final["binding_constraint"], "guarantee_min")

        with_lent = scenario(
            tenants=[
                tenant("L", 100, 0, 20),
                tenant("B", 0, 100, 0),
            ],
            groups=[group("gl", "L")],
            events=[
                report(1, 10, "gl", 20),
                borrow_apply(2, 20, "L", "B", 60, 20, 50),
            ],
        )
        with_lent_result = self.replay(with_lent)
        after_application = next(
            item
            for item in with_lent_result["lendable_history"]
            if item["tenant_id"] == "L"
            and item["event_seq"] == 2
            and item["phase"] == "after_event"
        )
        self.assertEqual(after_application["unrecovered_lent_units"], 60)
        self.assertEqual(
            after_application["binding_constraint"],
            "unrecovered_lent",
        )

    def test_term_and_borrower_limit_are_rejected_without_truncation(self) -> None:
        invalid_guarantee = borrow_apply(3, 30, "L", "B", 30, 30, 50)
        invalid_guarantee["guarantee_return"] = 31
        raw = scenario(
            tenants=[
                tenant("L", 200, 0, 0),
                tenant("B", 0, 40, 0),
            ],
            groups=[group("gl", "L")],
            events=[
                borrow_apply(1, 10, "L", "B", 50, 10, 30),
                borrow_apply(2, 20, "L", "B", 30, 20, 90),
                invalid_guarantee,
            ],
        )
        result = self.replay(raw)
        self.assertEqual(result["borrow_grants"], [])
        rejections = {
            item["application_id"]: item for item in result["borrow_rejections"]
        }
        self.assertEqual(
            rejections["APP-1"]["reason_code"],
            "borrower_borrow_limit_exceeded",
        )
        self.assertEqual(rejections["APP-1"]["amount_units"], 50)
        self.assertEqual(
            rejections["APP-2"]["reason_code"],
            "lease_term_exceeds_max",
        )
        self.assertEqual(rejections["APP-2"]["amount_units"], 30)
        self.assertEqual(
            rejections["APP-3"]["reason_code"],
            "invalid_guarantee_return",
        )
        self.assertEqual(rejections["APP-3"]["amount_units"], 30)

    def test_recovery_priority_partial_preserves_terms_and_handles_suppression(
        self,
    ) -> None:
        raw = scenario(
            tenants=[
                tenant("L", 200, 0, 20),
                tenant("B1", 50, 100, 0),
                tenant("B2", 50, 100, 0),
            ],
            groups=[
                group("gl", "L"),
                group("gb1", "B1"),
                group("gb2", "B2"),
            ],
            events=[
                borrow_apply(
                    1,
                    10,
                    "L",
                    "B1",
                    50,
                    10,
                    30,
                    priority=5,
                    loan_id="LOAN-B1",
                ),
                borrow_apply(
                    2,
                    15,
                    "L",
                    "B2",
                    60,
                    15,
                    60,
                    priority=1,
                    loan_id="LOAN-B2",
                ),
                report(3, 20, "gb1", 60),
                report(4, 25, "gb2", 80),
                report(5, 40, "gl", 80),
            ],
        )
        result = self.replay(raw)
        burst = [
            item
            for item in result["recoveries"]
            if item["event_seq"] == 5
        ]
        self.assertEqual(len(burst), 1)
        self.assertEqual(burst[0]["loan_id"], "LOAN-B1")
        self.assertTrue(burst[0]["was_expired"])
        self.assertEqual(burst[0]["amount_units"], 10)
        self.assertEqual(burst[0]["remaining_after_units"], 40)
        self.assertEqual(burst[0]["guarantee_return_units"], 50)
        self.assertEqual(burst[0]["lease_end_at_after"], 30)
        self.assertEqual(burst[0]["lender_available_after_units"], 20)
        self.assertTrue(
            next(
                check
                for check in result["guarantee_checks"]
                if check["event_seq"] == 5
            )["ok"]
        )

        settlement = [
            item
            for item in result["recoveries"]
            if item["event_seq"] == "AUTO-SETTLE-C1"
        ]
        self.assertEqual([item["loan_id"] for item in settlement], ["LOAN-B2", "LOAN-B1"])
        b1 = next(
            item
            for item in result["accounts"]
            if item["cycle_id"] == "C1" and item["tenant_id"] == "B1"
        )
        b2 = next(
            item
            for item in result["accounts"]
            if item["cycle_id"] == "C1" and item["tenant_id"] == "B2"
        )
        self.assertEqual((b1["reported_units"], b1["admitted_usage_units"]), (60, 50))
        self.assertEqual(b1["suppressed_units"], 10)
        self.assertEqual((b2["reported_units"], b2["admitted_usage_units"]), (80, 50))
        self.assertEqual(b2["suppressed_units"], 30)
        self.assertTrue(result["conservation"]["balanced"])

    def test_recovery_walks_expired_then_unexpired_in_priority_order(self) -> None:
        raw = scenario(
            tenants=[
                tenant("L", 300, 0, 70),
                tenant("B1", 50, 100, 0),
                tenant("B2", 50, 100, 0),
            ],
            groups=[group("gl", "L")],
            events=[
                borrow_apply(
                    1,
                    10,
                    "L",
                    "B1",
                    50,
                    10,
                    30,
                    priority=9,
                    loan_id="LOAN-EXPIRED",
                ),
                borrow_apply(
                    2,
                    15,
                    "L",
                    "B2",
                    60,
                    15,
                    60,
                    priority=1,
                    loan_id="LOAN-UNEXPIRED",
                ),
                report(3, 40, "gl", 190),
            ],
        )
        result = self.replay(raw)
        burst = [
            recovery
            for recovery in result["recoveries"]
            if recovery["event_seq"] == 3
        ]
        self.assertEqual(
            [item["loan_id"] for item in burst],
            ["LOAN-EXPIRED", "LOAN-UNEXPIRED"],
        )
        self.assertEqual([item["amount_units"] for item in burst], [50, 20])
        self.assertTrue(burst[0]["was_expired"])
        self.assertFalse(burst[1]["was_expired"])
        self.assertEqual(burst[1]["remaining_after_units"], 40)
        self.assertEqual(burst[1]["guarantee_return_units"], 60)
        self.assertEqual(burst[1]["lease_end_at_after"], 60)
        self.assertEqual(burst[1]["remaining_lease_units_at_recovery"], 20)
        check = next(
            item
            for item in result["guarantee_checks"]
            if item["event_seq"] == 3
        )
        self.assertEqual(check["available_after_units"], 70)
        self.assertTrue(check["ok"])

    def test_lender_floor_is_kept_when_loans_are_insufficient(self) -> None:
        raw = scenario(
            tenants=[
                tenant("L", 100, 0, 50),
                tenant("B", 50, 30, 0),
            ],
            groups=[group("gl", "L")],
            events=[
                borrow_apply(1, 10, "L", "B", 20, 10, 50),
                report(2, 20, "gl", 100),
            ],
        )
        result = self.replay(raw)
        lender = next(
            account
            for account in result["accounts"]
            if account["cycle_id"] == "C1"
            and account["tenant_id"] == "L"
        )
        self.assertEqual(lender["reported_units"], 100)
        self.assertEqual(lender["admitted_usage_units"], 50)
        self.assertEqual(lender["suppressed_units"], 50)
        self.assertEqual(lender["available_quota_units"], 50)
        self.assertTrue(lender["guarantee_floor_ok"])
        check = next(
            item
            for item in result["guarantee_checks"]
            if item["event_seq"] == 2
        )
        self.assertEqual(check["available_after_units"], 50)
        self.assertTrue(check["ok"])

    def test_explicit_recovery_event_is_replayed(self) -> None:
        raw = scenario(
            tenants=[
                tenant("L", 200, 0, 20),
                tenant("B", 50, 100, 0),
            ],
            groups=[group("gl", "L")],
            events=[
                borrow_apply(1, 10, "L", "B", 100, 10, 60),
                {
                    "seq": 2,
                    "at": 20,
                    "type": "recovery",
                    "cycle_id": "C1",
                    "lender_id": "L",
                    "reason": "operator_recovery",
                    "amount": 30,
                },
            ],
        )
        result = self.replay(raw)
        explicit = next(
            item
            for item in result["recoveries"]
            if item["event_seq"] == 2
        )
        self.assertEqual(explicit["loan_id"], "LOAN-1")
        self.assertEqual(explicit["amount_units"], 30)
        self.assertEqual(explicit["remaining_after_units"], 70)
        self.assertFalse(explicit["was_expired"])
        self.assertEqual(explicit["reason"], "operator_recovery")
        settlement = next(
            item
            for item in result["recoveries"]
            if item["event_seq"] == "AUTO-SETTLE-C1"
        )
        self.assertEqual(settlement["amount_units"], 70)

    def test_suppression_deductions_are_not_duplicated_and_reset_next_cycle(
        self,
    ) -> None:
        raw = scenario(
            tenants=[tenant("B", 50, 0, 0)],
            groups=[group("gb", "B")],
            events=[
                report(1, 10, "gb", 60),
                report(2, 20, "gb", 5),
                report(3, 110, "gb", 10, "C2"),
            ],
        )
        result = self.replay(raw)
        c1 = result["accounts"][0]
        self.assertEqual(c1["suppressed_units"], 15)
        self.assertEqual(c1["suppression_activation_count"], 1)
        deductions = [
            item
            for item in result["suppression_deductions"]
            if item["cycle_id"] == "C1"
        ]
        self.assertEqual(sum(item["deducted_units"] for item in deductions), 15)
        reset = next(
            item
            for item in result["suppression_events"]
            if item["cycle_id"] == "C2"
            and item["reason"] == "new_cycle_reset"
        )
        self.assertEqual(reset["at"], 100)
        c2 = result["accounts"][1]
        self.assertEqual(c2["reported_units"], 10)
        self.assertEqual(c2["admitted_usage_units"], 10)
        self.assertEqual(c2["suppression_status"], "not_suppressed")

    def test_full_borrow_return_can_restore_suppression_without_readmission(
        self,
    ) -> None:
        raw = scenario(
            tenants=[
                tenant("L", 200, 0, 0),
                tenant("B", 50, 100, 0),
            ],
            groups=[group("gb", "B")],
            events=[
                report(1, 10, "gb", 60),
                borrow_apply(2, 20, "L", "B", 60, 20, 60),
                {
                    "seq": 3,
                    "at": 30,
                    "type": "borrow_return",
                    "cycle_id": "C1",
                    "loan_id": "LOAN-2",
                    "amount": 60,
                },
                report(4, 40, "gb", 5),
            ],
        )
        result = self.replay(raw)
        borrower = next(
            account
            for account in result["accounts"]
            if account["cycle_id"] == "C1"
            and account["tenant_id"] == "B"
        )
        restored = next(
            event
            for event in result["suppression_events"]
            if event["tenant_id"] == "B"
            and event["action"] == "restored"
            and event["reason"] == "borrowed_quota_returned"
        )
        self.assertEqual(restored["event_seq"], 3)
        self.assertEqual(borrower["reported_units"], 65)
        self.assertEqual(borrower["admitted_usage_units"], 50)
        self.assertEqual(borrower["suppressed_units"], 15)
        self.assertEqual(borrower["suppression_activation_count"], 2)
        deductions = [
            item
            for item in result["suppression_deductions"]
            if item["tenant_id"] == "B" and item["cycle_id"] == "C1"
        ]
        self.assertEqual(sum(item["deducted_units"] for item in deductions), 15)

    def test_generated_sample_matches_truth_and_analytic_checks(self) -> None:
        generated = build_sample_scenario(20261129)
        truth = build_truth(generated)
        replayed = self.replay(generated)
        self.assertEqual(truth["result"], replayed)
        self.assertEqual(truth["input_sha256"], replayed["input_sha256"])
        self.assertEqual(replayed["summary"]["grants"], 4)
        self.assertEqual(replayed["summary"]["rejections"], 3)
        self.assertEqual(replayed["summary"]["recoveries"], 5)
        self.assertTrue(replayed["conservation"]["balanced"])
        self.assertIsNone(replayed["conservation"]["first_unbalanced_tenant"])
        for account in replayed["accounts"]:
            channels = [
                item
                for item in replayed["channel_usage"]
                if item["cycle_id"] == account["cycle_id"]
                and item["tenant_id"] == account["tenant_id"]
            ]
            self.assertEqual(
                sum(item["admitted_units"] for item in channels),
                account["admitted_usage_units"],
            )
            self.assertEqual(
                sum(item["suppressed_units"] for item in channels),
                account["suppressed_units"],
            )

        c1_b = next(
            account
            for account in replayed["accounts"]
            if account["cycle_id"] == "C1"
            and account["tenant_id"] == "tenant-b"
        )
        self.assertEqual(
            (
                c1_b["reported_units"],
                c1_b["admitted_usage_units"],
                c1_b["suppressed_units"],
                c1_b["available_quota_units"],
            ),
            (780, 700, 80, 0),
        )
        self.assertEqual(c1_b["suppression_status"], "suppressed")

        c1_a = next(
            account
            for account in replayed["accounts"]
            if account["cycle_id"] == "C1"
            and account["tenant_id"] == "tenant-a"
        )
        self.assertEqual(c1_a["lendable_upper_units"], 300)
        self.assertEqual(c1_a["available_quota_units"], 500)

        partial = next(
            recovery
            for recovery in replayed["recoveries"]
            if recovery["event_seq"] == 14
        )
        self.assertEqual(partial["amount_units"], 20)
        self.assertEqual(partial["remaining_after_units"], 180)
        self.assertEqual(partial["guarantee_return_units"], 220)
        self.assertEqual(partial["lease_end_at_after"], 320)

        long_rejection = next(
            rejection
            for rejection in replayed["borrow_rejections"]
            if rejection["application_id"] == "APP-C1-AC-LONG"
        )
        self.assertEqual(
            long_rejection["reason_code"],
            "lease_term_exceeds_max",
        )
        self.assertEqual(long_rejection["amount_units"], 60)

    def test_incremental_adjustment_uses_only_affected_component(self) -> None:
        generated = build_sample_scenario(20261129)
        report = run_incremental_adjustment(
            generated,
            [
                {
                    "tenant_id": "tenant-b",
                    "field": "borrow_limit",
                    "value": 300,
                }
            ],
        )
        self.assertEqual(
            report["affected_tenants"],
            ["tenant-a", "tenant-b", "tenant-c"],
        )
        self.assertEqual(report["unaffected_tenants"], ["tenant-d"])
        self.assertTrue(report["full_recompute_comparison"]["consistent"])
        self.assertIsNone(
            report["full_recompute_comparison"]["first_difference"]
        )
        extra_grant = next(
            grant
            for grant in report["incremental"]["borrow_grants"]
            if grant["loan_id"] == "LOAN-C1-AB-2"
        )
        self.assertEqual(extra_grant["event_seq"], 8)

    def test_first_difference_reports_tenant_and_event(self) -> None:
        expected = [
            {
                "tenant_id": "B",
                "event_seq": 12,
                "amount_units": 10,
            }
        ]
        actual = [
            {
                "tenant_id": "B",
                "event_seq": 12,
                "amount_units": 11,
            }
        ]
        difference = first_record_difference("recoveries", expected, actual)
        self.assertEqual(difference["tenant_id"], "B")
        self.assertEqual(difference["event_seq"], 12)
        self.assertEqual(difference["category"], "recoveries")

    def test_replay_files_are_byte_deterministic(self) -> None:
        generated = build_sample_scenario(20261129)
        with tempfile.TemporaryDirectory() as first_dir:
            with tempfile.TemporaryDirectory() as second_dir:
                first_input = Path(first_dir) / "input.json"
                first_input.write_text(
                    json.dumps(generated, ensure_ascii=False, sort_keys=True),
                    encoding="utf-8",
                )
                run_replay(str(first_input), str(Path(first_dir) / "out"))
                run_replay(str(first_input), str(Path(second_dir) / "out"))
                first_files = {
                    path.relative_to(Path(first_dir) / "out"): path.read_bytes()
                    for path in (Path(first_dir) / "out").rglob("*.json")
                }
                second_files = {
                    path.relative_to(Path(second_dir) / "out"): path.read_bytes()
                    for path in (Path(second_dir) / "out").rglob("*.json")
                }
                self.assertEqual(set(first_files), set(second_files))
                self.assertEqual(first_files, second_files)

    def test_truth_verification_rejects_changed_truth(self) -> None:
        generated = build_sample_scenario(20261129)
        truth = build_truth(generated)
        with tempfile.TemporaryDirectory() as directory:
            input_path = Path(directory) / "input.json"
            truth_path = Path(directory) / "truth.json"
            output_path = Path(directory) / "verify.json"
            input_path.write_text(
                json.dumps(generated, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            truth_path.write_text(
                json.dumps(truth, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            report, consistent = _verify(
                str(input_path),
                str(truth_path),
                str(output_path),
            )
            self.assertTrue(consistent)
            self.assertIsNone(report["first_difference"])

            changed = copy.deepcopy(truth)
            changed["result"]["accounts"][0]["available_quota_units"] += 1
            truth_path.write_text(
                json.dumps(changed, ensure_ascii=False, sort_keys=True),
                encoding="utf-8",
            )
            report, consistent = _verify(
                str(input_path),
                str(truth_path),
                str(output_path),
            )
            self.assertFalse(consistent)
            self.assertIsNotNone(report["first_difference"])

    def test_parser_rejects_cross_cycle_report(self) -> None:
        raw = scenario(
            tenants=[tenant("A", 100, 0, 0)],
            groups=[group("ga", "A")],
            events=[
                {
                    "seq": 1,
                    "at": 50,
                    "type": "report",
                    "cycle_id": "C2",
                    "group_id": "ga",
                    "messages": 1,
                }
            ],
        )
        with self.assertRaises(InputError):
            load_scenario(raw)


if __name__ == "__main__":
    unittest.main()
