from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from ticket_kernel.cascades import CascadeCatalog, load_cascades
from ticket_kernel.engine import Kernel
from ticket_kernel.generator import (
    build_events_document,
    generate_sample,
)
from ticket_kernel.schema import build_schema, load_json, load_schema


ROOT = Path(__file__).resolve().parents[1]


class SampleReportTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.tempdir = tempfile.TemporaryDirectory()
        cls.sample_dir = Path(cls.tempdir.name) / "samples"
        cls.paths = generate_sample(cls.sample_dir, seed=20261129)
        cls.schema = load_schema(schema_path=cls.paths["schema"])
        cls.cascades = load_cascades(load_json(cls.paths["cascades"]), cls.schema)
        cls.events_document = load_json(cls.paths["events"])
        cls.kernel = Kernel(cls.schema, cls.cascades, snapshot_policy="key")
        cls.report = cls.kernel.run(cls.events_document)
        cls.events = {event["event_id"]: event for event in cls.report["events"]}

    @classmethod
    def tearDownClass(cls) -> None:
        cls.kernel.close()
        cls.tempdir.cleanup()

    def test_dependency_graph_is_delete_safe_and_reports_self_reference(self) -> None:
        graph = self.report["schema"]["dependency_graph"]
        order = graph["topological_order"]
        self.assertLess(order.index("ticket"), order.index("order"))
        self.assertLess(order.index("ticket"), order.index("seat"))
        self.assertLess(order.index("refund_application"), order.index("ticket"))
        self.assertEqual(graph["reverse_topological_order"], list(reversed(order)))
        self.assertTrue(graph["self_references"])
        self.assertTrue(any(group["kind"] == "self-reference" for group in graph["cycle_groups"]))

    def test_all_actions_and_timings_are_declared(self) -> None:
        actions = self.report["schema"]["action_matrix"]["actions_present"]
        timings = self.report["schema"]["action_matrix"]["timings_present"]
        self.assertEqual(actions, ["CASCADE", "NO ACTION", "RESTRICT", "SET NULL"])
        self.assertEqual(timings, ["DEFERRED", "IMMEDIATE"])

    def test_close_cascades_in_declared_topological_order(self) -> None:
        close = self.events["E016"]
        self.assertEqual(close["transaction_status"], "COMMITTED")
        steps = [change["origin"]["step"] for change in close["cascade_changes"]]
        self.assertEqual(steps[0], "close_refunds")
        self.assertEqual(steps[1], "void_tickets")
        self.assertEqual(steps[2], "void_tickets")
        self.assertEqual(steps[3], "release_seats")
        self.assertEqual(steps[4], "release_seats")
        rule = self.report["cascade_plan"]["rules"][0]
        self.assertTrue(rule["topology_respected"])
        keys = [
            (
                change["origin"].get("step"),
                change["table"],
                tuple(change["pk"].items()),
            )
            for change in close["cascade_changes"]
        ]
        self.assertEqual(len(keys), len(set(keys)))
        state = {
            "refund": self.kernel.db.get("refund_application", {"id": "R1"}),
            "t1": self.kernel.db.get("ticket", {"id": "T1"}),
            "t2": self.kernel.db.get("ticket", {"id": "T2"}),
            "a1": self.kernel.db.get("seat", {"id": "SEAT-S1-A1"}),
            "a2": self.kernel.db.get("seat", {"id": "SEAT-S1-A2"}),
        }
        self.assertEqual(state["refund"]["status"], "CLOSED")
        self.assertEqual(state["t1"]["status"], "VOID")
        self.assertEqual(state["t2"]["status"], "VOID")
        self.assertEqual(state["a1"]["status"], "RELEASED")
        self.assertEqual(state["a2"]["status"], "RELEASED")

    def test_checkin_is_read_only_and_keeps_existing_rows(self) -> None:
        for event_id in ("E015", "E017", "E029", "E031"):
            event = self.events[event_id]
            verification = event["verification"]
            self.assertEqual(event["changes"], [])
            self.assertTrue(verification["checkin_table_unchanged"])
            self.assertTrue(verification["order_table_unchanged"])
            self.assertEqual(
                verification["checkin_rows_before"],
                verification["checkin_rows_after"],
            )
            self.assertEqual(
                verification["order_rows_before"],
                verification["order_rows_after"],
            )
        self.assertEqual(self.events["E015"]["decision"], "PASSED")
        self.assertEqual(self.events["E017"]["decision"], "REJECTED")
        self.assertEqual(self.events["E017"]["transaction_status"], "COMMITTED")

    def test_deferred_dangling_reference_rolls_back_at_commit(self) -> None:
        event = self.events["E020"]
        self.assertEqual(event["transaction_status"], "ROLLED_BACK")
        self.assertEqual(event["first_conflict"]["phase"], "COMMIT_CHECK")
        self.assertEqual(event["first_conflict"]["fk_id"], "fk_ticket_session")
        self.assertEqual(
            event["first_conflict"]["dangling_values"],
            {"id": "S-MISSING"},
        )
        self.assertEqual(event["commit_check"]["result"], "FAILED")
        self.assertTrue(event["attempted_changes"])
        self.assertEqual(event["changes"], [])
        ticket = self.kernel.db.get("ticket", {"id": "T3"})
        self.assertEqual(ticket["session_id"], "S1")
        self.assertEqual(event["state_hash_before"], event["state_hash_after"])

    def test_restrict_is_immediate_and_lists_protected_rows(self) -> None:
        event = self.events["E021"]
        self.assertEqual(event["transaction_status"], "ROLLED_BACK")
        conflict = event["first_conflict"]
        self.assertEqual(conflict["kind"], "PROTECTED_REFERENCE")
        self.assertEqual(conflict["phase"], "STATEMENT")
        self.assertEqual(conflict["action"], "RESTRICT")
        self.assertEqual(conflict["timing"], "IMMEDIATE")
        self.assertEqual(conflict["protected_records"][0]["table"], "session")
        self.assertEqual(conflict["protected_records"][0]["pk"], {"id": "S1"})
        self.assertEqual(event["attempted_changes"], [])
        self.assertIsNotNone(self.kernel.db.get("venue", {"id": "V1"}))

    def test_no_action_is_deferred_and_rejects_at_commit(self) -> None:
        event = self.events["E025"]
        self.assertEqual(event["transaction_status"], "ROLLED_BACK")
        conflict = event["first_conflict"]
        self.assertEqual(conflict["kind"], "FOREIGN_KEY")
        self.assertEqual(conflict["phase"], "COMMIT_CHECK")
        self.assertEqual(conflict["fk_id"], "fk_checkin_ticket")
        self.assertEqual(conflict["timing"], "DEFERRED")
        self.assertEqual(conflict["protected_records"][0]["pk"], {"id": "C2"})
        self.assertEqual(event["commit_check"]["result"], "FAILED")
        self.assertIsNotNone(self.kernel.db.get("ticket", {"id": "T4"}))
        self.assertIsNotNone(self.kernel.db.get("checkin", {"id": "C2"}))

    def test_set_null_and_cascade_actions_are_executed(self) -> None:
        set_null = self.events["E034"]
        self.assertEqual(set_null["transaction_status"], "COMMITTED")
        ticket_change = next(
            change for change in set_null["changes"] if change["table"] == "ticket"
        )
        self.assertEqual(ticket_change["origin"]["action"], "ON DELETE SET NULL")
        self.assertIsNone(ticket_change["after"]["seat_id"])
        self.assertIsNone(self.kernel.db.get("seat", {"id": "SEAT-S2-B2"}))

        cascade = self.events["E036"]
        self.assertEqual(cascade["transaction_status"], "COMMITTED")
        self.assertIsNone(self.kernel.db.get("order", {"id": "O4"}))
        self.assertIsNone(self.kernel.db.get("ticket", {"id": "T5"}))
        self.assertTrue(
            any(
                change["table"] == "ticket"
                and change["operation"] == "DELETE"
                and change["origin"]["action"] == "ON DELETE CASCADE"
                for change in cascade["changes"]
            )
        )

    def test_snapshots_carry_distinct_row_versions(self) -> None:
        snapshots = {snapshot["after_event_id"]: snapshot for snapshot in self.report["snapshots"]}
        pay_ticket = next(
            row
            for row in snapshots["E012"]["tables"]["ticket"]["rows"]
            if row["id"] == "T2"
        )
        close_ticket = next(
            row
            for row in snapshots["E016"]["tables"]["ticket"]["rows"]
            if row["id"] == "T2"
        )
        self.assertGreater(close_ticket["_version"], pay_ticket["_version"])
        self.assertNotEqual(
            snapshots["E012"]["state_hash"],
            snapshots["E016"]["state_hash"],
        )
        self.assertTrue(snapshots["E020"]["state_changed"] is False)

    def test_summaries_recompute_and_final_consistency(self) -> None:
        self.assertTrue(self.report["recompute"]["ok"])
        self.assertTrue(self.report["final_state"]["consistent"])
        self.assertEqual(self.report["final_state"]["foreign_key_violations"], [])
        self.assertEqual(self.report["final_state"]["sqlite_foreign_key_check"], [])
        self.assertEqual(self.report["event_totals"]["events_total"], 36)
        self.assertEqual(self.report["event_totals"]["rollbacks"], 3)
        o1 = next(row for row in self.report["summaries"]["by_order"] if row["order_id"] == "O1")
        self.assertEqual(o1["tickets_void"], 2)
        self.assertEqual(o1["refunds_closed"], 1)
        self.assertEqual(o1["seats_released"], 2)
        self.assertEqual(o1["checkin_attempts"], 2)
        self.assertEqual(o1["checkin_passed"], 1)
        self.assertEqual(o1["checkin_rejected"], 1)
        self.assertEqual(len(self.report["rejections"]), 5)
        self.assertEqual(len(self.report["rollbacks"]), 3)
        self.assertTrue(
            all(
                event["commit_check"]["result"] == "PASS"
                for event in self.report["events"]
                if event["transaction_status"] == "COMMITTED"
            )
        )


class SchemaAndCycleTests(unittest.TestCase):
    def test_no_action_immediate_rejects_before_commit(self) -> None:
        schema = build_schema(
            {
                "tables": [
                    {
                        "name": "parent",
                        "columns": [
                            {"name": "id", "type": "TEXT", "primary_key": True}
                        ],
                    },
                    {
                        "name": "child",
                        "columns": [
                            {"name": "id", "type": "TEXT", "primary_key": True},
                            {"name": "parent_id", "type": "TEXT"},
                        ],
                    },
                ],
                "foreign_keys": [
                    {
                        "id": "fk_child_parent",
                        "from_table": "child",
                        "from_columns": ["parent_id"],
                        "to_table": "parent",
                        "to_columns": ["id"],
                        "on_delete": "NO ACTION",
                        "on_update": "CASCADE",
                        "timing": "IMMEDIATE",
                    }
                ],
            }
        )
        kernel = Kernel(schema, CascadeCatalog(rules=()), snapshot_policy="none")
        try:
            report = kernel.run(
                {
                    "events": [
                        {
                            "id": "I1",
                            "type": "insert",
                            "data": {"table": "parent", "row": {"id": "P1"}},
                        },
                        {
                            "id": "I2",
                            "type": "insert",
                            "data": {
                                "table": "child",
                                "row": {"id": "C1", "parent_id": "P1"},
                            },
                        },
                        {
                            "id": "I3",
                            "type": "delete",
                            "data": {"table": "parent", "pk": {"id": "P1"}},
                        },
                    ]
                }
            )
            conflict = report["events"][-1]["first_conflict"]
            self.assertEqual(conflict["kind"], "PROTECTED_REFERENCE")
            self.assertEqual(conflict["phase"], "STATEMENT")
            self.assertEqual(conflict["timing"], "IMMEDIATE")
            self.assertIsNotNone(kernel.db.get("parent", {"id": "P1"}))
        finally:
            kernel.close()

    def test_cycle_delete_uses_guard_and_commits(self) -> None:
        document = {
            "tables": [
                {
                    "name": "a",
                    "columns": [
                        {"name": "id", "type": "TEXT", "primary_key": True},
                        {"name": "b_id", "type": "TEXT"},
                    ],
                },
                {
                    "name": "b",
                    "columns": [
                        {"name": "id", "type": "TEXT", "primary_key": True},
                        {"name": "a_id", "type": "TEXT"},
                    ],
                },
            ],
            "foreign_keys": [
                {
                    "id": "fk_a_b",
                    "from_table": "a",
                    "from_columns": ["b_id"],
                    "to_table": "b",
                    "to_columns": ["id"],
                    "on_delete": "CASCADE",
                    "on_update": "CASCADE",
                    "timing": "DEFERRED",
                },
                {
                    "id": "fk_b_a",
                    "from_table": "b",
                    "from_columns": ["a_id"],
                    "to_table": "a",
                    "to_columns": ["id"],
                    "on_delete": "CASCADE",
                    "on_update": "CASCADE",
                    "timing": "DEFERRED",
                },
            ],
        }
        schema = build_schema(document)
        kernel = Kernel(schema, CascadeCatalog(rules=()), snapshot_policy="none")
        try:
            report = kernel.run(
                {
                    "events": [
                        {
                            "id": "C1",
                            "type": "insert",
                            "data": {"table": "a", "row": {"id": "A1", "b_id": None}},
                        },
                        {
                            "id": "C2",
                            "type": "insert",
                            "data": {"table": "b", "row": {"id": "B1", "a_id": "A1"}},
                        },
                        {
                            "id": "C3",
                            "type": "update",
                            "data": {
                                "table": "a",
                                "pk": {"id": "A1"},
                                "values": {"b_id": "B1"},
                            },
                        },
                        {
                            "id": "C4",
                            "type": "delete",
                            "data": {"table": "a", "pk": {"id": "A1"}},
                        },
                    ]
                }
            )
            self.assertTrue(report["final_state"]["consistent"])
            self.assertEqual(kernel.db.rows("a"), [])
            self.assertEqual(kernel.db.rows("b"), [])
            delete_event = report["events"][-1]
            self.assertEqual(delete_event["transaction_status"], "COMMITTED")
            self.assertTrue(delete_event["deduplicated"])
        finally:
            kernel.close()

    def test_mutual_cycle_is_condensed_and_explained(self) -> None:
        document = {
            "tables": [
                {
                    "name": "a",
                    "columns": [
                        {"name": "id", "type": "TEXT", "primary_key": True},
                        {"name": "b_id", "type": "TEXT"},
                    ],
                },
                {
                    "name": "b",
                    "columns": [
                        {"name": "id", "type": "TEXT", "primary_key": True},
                        {"name": "a_id", "type": "TEXT"},
                    ],
                },
            ],
            "foreign_keys": [
                {
                    "id": "fk_a_b",
                    "from_table": "a",
                    "from_columns": ["b_id"],
                    "to_table": "b",
                    "to_columns": ["id"],
                    "on_delete": "NO ACTION",
                    "on_update": "CASCADE",
                    "timing": "DEFERRED",
                },
                {
                    "id": "fk_b_a",
                    "from_table": "b",
                    "from_columns": ["a_id"],
                    "to_table": "a",
                    "to_columns": ["id"],
                    "on_delete": "CASCADE",
                    "on_update": "NO ACTION",
                    "timing": "DEFERRED",
                },
            ],
        }
        schema = build_schema(document)
        self.assertIn("mutual-cycle", [group["kind"] for group in schema.graph.cycle_groups])
        group = next(group for group in schema.graph.cycle_groups if group["kind"] == "mutual-cycle")
        self.assertEqual(set(group["tables"]), {"a", "b"})
        self.assertEqual(schema.graph.components, [["a", "b"]])
        self.assertEqual(schema.graph.topological_order, ["a", "b"])
        self.assertTrue(schema.graph.notes)

    def test_separate_tables_and_foreign_key_files(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            paths = generate_sample(tempdir)
            schema = load_schema(
                tables_path=paths["tables"],
                foreign_keys_path=paths["foreign_keys"],
            )
            self.assertEqual(len(schema.foreign_keys), 11)
            self.assertEqual(schema.tables["ticket"].primary_key, ["id"])

    def test_sample_events_are_reproducible_for_fixed_seed(self) -> None:
        first = build_events_document(20261129)
        second = build_events_document(20261129)
        other = build_events_document(7)
        self.assertEqual(first, second)
        self.assertNotEqual(first, other)


class CliTests(unittest.TestCase):
    def test_cli_writes_same_json_to_file_and_stdout(self) -> None:
        with tempfile.TemporaryDirectory() as tempdir:
            sample_dir = Path(tempdir) / "samples"
            generate_sample(sample_dir)
            output = Path(tempdir) / "result.json"
            command = [
                sys.executable,
                "-m",
                "ticket_kernel.cli",
                "run",
                "--schema",
                str(sample_dir / "schema.json"),
                "--events",
                str(sample_dir / "events.json"),
                "--cascades",
                str(sample_dir / "cascades.json"),
                "--output",
                str(output),
            ]
            completed = subprocess.run(
                command,
                cwd=ROOT,
                text=True,
                capture_output=True,
                check=True,
            )
            self.assertEqual(completed.stdout, output.read_text(encoding="utf-8"))
            payload = json.loads(output.read_text(encoding="utf-8"))
            self.assertTrue(payload["final_state"]["consistent"])
            self.assertTrue(payload["recompute"]["ok"])


if __name__ == "__main__":
    unittest.main()
