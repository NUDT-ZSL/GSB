from __future__ import annotations

import json
import sqlite3
import tempfile
import unittest
from pathlib import Path

from barrier.db import LedgerDB
from barrier.engine import BarrierEngine
from barrier.input import load_config, load_events


ROOT = Path(__file__).resolve().parents[1]
INPUT = ROOT / "samples" / "input.json"
EVENTS = ROOT / "samples" / "events.jsonl"


def run_sample(db_path: Path, max_events: int | None = None) -> tuple[int, dict]:
    config = load_config(INPUT)
    events = load_events(EVENTS, config)
    database = LedgerDB(db_path)
    try:
        engine = BarrierEngine(config=config, events=events, db=database)
        processed = engine.run(max_events=max_events)
        return processed, engine.build_report()
    finally:
        database.close()


def run_custom(
    directory: Path,
    config_value: dict,
    event_values: list[dict],
) -> tuple[int, dict]:
    config_path = directory / "input.json"
    events_path = directory / "events.jsonl"
    db_path = directory / "ledger.sqlite3"
    config_path.write_text(
        json.dumps(config_value, ensure_ascii=False), encoding="utf-8"
    )
    events_path.write_text(
        "\n".join(
            json.dumps(event, ensure_ascii=False) for event in event_values
        )
        + "\n",
        encoding="utf-8",
    )
    config = load_config(config_path)
    events = load_events(events_path, config)
    database = LedgerDB(db_path)
    try:
        engine = BarrierEngine(config=config, events=events, db=database)
        processed = engine.run()
        return processed, engine.build_report()
    finally:
        database.close()


class SampleAcceptanceTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp_dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_dir.cleanup)
        self.db_path = Path(self.temp_dir.name) / "ledger.sqlite3"
        self.processed, self.report = run_sample(self.db_path)
        self.generations = {
            generation["generation_id"]: generation
            for generation in self.report["generations"]
        }
        self.frames_by_event = {
            frame["event_id"]: frame
            for frame in self.report["frames"]
            if frame.get("event_id")
        }

    def test_generation_release_sequence(self) -> None:
        expected = [
            ("S01-G001", "released", 2.0, "all_confirmed"),
            ("S02-G002", "released", 4.0, "member_exit"),
            ("S03-G003", "degraded", 24.0, "timeout_degraded"),
            ("S04-G004", "released", 26.0, "all_confirmed"),
        ]
        actual = [
            (
                generation["generation_id"],
                generation["status"],
                generation["release_at"],
                generation["trigger"],
            )
            for generation in self.report["generations"]
        ]
        self.assertEqual(actual, expected)
        self.assertTrue(self.report["summary"]["complete"])
        self.assertEqual(self.report["summary"]["dispatch_task_count"], 10)

    def test_same_time_events_are_replayed_by_seq(self) -> None:
        time_two = [
            frame["event_id"]
            for frame in self.report["frames"]
            if frame["logical_time"] == 2
        ]
        self.assertEqual(time_two, ["E004", "E005", "E006"])
        self.assertEqual(
            self.frames_by_event["E004"]["decision"], "member_exit_waiting"
        )
        self.assertEqual(
            self.frames_by_event["E005"]["laggards"], ["T04"]
        )
        self.assertEqual(
            self.frames_by_event["E006"]["decision"], "all_confirmed_release"
        )

    def test_duplicate_ack_is_ignored_once(self) -> None:
        first = self.generations["S01-G001"]
        accepted = [
            item
            for item in first["evidence"]["ack_history"]
            if item["terminal_id"] == "T01" and item["decision"] == "accepted"
        ]
        self.assertEqual(len(accepted), 1)
        self.assertEqual(accepted[0]["event_id"], "E001")
        self.assertEqual(
            self.frames_by_event["E003"]["ignored_ack_event_ids"], ["E003"]
        )
        self.assertEqual(
            first["evidence"]["duplicate_ack_event_ids"], ["E003"]
        )

    def test_exit_can_trigger_release(self) -> None:
        second = self.generations["S02-G002"]
        self.assertEqual(second["trigger"], "member_exit")
        self.assertEqual(second["release_at"], 4.0)
        self.assertEqual(second["laggards"], [])
        self.assertEqual(
            self.frames_by_event["E012"]["decision"], "member_exit_release"
        )

    def test_join_next_does_not_change_current_generation(self) -> None:
        second = self.generations["S02-G002"]
        third = self.generations["S03-G003"]
        self.assertNotIn("T05", second["participants"])
        self.assertIn("T05", third["participants"])
        self.assertEqual(
            self.frames_by_event["E008"]["decision"], "join_queued_next"
        )
        self.assertEqual(self.frames_by_event["E008"]["participants"], [
            "T01",
            "T02",
            "T03",
            "T04",
        ])

    def test_timeout_degradation_and_late_confirmation(self) -> None:
        third = self.generations["S03-G003"]
        self.assertEqual(third["status"], "degraded")
        self.assertEqual(third["laggards"], ["T04"])
        self.assertEqual(third["release_at"], 24.0)

        stage_four_tasks = {
            task["terminal_id"]
            for task in self.report["dispatch_plan"]
            if task["stage_no"] == 4
        }
        self.assertEqual(stage_four_tasks, {"T01", "T03", "T05"})

        late_frame = self.frames_by_event["E017"]
        self.assertEqual(late_frame["decision"], "late_ack_resolved")
        self.assertEqual(late_frame["dispatch_plan"], [])
        pending = self.report["pending_confirmations"][0]
        self.assertEqual(pending["terminal_id"], "T04")
        self.assertEqual(pending["resolved_at"], 25.0)
        self.assertEqual(pending["late_ack_event_id"], "E017")
        self.assertEqual(
            len(
                [
                    task
                    for task in self.report["dispatch_plan"]
                    if task["terminal_id"] == "T04" and task["stage_no"] == 4
                ]
            ),
            0,
        )

    def test_task_plan_is_unique_per_terminal_and_stage(self) -> None:
        keys = [
            (task["terminal_id"], task["stage_no"])
            for task in self.report["dispatch_plan"]
        ]
        self.assertEqual(len(keys), len(set(keys)))

    def test_sqlite_ledger_contains_release_evidence(self) -> None:
        connection = sqlite3.connect(self.db_path)
        connection.row_factory = sqlite3.Row
        try:
            row = connection.execute(
                "SELECT * FROM generations WHERE generation_id = ?",
                ("S03-G003",),
            ).fetchone()
            pending = connection.execute(
                """
                SELECT * FROM pending_confirmations
                WHERE barrier_generation_id = ? AND terminal_id = ?
                """,
                ("S03-G003", "T04"),
            ).fetchone()
        finally:
            connection.close()

        self.assertEqual(row["status"], "degraded")
        self.assertEqual(row["trigger"], "timeout_degraded")
        self.assertEqual(row["release_at"], 24.0)
        self.assertEqual(json.loads(row["laggards_json"]), ["T04"])
        self.assertEqual(
            {item["terminal_id"] for item in json.loads(row["arrived_json"])},
            {"T01", "T03", "T05"},
        )
        self.assertEqual(pending["resolved_at"], 25.0)
        self.assertEqual(pending["late_ack_event_id"], "E017")


class ResumeAcceptanceTests(unittest.TestCase):
    def test_resume_matches_uninterrupted_run(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            _, uninterrupted = run_sample(root / "one-shot.sqlite3")

            first_processed, partial = run_sample(
                root / "resumed.sqlite3", max_events=7
            )
            self.assertEqual(first_processed, 7)
            self.assertFalse(partial["summary"]["complete"])
            self.assertEqual(partial["summary"]["processed_event_count"], 7)

            second_processed, resumed = run_sample(
                root / "resumed.sqlite3"
            )
            self.assertEqual(second_processed, 13)
            self.assertEqual(uninterrupted, resumed)

    def test_completed_database_rerun_is_noop(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            db_path = Path(temp) / "ledger.sqlite3"
            _, first = run_sample(db_path)
            processed, second = run_sample(db_path)
            self.assertEqual(processed, 0)
            self.assertEqual(first, second)


class MemberRecoveryTests(unittest.TestCase):
    def test_heartbeat_loss_then_rejoin_requires_new_ack(self) -> None:
        config_value = {
            "seed": 7,
            "start_time": 0,
            "timeout_ticks": 50,
            "terminals": [
                {"id": "T1", "online": True},
                {"id": "T2", "online": True},
                {"id": "T3", "online": True},
            ],
            "stages": [
                {"no": 1, "name": "图纸"},
                {"no": 2, "name": "检测规程"},
            ],
        }
        event_values = [
            {"event_id": "A1", "logical_time": 1, "seq": 1, "type": "ack", "terminal_id": "T1"},
            {"event_id": "A2", "logical_time": 1, "seq": 2, "type": "ack", "terminal_id": "T2"},
            {
                "event_id": "H1",
                "logical_time": 2,
                "seq": 1,
                "type": "heartbeat",
                "terminal_id": "T2",
                "status": "lost",
            },
            {
                "event_id": "J1",
                "logical_time": 3,
                "seq": 1,
                "type": "join",
                "terminal_id": "T2",
                "stage_position": "current",
            },
            {"event_id": "A3", "logical_time": 4, "seq": 1, "type": "ack", "terminal_id": "T3"},
            {"event_id": "A4", "logical_time": 5, "seq": 1, "type": "ack", "terminal_id": "T2"},
        ]
        with tempfile.TemporaryDirectory() as temp:
            _, report = run_custom(Path(temp), config_value, event_values)

        first = report["generations"][0]
        frames = {
            frame["event_id"]: frame
            for frame in report["frames"]
            if frame.get("event_id")
        }
        self.assertEqual(frames["H1"]["decision"], "member_exit_waiting")
        self.assertEqual(first["trigger"], "all_confirmed")
        self.assertEqual(first["release_at"], 5.0)
        t2 = next(
            member for member in first["members"] if member["terminal_id"] == "T2"
        )
        self.assertEqual(t2["status"], "arrived")
        self.assertEqual(t2["joined_at"], 3.0)
        self.assertEqual(t2["detail"]["join_history"][-1]["previous_status"], "exited")
        self.assertEqual(
            [task["terminal_id"] for task in report["dispatch_plan"]],
            ["T1", "T2", "T3"],
        )


if __name__ == "__main__":
    unittest.main()
