from __future__ import annotations

import io
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path

from generator import (
    PIPELINE_SECTIONS,
    generate_instructions,
    generate_receipts,
    main as generator_main,
)
from outbox_db import (
    atomic_consistency_snapshot,
    get_last_sent_position,
    ingest_instructions,
    initialize_database,
    instruction_exists,
    list_outbox_events,
    list_publish_attempts,
    outbox_event_exists,
    save_receipts,
)
from publisher import publish_pending
from scenario_runner import SCENARIOS, SCENARIO_FUNCTIONS
from station import MockStationTerminal
from verifier import (
    check_consistency,
    deduplicate_receipts,
    summarize_delivery,
    verify_database,
)


class GeneratorTests(unittest.TestCase):
    def test_fixed_seed_is_byte_for_byte_deterministic(self) -> None:
        first = generate_instructions(20260301, 8)
        second = generate_instructions(20260301, 8)
        self.assertEqual(first, second)
        self.assertNotEqual(
            [item.to_dict() for item in first],
            [item.to_dict() for item in generate_instructions(20260302, 8)],
        )

    def test_contract_fields_and_sequences(self) -> None:
        instructions = generate_instructions(42, 8)
        self.assertEqual([item.event_seq for item in instructions], list(range(1, 9)))
        self.assertEqual(
            len({item.instruction_id for item in instructions}),
            len(instructions),
        )
        stations_by_section = dict(PIPELINE_SECTIONS)
        for item in instructions:
            self.assertEqual(
                set(item.to_dict()),
                {
                    "instruction_id",
                    "event_seq",
                    "pipeline_section",
                    "station_code",
                    "action_type",
                    "target_flow_m3h",
                    "effective_at",
                    "operator",
                },
            )
            self.assertIn(
                item.station_code,
                stations_by_section[item.pipeline_section],
            )
            self.assertGreater(item.target_flow_m3h, 0)
        effective_times = [item.effective_at for item in instructions]
        self.assertEqual(effective_times, sorted(effective_times))

    def test_sqlite_cli_entry_uses_db_argument(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            database = Path(tempdir) / "cli.db"
            output = io.StringIO()
            with redirect_stdout(output):
                exit_code = generator_main(
                    [
                        "--seed",
                        "20260301",
                        "--count",
                        "3",
                        "--format",
                        "sqlite",
                        "--db",
                        str(database),
                        "--reset",
                    ]
                )
            self.assertEqual(exit_code, 0)
            self.assertIn("条数核对: instructions=3 outbox=3", output.getvalue())


class AtomicAndPublisherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Path(self.tempdir.name) / "outbox.db"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def test_rollback_removes_both_rows_and_keeps_checkpoint(self) -> None:
        initialize_database(self.database, reset=True)
        instructions = generate_instructions(7, 5)
        target = instructions[2]
        before = ingest_instructions(self.database, instructions[:2])
        checkpoint_before = get_last_sent_position(self.database)

        rolled = ingest_instructions(
            self.database,
            [target],
            rollback_event_seq=target.event_seq,
        )
        checkpoint_after = get_last_sent_position(self.database)
        after = ingest_instructions(self.database, instructions[3:])

        self.assertEqual(len(before.committed), 2)
        self.assertEqual(len(rolled.rolled_back), 1)
        self.assertEqual(len(after.committed), 2)
        self.assertFalse(instruction_exists(self.database, target.instruction_id))
        self.assertFalse(outbox_event_exists(self.database, target.instruction_id))
        self.assertEqual(checkpoint_before, checkpoint_after)
        snapshot = atomic_consistency_snapshot(self.database)
        self.assertTrue(snapshot["matched"])
        self.assertEqual(snapshot["instruction_count"], 4)
        self.assertEqual(snapshot["outbox_count"], 4)

    def test_failure_interrupt_and_resume_do_not_skip_or_repeat(self) -> None:
        initialize_database(self.database, reset=True)
        instructions = generate_instructions(9, 6)
        ingest_instructions(self.database, instructions)
        station = MockStationTerminal(
            9,
            failure_plan={2: frozenset({1})},
        )

        first = publish_pending(str(self.database), station)
        self.assertEqual(first.successful_positions, [1])
        self.assertEqual(first.failed_position, 2)
        self.assertEqual(first.final_checkpoint, 1)
        self.assertEqual(first.pending_positions, [2, 3, 4, 5, 6])

        second = publish_pending(
            str(self.database),
            station,
            interrupt_after=1,
        )
        self.assertEqual(second.started_from_position, 2)
        self.assertEqual(second.successful_positions, [2])
        self.assertEqual(second.interrupted_at_position, 2)
        self.assertEqual(second.pending_positions, [3, 4, 5, 6])

        third = publish_pending(str(self.database), station)
        self.assertEqual(third.started_from_position, 3)
        self.assertEqual(third.successful_positions, [3, 4, 5, 6])
        self.assertEqual(third.pending_positions, [])
        self.assertEqual(third.final_checkpoint, 6)

        successful = (
            first.successful_positions
            + second.successful_positions
            + third.successful_positions
        )
        self.assertEqual(successful, [1, 2, 3, 4, 5, 6])
        attempts = list_publish_attempts(self.database)
        self.assertTrue(any(item["result"] == "失败" for item in attempts))
        self.assertTrue(
            all(item["send_status"] == "已发送" for item in list_outbox_events(self.database))
        )


class ReceiptAndVerifierTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tempdir = tempfile.TemporaryDirectory()
        self.database = Path(self.tempdir.name) / "outbox.db"

    def tearDown(self) -> None:
        self.tempdir.cleanup()

    def _prepare(self, seed: int = 11, count: int = 3) -> list:
        initialize_database(self.database, reset=True)
        instructions = generate_instructions(seed, count)
        ingest_instructions(self.database, instructions)
        return instructions

    def test_dedup_keeps_first_arrival_result_for_duplicate_key(self) -> None:
        receipts = [
            {
                "receipt_id": 10,
                "instruction_id": "CMD-A",
                "event_seq": 1,
                "station_code": "GS-101",
                "exec_result": "失败",
                "received_at": "2026-03-01T09:00:10+08:00",
            },
            {
                "receipt_id": 11,
                "instruction_id": "CMD-B",
                "event_seq": 2,
                "station_code": "GS-102",
                "exec_result": "成功",
                "received_at": "2026-03-01T09:00:11+08:00",
            },
            {
                "receipt_id": 12,
                "instruction_id": "CMD-A",
                "event_seq": 1,
                "station_code": "GS-101",
                "exec_result": "成功",
                "received_at": "2026-03-01T09:00:12+08:00",
            },
        ]
        result = deduplicate_receipts(receipts)
        self.assertEqual(result["raw_receipt_count"], 3)
        self.assertEqual(result["deduplicated_count"], 2)
        self.assertEqual(result["duplicate_count"], 1)
        confirmation_a = next(
            item for item in result["confirmations"] if item["instruction_id"] == "CMD-A"
        )
        self.assertEqual(confirmation_a["first_receipt_id"], 10)
        self.assertEqual(confirmation_a["exec_result"], "失败")
        self.assertEqual(result["duplicates"][0]["kept_receipt_id"], 10)
        self.assertEqual(result["duplicates"][0]["ignored_exec_result"], "成功")

    def test_consistency_reports_unsent_missing_and_duplicate(self) -> None:
        instructions = self._prepare()
        unsent = check_consistency(str(self.database))
        self.assertEqual(
            unsent["inconsistent_by_type"].get("未发送"),
            len(instructions),
        )
        self.assertEqual(
            len(unsent["unreached"]),
            len(instructions),
        )
        self.assertEqual(
            unsent["first_inconsistent_instruction_id"],
            instructions[0].instruction_id,
        )

        station = MockStationTerminal(11)
        publish_pending(str(self.database), station)
        no_receipt = check_consistency(str(self.database))
        self.assertEqual(
            no_receipt["inconsistent_by_type"].get("发送无回执"),
            len(instructions),
        )

        events = list_outbox_events(self.database, send_status="已发送")
        receipts = generate_receipts(11, events, duplicate_count=1)
        receipts.append(receipts[0])
        save_receipts(self.database, receipts)
        duplicate = check_consistency(str(self.database))
        self.assertGreaterEqual(
            duplicate["inconsistent_by_type"].get("回执重复", 0),
            1,
        )
        self.assertFalse(duplicate["all_consistent"])
        self.assertIsNotNone(duplicate["first_inconsistent_instruction_id"])

    def test_summary_uses_unique_receipts_and_never_exceeds_sent(self) -> None:
        instructions = self._prepare(seed=13, count=4)
        events = list_outbox_events(self.database)
        self.assertEqual(len(events), len(instructions))

        unsent_receipts = generate_receipts(13, events)
        save_receipts(self.database, unsent_receipts)
        before_publish = summarize_delivery(str(self.database))
        self.assertEqual(
            before_publish["totals"]["confirmed_receipt_count"],
            0,
        )

        station = MockStationTerminal(13)
        publish_pending(str(self.database), station)
        complete = verify_database(str(self.database))
        self.assertTrue(complete["summary"]["invariant_holds"])
        totals = complete["summary"]["totals"]
        self.assertEqual(totals["submitted_count"], len(instructions))
        self.assertEqual(totals["sent_event_count"], len(instructions))
        self.assertEqual(totals["confirmed_receipt_count"], len(instructions))


class ScenarioAcceptanceTests(unittest.TestCase):
    def test_all_fixed_seed_scenarios_pass(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            for scenario in SCENARIOS:
                with self.subTest(scenario=scenario):
                    database = Path(tempdir) / f"{scenario}.db"
                    report = SCENARIO_FUNCTIONS[scenario](
                        20260301,
                        8,
                        database,
                    )
                    self.assertTrue(
                        all(item["passed"] for item in report["checks"]),
                        [
                            item
                            for item in report["checks"]
                            if not item["passed"]
                        ],
                    )


if __name__ == "__main__":
    unittest.main()
