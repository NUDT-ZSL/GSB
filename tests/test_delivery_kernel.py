from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from mining_delivery.inputs import parse_input_files, parse_inputs
from mining_delivery.kernel import DeliveryKernel


ROOT = Path(__file__).resolve().parent.parent


def message(partition: str, offset: int, message_id: str, minute: int = 0) -> dict:
    return {
        "partition": partition,
        "offset": offset,
        "message_id": message_id,
        "business_time": f"2026-12-01T08:{minute:02d}:00+08:00",
        "monitor_type": "gas_overflow",
    }


def event(
    minute: int,
    consumer: str,
    start: int,
    end: int,
    result: str,
    partition: str = "P0",
    group: str = "g1",
) -> dict:
    return {
        "logical_time": f"2026-12-01T09:{minute:02d}:00+08:00",
        "consumer_id": consumer,
        "group_id": group,
        "partition": partition,
        "fetch_start": start,
        "fetch_end": end,
        "result": result,
    }


class InvalidInputTests(unittest.TestCase):
    def test_invalid_events_are_reported_and_skipped(self) -> None:
        dataset = parse_inputs(
            {"partitions": {"P0": [message("P0", 0, "A")]}},
            {
                "events": [
                    event(0, "c1", 4, 3, "ack_success"),
                    {
                        "logical_time": "2026-12-01T09:01:00+08:00",
                        "consumer_id": "c1",
                        "group_id": "g1",
                        "partition": "P9",
                        "fetch_start": 0,
                        "fetch_end": 0,
                        "result": "ack_success",
                    },
                    event(2, "c1", 0, 0, "ack_success"),
                    event(3, "c1", 0, 0, "ack_success"),
                ]
            },
        )
        report = DeliveryKernel(dataset).run()
        codes = [error["code"] for error in report["input_errors"]]

        self.assertIn("E_OFFSET_RANGE", codes)
        self.assertIn("E_PARTITION_MISMATCH", codes)
        self.assertIn("E_FETCH_BEHIND_COMMITTED", codes)
        self.assertEqual(report["partition_final_offsets"]["P0"]["final_confirmed_offset"], 0)
        self.assertEqual(report["summary"]["skipped_event_count"], 3)

    def test_non_monotonic_message_offset_is_reported(self) -> None:
        dataset = parse_inputs(
            {
                "messages": [
                    message("P0", 1, "A"),
                    message("P0", 0, "B"),
                ]
            },
            {"events": []},
        )
        self.assertEqual(dataset.errors[0]["code"], "E_OFFSET_NOT_MONOTONIC")
        self.assertEqual([item.message_id for item in dataset.messages], ["A"])

    def test_message_partition_key_mismatch_is_reported(self) -> None:
        conflicting = message("P1", 0, "A")
        dataset = parse_inputs(
            {"partitions": {"P0": [conflicting]}},
            {"events": []},
        )

        self.assertEqual(dataset.errors[0]["code"], "E_PARTITION_MISMATCH")
        self.assertEqual(dataset.messages, [])


class StateMachineTests(unittest.TestCase):
    def test_ack_lost_retry_is_deduplicated_and_attributed(self) -> None:
        dataset = parse_inputs(
            {"partitions": {"P0": [message("P0", 0, "A"), message("P0", 1, "B", 1)]}},
            {
                "events": [
                    event(0, "c1", 0, 1, "ack_lost"),
                    event(1, "c1", 0, 1, "ack_success"),
                ]
            },
        )
        report = DeliveryKernel(dataset).run()
        item = report["duplicate_messages"][0]

        self.assertEqual(item["message_id"], "A")
        self.assertEqual(item["duplicates"][0]["offset"], 0)
        self.assertEqual(
            item["duplicates"][0]["attribution"]["type"], "ack_lost"
        )
        self.assertEqual(
            item["duplicates"][0]["duplicate_kind"], "same_offset_redelivery"
        )
        self.assertEqual(report["summary"]["attribution_counts"]["ack_lost"], 2)
        self.assertEqual(report["at_least_once"]["lost_message_count"], 0)
        self.assertTrue(report["at_least_once"]["assertion"]["passed"])

    def test_cross_offset_duplicate_uses_business_id(self) -> None:
        dataset = parse_inputs(
            {
                "partitions": {
                    "P0": [message("P0", 0, "SAME"), message("P0", 1, "SAME", 1)]
                }
            },
            {"events": [event(0, "c1", 0, 1, "ack_success")]},
        )
        report = DeliveryKernel(dataset).run()
        item = report["duplicate_messages"][0]

        self.assertEqual(item["duplicate_count"], 1)
        self.assertEqual(
            item["duplicates"][0]["duplicate_kind"], "same_id_different_offset"
        )
        self.assertEqual(
            item["duplicates"][0]["attribution"]["type"], "manual_review"
        )
        self.assertIn("trajectory", item["duplicates"][0]["attribution"])
        self.assertEqual(report["summary"]["effective_message_id_count"], 1)

    def test_rebalance_latest_cause_wins_and_preserves_evidence(self) -> None:
        dataset = parse_inputs(
            {
                "partitions": {
                    "P0": [
                        message("P0", 0, "A"),
                        message("P0", 1, "B", 1),
                        message("P0", 2, "C", 2),
                    ]
                }
            },
            {
                "events": [
                    event(0, "a", 0, 1, "ack_success"),
                    event(1, "a", 2, 2, "ack_lost"),
                    event(2, "b", 0, 0, "ack_success"),
                    {
                        "logical_time": "2026-12-01T09:03:00+08:00",
                        "consumer_id": "a",
                        "group_id": "g1",
                        "partition": "P0",
                        "fetch_start": None,
                        "fetch_end": None,
                        "result": "rebalance",
                    },
                    event(4, "a", 1, 2, "ack_success"),
                ]
            },
        )
        report = DeliveryKernel(dataset).run()
        rollback = report["rebalances"][0]
        c_duplicate = next(
            item
            for item in report["duplicate_messages"]
            if item["message_id"] == "C"
        )["duplicates"][0]

        self.assertEqual(rollback["before_confirmed_offset"], 1)
        self.assertEqual(rollback["after_confirmed_offset"], 0)
        self.assertEqual(rollback["member_offsets"], {"a": 1, "b": 0})
        self.assertEqual(
            rollback["invalidated_window"]["batch_id"], "P0-B0002"
        )
        self.assertEqual(c_duplicate["attribution"]["type"], "rebalance")
        self.assertEqual(
            c_duplicate["attribution"]["considered_candidates"][0]["type"],
            "ack_lost",
        )

    def test_ack_success_cannot_cross_undelivered_prefix(self) -> None:
        dataset = parse_inputs(
            {
                "partitions": {
                    "P0": [
                        message("P0", 0, "A"),
                        message("P0", 1, "B", 1),
                        message("P0", 2, "C", 2),
                    ]
                }
            },
            {"events": [event(0, "c1", 0, 0, "ack_success"), event(1, "c1", 2, 2, "ack_success")]},
        )
        report = DeliveryKernel(dataset).run()

        self.assertEqual(report["partition_final_offsets"]["P0"]["final_confirmed_offset"], 0)
        self.assertEqual(report["summary"]["blocked_ack_count"], 1)
        self.assertTrue(report["at_least_once"]["assertion"]["passed"])
        self.assertEqual(
            [item["message_id"] for item in report["at_least_once"]["lost_messages"]],
            ["B"],
        )
        self.assertEqual(
            report["at_least_once"]["assertion"]["blocked_ack_attempts"][0][
                "missing_offsets"
            ],
            [1],
        )

    def test_rebalance_discards_old_coverage_for_rolled_back_prefix(self) -> None:
        dataset = parse_inputs(
            {
                "partitions": {
                    "P0": [
                        message("P0", 0, "A"),
                        message("P0", 1, "B", 1),
                        message("P0", 2, "C", 2),
                    ]
                }
            },
            {
                "events": [
                    event(0, "a", 0, 2, "ack_success"),
                    event(1, "b", 0, 0, "ack_success"),
                    {
                        "logical_time": "2026-12-01T09:02:00+08:00",
                        "consumer_id": "a",
                        "group_id": "g1",
                        "partition": "P0",
                        "fetch_start": None,
                        "fetch_end": None,
                        "result": "rebalance",
                    },
                    event(3, "a", 2, 2, "ack_success"),
                ]
            },
        )
        report = DeliveryKernel(dataset).run()

        rollback = report["rebalances"][0]
        self.assertEqual(rollback["discarded_delivery_coverage"], [1, 2])
        self.assertEqual(
            report["partition_final_offsets"]["P0"]["by_consumer"][0][
                "confirmed_offset"
            ],
            0,
        )
        self.assertEqual(report["summary"]["blocked_ack_count"], 1)
        self.assertEqual(
            report["at_least_once"]["assertion"]["blocked_ack_attempts"][0][
                "missing_offsets"
            ],
            [1],
        )


class SampleAndCliTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.dataset = parse_input_files(
            str(ROOT / "samples" / "messages.json"),
            str(ROOT / "samples" / "events.json"),
        )
        cls.report = DeliveryKernel(cls.dataset).run()

    def test_sample_trace_matches_expected_scenario(self) -> None:
        report = self.report
        final = report["partition_final_offsets"]

        self.assertEqual(final["P0"]["final_confirmed_offset"], 6)
        self.assertEqual(final["P1"]["final_confirmed_offset"], 3)
        self.assertEqual(
            report["summary"]["attribution_counts"],
            {"ack_lost": 3, "rebalance": 3, "manual_review": 4},
        )
        self.assertEqual(
            [item["message_id"] for item in report["at_least_once"]["lost_messages"]],
            ["ROOF-003"],
        )
        self.assertEqual(
            report["at_least_once"]["lost_messages"][0]["last_offset"], 7
        )
        self.assertEqual(
            [entry["action"] for entry in report["offset_progress_sequence"]],
            [
                "ack_success",
                "ack_lost",
                "ack_success",
                "ack_lost",
                "ack_success",
                "rebalance_rollback",
                "ack_success",
                "ack_lost",
                "ack_success",
                "ack_success_blocked",
                "ack_success",
                "ack_success",
            ],
        )

    def test_permuted_events_produce_identical_decision_outputs(self) -> None:
        permuted_dataset = parse_input_files(
            str(ROOT / "samples" / "messages.json"),
            str(ROOT / "samples" / "events_permuted.json"),
        )
        permuted = DeliveryKernel(permuted_dataset).run()

        self.assertEqual(
            self.report["offset_progress_sequence"],
            permuted["offset_progress_sequence"],
        )
        self.assertEqual(
            self.report["offset_progress_details"],
            permuted["offset_progress_details"],
        )
        self.assertEqual(
            self.report["duplicate_messages"], permuted["duplicate_messages"]
        )
        self.assertEqual(
            self.report["partition_final_offsets"],
            permuted["partition_final_offsets"],
        )
        self.assertEqual(
            self.report["at_least_once"], permuted["at_least_once"]
        )

    def test_cli_writes_all_review_artifacts(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                [
                    sys.executable,
                    str(ROOT / "run_delivery.py"),
                    "--messages",
                    str(ROOT / "samples" / "messages.json"),
                    "--events",
                    str(ROOT / "samples" / "events.json"),
                    "--output-dir",
                    temporary,
                ],
                cwd=str(ROOT),
                text=True,
                capture_output=True,
                check=False,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            for filename in (
                "report.json",
                "duplicate_messages.json",
                "offset_progress.json",
                "at_least_once.json",
            ):
                path = Path(temporary) / filename
                self.assertTrue(path.is_file(), filename)
                json.loads(path.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
