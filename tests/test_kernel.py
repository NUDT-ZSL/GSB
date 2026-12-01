from __future__ import annotations

import copy
import os
import tempfile
import unittest

from field_migration.engine import execute_plan, load_state, resume_plan
from field_migration.errors import ValidationError
from field_migration.generator import generate_scenario
from field_migration.model import stable_json
from field_migration.payload import install_virtual_payload
from field_migration.planner import build_plan
from field_migration.reporting import build_report
from field_migration.validation import validate_scenario


class ValidationTests(unittest.TestCase):
    def test_business_codes_reject_whole_document(self) -> None:
        scenario = generate_scenario(3)
        cases = [
            ("FM-1001", "DUPLICATE_CHUNK_ID", self._duplicate_id),
            ("FM-1002", "INVALID_CHUNK_SIZE", self._bad_size),
            ("FM-1003", "INVALID_CHECKSUM", self._bad_checksum),
            ("FM-1004", "ORPHAN_TERMINAL", self._orphan_terminal),
            ("FM-1005", "INVALID_NODE_CAPACITY", self._bad_capacity),
        ]
        for code, business_code, mutate in cases:
            with self.subTest(code=code):
                damaged = copy.deepcopy(scenario)
                mutate(damaged)
                with self.assertRaises(ValidationError) as context:
                    validate_scenario(damaged)
                issues = context.exception.issues
                self.assertIn(code, {item["code"] for item in issues})
                self.assertIn(
                    business_code,
                    {item["business_code"] for item in issues},
                )

    @staticmethod
    def _duplicate_id(scenario: dict) -> None:
        scenario["chunks"].append(copy.deepcopy(scenario["chunks"][0]))

    @staticmethod
    def _bad_size(scenario: dict) -> None:
        scenario["chunks"][0]["size_bytes"] = 0

    @staticmethod
    def _bad_checksum(scenario: dict) -> None:
        scenario["chunks"][0]["checksum"] = "md5:deadbeef"

    @staticmethod
    def _orphan_terminal(scenario: dict) -> None:
        scenario["chunks"][0]["terminal_id"] = "term-does-not-exist"

    @staticmethod
    def _bad_capacity(scenario: dict) -> None:
        scenario["nodes"][0]["capacity_bytes"] = -1


class PlanningTests(unittest.TestCase):
    def test_priorities_are_sorted_and_ties_use_chunk_id(self) -> None:
        checksum = "sha256:" + install_virtual_payload("tie-a", 500_000)
        scenario = {
            "schema_version": 1,
            "timeline_start": "2026-01-01T00:00:00Z",
            "chunks": [
                {
                    "id": uuid,
                    "terminal_id": "term",
                    "node_id": "source",
                    "size_bytes": 500_000,
                    "duration_seconds": 600,
                    "checksum": checksum,
                }
                for uuid in ("tie-b", "tie-a")
            ],
            "nodes": [
                {"id": "source", "capacity_bytes": 1_000_000},
                {"id": "target", "capacity_bytes": 2_000_000},
            ],
            "terminals": [{"id": "term"}],
            "bandwidth": {
                "uplink_limit_bps": 1_000_000,
                "upload_usage_bps": [0, 0, 0],
                "batch_seconds": 10,
            },
            "events": [],
        }
        plan = build_plan(scenario)
        records = plan["priority_order"]
        self.assertEqual(
            [record["chunk_id"] for record in records],
            ["tie-a", "tie-b"],
        )
        self.assertEqual(records[0]["urgency_score"], records[1]["urgency_score"])

    def test_plan_is_deterministic_and_obeys_limits(self) -> None:
        first = build_plan(generate_scenario(42))
        second = build_plan(generate_scenario(42))
        self.assertEqual(stable_json(first), stable_json(second))
        self.assertEqual(
            stable_json(generate_scenario(42)),
            stable_json(generate_scenario(42)),
        )
        for batch in first["batches"]:
            self.assertLessEqual(
                batch["upload_usage_bps"] + batch["migration_limit_bps"],
                batch["uplink_limit_bps"],
            )
            self.assertTrue(batch["limit_check"]["within_limit"])
        for node in first["capacity_report"].values():
            if node["incoming_planned_bytes"]:
                self.assertTrue(node["within_current_capacity"])
            self.assertGreaterEqual(node["projected_used_bytes"], 0)

    def test_zero_available_bandwidth_is_zero_not_negative(self) -> None:
        chunk_id = "zero-budget"
        scenario = {
            "schema_version": 1,
            "chunks": [
                {
                    "id": chunk_id,
                    "terminal_id": "term",
                    "node_id": "source",
                    "size_bytes": 600,
                    "duration_seconds": 60,
                    "checksum": "sha256:" + install_virtual_payload(chunk_id, 600),
                }
            ],
            "nodes": [
                {"id": "source", "capacity_bytes": 1000},
                {"id": "target", "capacity_bytes": 1000},
            ],
            "terminals": [{"id": "term"}],
            "bandwidth": {
                "uplink_limit_bps": 1000,
                "upload_usage_bps": [1000],
                "batch_seconds": 1,
            },
            "events": [],
        }
        plan = build_plan(scenario)
        self.assertEqual(plan["batches"], [])
        self.assertEqual(plan["summary"]["zero_bandwidth_samples"], 1)
        decision = plan["bandwidth_decisions"][0]
        self.assertEqual(decision["available_bps"], 0)
        self.assertEqual(decision["migration_limit_bps"], 0)
        self.assertTrue(decision["zero_bandwidth"])
        record = plan["priority_order"][0]
        self.assertEqual(record["candidate_status"], "deferred")
        self.assertEqual(record["reason_code"], "ZERO_AVAILABLE_BANDWIDTH")


class ExecutionTests(unittest.TestCase):
    def test_interruption_resumes_without_retransmitting_completed_chunks(self) -> None:
        scenario = generate_scenario(42)
        plan = build_plan(scenario)
        planned_bytes = sum(batch["planned_bytes"] for batch in plan["batches"])
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "state.json")
            first = execute_plan(
                scenario,
                plan,
                state_path,
                interrupt_after_bytes=2_000_000,
            )
            self.assertEqual(first["status"], "interrupted")
            first_state = load_state(state_path)
            completed_after_first = set(first_state["completed_chunks"])
            self.assertTrue(completed_after_first)
            self.assertTrue(
                any(
                    0 < item["confirmed_bytes"] < item["size_bytes"]
                    for item in first_state["chunks"].values()
                    if not item["completed"]
                )
            )

            second = resume_plan(scenario, plan, state_path)
            final_state = load_state(state_path)
            self.assertEqual(second["status"], "complete")
            self.assertGreaterEqual(
                second["summary"]["skipped_completed_chunks"],
                len(completed_after_first),
            )
            for chunk_id in completed_after_first:
                self.assertEqual(final_state["chunks"][chunk_id]["attempts"], 1)
            self.assertTrue(
                all(
                    item["completed"] and item["checksum_status"] == "verified"
                    for item in final_state["chunks"].values()
                )
            )
            self.assertEqual(final_state["transferred_total_bytes"], planned_bytes)

    def test_checksum_mismatch_is_failed_and_resumed(self) -> None:
        scenario = generate_scenario(7)
        plan = build_plan(scenario)
        target_chunk = plan["batches"][0]["chunk_ids"][0]
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "state.json")
            first = execute_plan(
                scenario,
                plan,
                state_path,
                corrupt_chunk=target_chunk,
            )
            self.assertEqual(first["status"], "checksum_failed")
            damaged = next(
                item for item in first["chunks"] if item["chunk_id"] == target_chunk
            )
            self.assertEqual(damaged["checksum_status"], "mismatch")
            self.assertEqual(damaged["confirmed_bytes"], 0)
            report = build_report(scenario, plan, load_state(state_path))
            incomplete = next(
                item
                for item in report["incomplete_chunks"]
                if item["chunk_id"] == target_chunk
            )
            self.assertEqual(incomplete["reason_code"], "CHECKSUM_MISMATCH")
            self.assertEqual(incomplete["resume_from_byte"], 0)

            second = resume_plan(scenario, plan, state_path)
            self.assertEqual(second["status"], "complete")
            repaired = next(
                item for item in second["chunks"] if item["chunk_id"] == target_chunk
            )
            self.assertEqual(repaired["attempts"], 2)
            self.assertEqual(repaired["checksum_status"], "verified")
            self.assertTrue(repaired["completed"])

    def test_events_revise_only_affected_source_batches(self) -> None:
        scenario = generate_scenario(42)
        plan = build_plan(scenario)
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "state.json")
            result = execute_plan(scenario, plan, state_path)
            self.assertEqual(result["status"], "complete")
            self.assertTrue(result["revisions"])
            revised_ids = {
                revision["batch_id"]
                for event in result["revisions"]
                for revision in event["batch_limit_revisions"]
            }
            self.assertTrue(revised_ids)
            for event in result["revisions"]:
                affected = set(event["affected_nodes"])
                for revision in event["batch_limit_revisions"]:
                    self.assertIn(revision["source_node_id"], affected)
            original = {batch["id"]: batch for batch in plan["batches"]}
            for batch in result["batches"]:
                if batch["id"] not in revised_ids:
                    self.assertEqual(
                        batch["migration_limit_bps"],
                        original[batch["id"]]["migration_limit_bps"],
                    )
                    self.assertEqual(
                        batch["upload_usage_bps"],
                        original[batch["id"]]["upload_usage_bps"],
                    )

    def test_report_has_reason_for_every_incomplete_chunk(self) -> None:
        scenario = generate_scenario(42)
        plan = build_plan(scenario)
        with tempfile.TemporaryDirectory() as directory:
            state_path = os.path.join(directory, "state.json")
            execute_plan(scenario, plan, state_path, interrupt_after_bytes=1_000_000)
            report = build_report(scenario, plan, load_state(state_path))
            self.assertEqual(report["status"], "interrupted")
            self.assertTrue(report["incomplete_chunks"])
            self.assertTrue(
                all(
                    item["reason_code"] and item["reason"]
                    for item in report["incomplete_chunks"]
                )
            )
            self.assertTrue(report["resume_plan"]["batch_count"] > 0)


if __name__ == "__main__":
    unittest.main()

