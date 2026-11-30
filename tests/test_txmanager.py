from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from txmanager.case import case_from_embedded, load_case
from txmanager.engine import TransactionManager
from txmanager.locks import Lock, LockManager, locks_compatible, normalize_key
from txmanager.snapshots import apply_changes, snapshot_core, snapshot_digest
from txmanager.verify import replay_record, verify_case


ROOT = Path(__file__).resolve().parents[1]
SAMPLE_CASE = ROOT / "samples" / "cold_chain_case.json"

MINI_SCHEMA = """
CREATE TABLE item (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL UNIQUE,
    row_version INTEGER NOT NULL DEFAULT 1,
    qty INTEGER NOT NULL DEFAULT 0
);
"""


def embedded_case(
    steps,
    *,
    failures=None,
    concurrent=None,
    schema_sql=MINI_SCHEMA,
    seed_sql="",
    options=None,
):
    return {
        "case_id": "unit-case",
        "transaction_id": "TX-UNIT",
        "schema_sql": schema_sql,
        "seed_sql": seed_sql,
        "steps": steps,
        "failure_injections": failures or [],
        "concurrent_actions": concurrent or [],
        "options": {
            "transaction_session": "TX-UNIT",
            "retry_denied_on_release": True,
            **(options or {}),
        },
    }


class TxManagerTests(unittest.TestCase):
    def setUp(self):
        self.tempdir = tempfile.TemporaryDirectory(prefix="txmanager-tests-")
        self.base = Path(self.tempdir.name)

    def tearDown(self):
        self.tempdir.cleanup()

    def run_case(self, payload, name="case"):
        manager = TransactionManager(payload, self.base / f"{name}.db")
        return manager.run()

    def test_sample_end_to_end_reference_replay_and_materialization(self):
        case = load_case(SAMPLE_CASE)
        record = TransactionManager(case, self.base / "sample.db").run()
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        self.assertEqual(record["final_summary"]["row_counts"]["handover_head"], 2)
        self.assertEqual(record["final_summary"]["row_counts"]["temperature_sample"], 3)
        self.assertEqual(record["final_summary"]["row_counts"]["probe_link"], 2)
        self.assertEqual(record["final_summary"]["row_counts"]["handover_signoff"], 2)
        self.assertEqual(record["final_summary"]["sequences"]["temperature_sample"], 3)

        head = record["final_snapshot"]["tables"]["handover_head"]["rows"][
            '["H-CC-001"]'
        ]
        self.assertEqual(head["row_version"], 4)
        self.assertEqual(head["status"], "SIGNED")
        signoff = record["final_snapshot"]["tables"]["handover_signoff"]["rows"][
            '["H-CC-001"]'
        ]
        self.assertEqual(signoff["sign_result"], "SIGNED")

        verification = verify_case(case, record, workdir=self.base / "verify")
        self.assertEqual(verification["status"], "PASS")
        replay = replay_record(
            record,
            workdir=self.base / "replay",
            materialize_db=self.base / "replayed.db",
        )
        self.assertEqual(replay["status"], "PASS")

    def test_partial_rollback_preserves_version_and_autoincrement(self):
        record = self.run_case(
            embedded_case(
                [
                    {"id": "S1", "op": "savepoint", "name": "outer"},
                    {
                        "id": "S2",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "confirmed", "row_version": 1, "qty": 5},
                    },
                    {
                        "id": "S3",
                        "op": "update",
                        "table": "item",
                        "where": {"id": 1},
                        "increment": {"row_version": 1},
                    },
                    {"id": "S4", "op": "savepoint", "name": "inner"},
                    {
                        "id": "S5",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "tentative", "row_version": 1, "qty": 9},
                    },
                    {
                        "id": "S6",
                        "op": "update",
                        "table": "item",
                        "where": {"id": 1},
                        "increment": {"row_version": 1},
                    },
                    {"id": "S7", "op": "release", "name": "inner"},
                    {"id": "S8", "op": "release", "name": "outer"},
                    {"id": "S9", "op": "commit"},
                ],
                failures=[
                    {
                        "id": "FAIL-AFTER-UPDATE",
                        "step_id": "S6",
                        "timing": "after",
                        "error_code": "LOCK_TIMEOUT",
                        "message": "simulated lock timeout",
                    }
                ],
            ),
            "version-sequence",
        )
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        rows = record["final_snapshot"]["tables"]["item"]["rows"]
        self.assertEqual(len(rows), 1)
        confirmed = rows['[1]']
        self.assertEqual(confirmed["name"], "confirmed")
        self.assertEqual(confirmed["row_version"], 2)
        self.assertEqual(record["final_snapshot"]["sequences"]["item"], 1)
        inner = next(
            item for item in record["savepoints"] if item["name"] == "inner"
        )
        self.assertEqual(inner["checkpoint_summary"]["sequences"]["item"], 1)
        self.assertTrue(inner["rollbacks"])
        undo_actions = {entry["action"] for entry in inner["rollbacks"][0]["data_diff"]}
        self.assertIn("undo_insert", undo_actions)
        self.assertIn("undo_update", undo_actions)

    def test_natural_unique_failure_recovers_under_savepoint(self):
        record = self.run_case(
            embedded_case(
                [
                    {
                        "id": "S1",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "same", "qty": 1},
                    },
                    {"id": "S2", "op": "savepoint", "name": "sp"},
                    {
                        "id": "S3",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "same", "qty": 2},
                    },
                    {"id": "S4", "op": "commit"},
                ]
            ),
            "natural",
        )
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        self.assertEqual(record["final_summary"]["row_counts"]["item"], 1)
        self.assertEqual(record["failures"][0]["error"]["code"], "SQLITE_ERROR")
        self.assertEqual(record["failures"][0]["recovered_to"], "sp")
        self.assertEqual(record["failures"][0]["reason"], "PARTIAL_ROLLBACK")

    def test_no_savepoint_rolls_back_entire_transaction(self):
        payload = embedded_case(
            [
                {
                    "id": "S1",
                    "op": "insert",
                    "table": "item",
                    "values": {"name": "orphan", "qty": 1},
                },
                {
                    "id": "S2",
                    "op": "validate",
                    "sql": "SELECT COUNT(*) FROM item",
                    "expect": 99,
                    "error_code": "COUNT_MISMATCH",
                },
                {"id": "S3", "op": "commit"},
            ]
        )
        record = self.run_case(payload, "full-rollback")
        self.assertEqual(record["outcome"]["decision"], "ROLLBACK")
        self.assertEqual(record["outcome"]["reason"], "NO_AVAILABLE_SAVEPOINT")
        self.assertEqual(record["final_snapshot"]["digest"], record["initial_snapshot"]["digest"])
        self.assertEqual(record["final_summary"]["row_counts"]["item"], 0)
        self.assertIsNone(record["failures"][0]["recovered_to"])

    def test_savepoint_error_codes_are_stable(self):
        cases = [
            (
                [
                    {"id": "S1", "op": "savepoint", "name": "same"},
                    {"id": "S2", "op": "savepoint", "name": "same"},
                ],
                "SAVEPOINT_DUPLICATE",
            ),
            (
                [{"id": "S1", "op": "release", "name": "missing"}],
                "SAVEPOINT_NOT_FOUND",
            ),
            (
                [
                    {"id": "S1", "op": "savepoint", "name": "gone"},
                    {"id": "S2", "op": "release", "name": "gone"},
                    {"id": "S3", "op": "rollback_to", "name": "gone"},
                ],
                "SAVEPOINT_RELEASED",
            ),
        ]
        for index, (steps, expected_code) in enumerate(cases):
            with self.subTest(expected_code=expected_code):
                record = self.run_case(
                    embedded_case(steps), f"error-{index}"
                )
                self.assertEqual(record["outcome"]["decision"], "ROLLBACK")
                self.assertEqual(record["outcome"]["business_code"], expected_code)
                self.assertEqual(record["failures"][-1]["error"]["code"], expected_code)

    def test_release_removes_named_savepoint_and_descendants_only(self):
        record = self.run_case(
            embedded_case(
                [
                    {"id": "S1", "op": "savepoint", "name": "outer"},
                    {"id": "S2", "op": "savepoint", "name": "middle"},
                    {"id": "S3", "op": "savepoint", "name": "inner"},
                    {"id": "S4", "op": "release", "name": "middle"},
                    {
                        "id": "S5",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "outer-still-active", "qty": 1},
                    },
                    {"id": "S6", "op": "rollback_to", "name": "outer"},
                    {"id": "S7", "op": "commit"},
                ]
            ),
            "release-stack",
        )
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        statuses = {item["name"]: item["status"] for item in record["savepoints"]}
        self.assertEqual(statuses["outer"], "COMMITTED")
        self.assertEqual(statuses["middle"], "RELEASED")
        self.assertEqual(statuses["inner"], "RELEASED")
        self.assertEqual(record["final_summary"]["row_counts"]["item"], 0)
        release_event = next(
            item
            for item in record["savepoint_events"]
            if item["event"] == "RELEASE" and item["savepoint"] == "middle"
        )
        self.assertEqual(release_event["released_names"], ["middle", "inner"])
        self.assertEqual(release_event["stack_after"][0]["name"], "outer")

    def test_lock_snapshot_restore_and_denied_request_retry(self):
        record = self.run_case(
            embedded_case(
                [
                    {"id": "S1", "op": "savepoint", "name": "outer"},
                    {
                        "id": "S2",
                        "op": "acquire_lock",
                        "scope": "row",
                        "table": "item",
                        "key": [1],
                        "mode": "X",
                    },
                    {"id": "S3", "op": "savepoint", "name": "inner"},
                    {
                        "id": "S4",
                        "op": "acquire_lock",
                        "scope": "row",
                        "table": "item",
                        "key": [2],
                        "mode": "X",
                    },
                    {
                        "id": "S5",
                        "op": "validate",
                        "sql": "SELECT qty FROM item WHERE id=1",
                        "expect": 999,
                    },
                    {"id": "S6", "op": "release", "name": "inner"},
                    {"id": "S7", "op": "commit"},
                ],
                seed_sql=(
                    "INSERT INTO item(id,name,row_version,qty) "
                    "VALUES(1,'one',1,1),(2,'two',1,2);"
                ),
                concurrent=[
                    {
                        "id": "C1",
                        "after_step": "S4",
                        "action": "acquire",
                        "session": "OBS",
                        "scope": "row",
                        "table": "item",
                        "key": [2],
                        "mode": "X",
                    }
                ],
            ),
            "locks",
        )
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        self.assertFalse(record["concurrent_results"][0]["granted"])
        rollback = record["failures"][0]["rollback"]
        self.assertEqual(
            [item["key"] for item in rollback["locks_released"]], [[2]]
        )
        retry_events = [
            event
            for event in record["lock_events"]
            if event["event"] == "RETRY_GRANT" and event.get("request_id") == "C1"
        ]
        self.assertEqual(len(retry_events), 1)
        outer = next(item for item in record["savepoints"] if item["name"] == "outer")
        self.assertEqual([lock["key"] for lock in outer["locks_at_create"]], [])
        inner = next(item for item in record["savepoints"] if item["name"] == "inner")
        self.assertEqual(
            [lock["key"][0] for lock in inner["locks_at_create"]], [1]
        )
        self.assertEqual(
            record["locks"]["holders"]["OBS"][0]["resource"], "row:item:[2]"
        )

    def test_cursor_position_and_post_checkpoint_cursor_restore(self):
        record = self.run_case(
            embedded_case(
                [
                    {"id": "S1", "op": "savepoint", "name": "sp"},
                    {
                        "id": "S2",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "one", "qty": 1},
                    },
                    {
                        "id": "S3",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "two", "qty": 2},
                    },
                    {
                        "id": "S4",
                        "op": "open_cursor",
                        "cursor_id": "cur",
                        "table": "item",
                        "columns": ["id", "name"],
                        "order_by": ["id ASC"],
                    },
                    {"id": "S5", "op": "fetch", "cursor_id": "cur", "count": 1},
                    {"id": "S6", "op": "savepoint", "name": "checkpoint"},
                    {"id": "S7", "op": "fetch", "cursor_id": "cur", "count": 1},
                    {
                        "id": "S8",
                        "op": "open_cursor",
                        "cursor_id": "post",
                        "table": "item",
                        "order_by": ["id ASC"],
                    },
                    {"id": "S9", "op": "fetch", "cursor_id": "post", "count": 1},
                    {
                        "id": "S10",
                        "op": "validate",
                        "sql": "SELECT 1",
                        "expect": 2,
                    },
                    {"id": "S11", "op": "commit"},
                ]
            ),
            "cursors",
        )
        checkpoint_event = next(
            item
            for item in record["cursors"]["events"]
            if item["event"] == "RESTORE"
        )
        changes = {item["cursor_id"]: item for item in checkpoint_event["changes"]}
        self.assertEqual(changes["cur"]["position_before"], 2)
        self.assertEqual(changes["cur"]["position_after"], 1)
        self.assertEqual(changes["post"]["change"], "closed_not_at_savepoint")

    def test_raw_sql_savepoint_parsing(self):
        record = self.run_case(
            embedded_case(
                [
                    {"id": "S1", "op": "sql", "sql": 'SAVEPOINT "raw_sp"'},
                    {
                        "id": "S2",
                        "op": "sql",
                        "sql": "INSERT INTO item(name,qty) VALUES(?,?)",
                        "params": ["raw", 3],
                    },
                    {"id": "S3", "op": "sql", "sql": 'ROLLBACK TO SAVEPOINT "raw_sp"'},
                    {"id": "S4", "op": "sql", "sql": 'RELEASE SAVEPOINT "raw_sp"'},
                    {"id": "S5", "op": "sql", "sql": "COMMIT"},
                ]
            ),
            "raw-sql",
        )
        self.assertEqual(record["outcome"]["decision"], "COMMIT")
        self.assertEqual(record["final_summary"]["row_counts"]["item"], 0)
        self.assertEqual(
            [item["event"] for item in record["savepoint_events"]],
            ["CREATE", "ROLLBACK_TO", "RELEASE", "COMMIT"],
        )

    def test_diff_and_journal_reconstruct_final_snapshot(self):
        record = self.run_case(
            embedded_case(
                [
                    {"id": "S1", "op": "savepoint", "name": "sp"},
                    {
                        "id": "S2",
                        "op": "insert",
                        "table": "item",
                        "values": {"name": "x", "qty": 1},
                    },
                    {
                        "id": "S3",
                        "op": "update",
                        "table": "item",
                        "where": {"id": 1},
                        "increment": {"qty": 4, "row_version": 1},
                    },
                    {"id": "S4", "op": "commit"},
                ]
            ),
            "diff",
        )
        state = snapshot_core(record["initial_snapshot"])
        state = apply_changes(state, record["data_snapshot_diff"])
        for item in record["sequence_diff"]:
            state["sequences"][item["sequence"]] = item["after"]
        state["digest"] = snapshot_digest(state)
        self.assertEqual(state["tables"], record["final_snapshot"]["tables"])
        self.assertEqual(state["sequences"], record["final_snapshot"]["sequences"])
        self.assertEqual(state["digest"], record["final_snapshot"]["digest"])
        self.assertGreaterEqual(len(record["data_snapshot_diff"]), 4)
        self.assertTrue(
            all("column" in item and "pk" in item for item in record["data_snapshot_diff"])
        )

    def test_fixed_lock_compatibility_rules(self):
        row_s_1 = Lock("A", "t", normalize_key([1]), "S", 1, None)
        row_s_1_other = Lock("B", "t", normalize_key([1]), "S", 2, None)
        row_x_1 = Lock("B", "t", normalize_key([1]), "X", 3, None)
        row_s_2 = Lock("C", "t", normalize_key([2]), "S", 4, None)
        table_s = Lock("D", "t", None, "S", 5, None)
        table_x = Lock("E", "t", None, "X", 6, None)
        self.assertTrue(locks_compatible(row_s_1, row_s_1_other))
        self.assertFalse(locks_compatible(row_s_1, row_x_1))
        self.assertTrue(locks_compatible(row_s_1, row_s_2))
        self.assertTrue(locks_compatible(table_s, row_s_1))
        self.assertFalse(locks_compatible(table_s, row_x_1))
        self.assertFalse(locks_compatible(table_x, row_s_1))
        self.assertFalse(locks_compatible(table_s, table_x))

        manager = LockManager("TX")
        self.assertTrue(
            manager.try_acquire("TX", "t", [1], "X", step_id="s1")["granted"]
        )
        denied = manager.request_external(
            owner="OBS",
            table="t",
            key=[1],
            mode="X",
            step_id="s2",
            request_id="r1",
        )
        self.assertFalse(denied["granted"])
        released = manager.release_owner("TX", step_id="s3", reason="TEST")
        self.assertEqual(len(released), 1)
        self.assertEqual(len(manager.pending_requests()), 0)
        self.assertIn("OBS", manager.all_holders())


if __name__ == "__main__":
    unittest.main()
