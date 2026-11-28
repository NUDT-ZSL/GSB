from __future__ import annotations

import copy
import random
import tempfile
import unittest
from pathlib import Path

from property_samples.core import build_full_samples
from property_samples.engine import (
    append_event,
    load_workspace,
    recompute_workspace,
)
from property_samples.generator import generate_workspace
from property_samples.io_utils import read_json, read_jsonl
from property_samples.paths import PipelinePaths
from property_samples.verification import verify_workspace


def _signatures(samples: list[dict]) -> list[tuple]:
    return [
        (
            sample["sample_id"],
            sample["source_ticket_no"],
            sample["source_report_seq"],
            sample["window_start"],
            sample["window_end"],
            sample["content_hash"],
        )
        for sample in samples
    ]


class PipelineTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory(prefix="repair-pipeline-tests-")
        self.base = Path(self.temp.name)

    def tearDown(self) -> None:
        self.temp.cleanup()

    def _generate(self, name: str = "pipeline"):
        root = self.base / name
        generate_workspace(root)
        return root

    def test_generation_is_byte_deterministic(self) -> None:
        left = self._generate("left")
        right = self._generate("right")
        relative_files = [
            "inputs/tickets.jsonl",
            "inputs/ledger.jsonl",
            "inputs/events.jsonl",
            "batches/revision-0000.jsonl",
            "batches/latest.jsonl",
            "state/current.json",
        ]
        for relative in relative_files:
            self.assertEqual(
                (left / relative).read_bytes(),
                (right / relative).read_bytes(),
                relative,
            )
        first_batch = (left / "batches/latest.jsonl").read_bytes()
        generate_workspace(left)
        self.assertEqual((left / "batches/latest.jsonl").read_bytes(), first_batch)

    def test_reference_verification_and_required_errors(self) -> None:
        root = self._generate()
        result = recompute_workspace(root)
        self.assertGreater(result["counts"]["order_induced_samples"], 0)
        self.assertGreater(result["counts"]["regenerated_samples"], 0)
        self.assertGreater(result["counts"]["removed_samples"], 0)
        report = verify_workspace(root)
        self.assertEqual(report["status"], "pass")
        noop = recompute_workspace(root)
        self.assertEqual(noop["status"], "noop")
        self.assertEqual(verify_workspace(root)["status"], "pass")
        codes = {
            row["error_code"]
            for row in read_json(root / "reports/generation.json")["errors"]
        }
        self.assertTrue(
            {
                "E_MISSING_TIMESTAMP",
                "E_FACILITY_NOT_FOUND",
                "E_ZERO_MAINTENANCE_CYCLE",
            }.issubset(codes)
        )

    def test_baseline_can_be_verified_before_recompute(self) -> None:
        root = self._generate()
        self.assertEqual(verify_workspace(root)["status"], "pass")

    def test_status_backfill_changes_only_direct_sample(self) -> None:
        root = self._generate()
        initial = read_json(root / "state/initial.json")
        events = read_jsonl(root / "inputs/events.jsonl")
        event = next(row for row in events if row["kind"] == "ticket_status")
        result = recompute_workspace(root, event_ids=[event["event_id"]])
        self.assertEqual(result["status"], "committed")
        self.assertEqual(result["counts"]["direct_hash_changes"], 1)
        self.assertEqual(result["counts"]["order_induced_samples"], 0)
        self.assertEqual(len(result["closure"]["direct_sample_ids"]), 1)

        final = read_json(root / "state/current.json")
        old_hashes = {
            row["sample_id"]: row["content_hash"] for row in initial["samples"]
        }
        new_hashes = {
            row["sample_id"]: row["content_hash"] for row in final["samples"]
        }
        changed = {
            sample_id
            for sample_id in old_hashes
            if old_hashes[sample_id] != new_hashes[sample_id]
        }
        self.assertEqual(changed, set(result["closure"]["direct_sample_ids"]))
        self.assertEqual(verify_workspace(root)["status"], "pass")

    def test_ledger_update_builds_facility_closure(self) -> None:
        root = self._generate()
        events = read_jsonl(root / "inputs/events.jsonl")
        event = next(row for row in events if row["kind"] == "ledger_version")
        result = recompute_workspace(root, event_ids=[event["event_id"]])
        self.assertEqual(result["status"], "committed")
        self.assertEqual(
            result["closure"]["affected_facilities"],
            [event["facility_id"]],
        )
        self.assertGreater(result["counts"]["direct_hash_changes"], 0)
        self.assertEqual(
            result["closure"]["affected_buildings"],
            sorted(
                set(
                    result["closure"]["facility_to_buildings"][
                        event["facility_id"]
                    ]
                )
            ),
        )
        self.assertEqual(verify_workspace(root)["status"], "pass")

    def test_duplicate_rows_and_shuffled_inputs_do_not_change_samples(self) -> None:
        root = self._generate()
        workspace = load_workspace(root)
        baseline = build_full_samples(workspace["tickets"], workspace["ledger"])
        expected = _signatures(baseline["samples"])

        duplicated_tickets = list(workspace["tickets"]) + [
            copy.deepcopy(workspace["tickets"][0])
        ]
        duplicated = build_full_samples(duplicated_tickets, workspace["ledger"])
        self.assertEqual(_signatures(duplicated["samples"]), expected)

        rng = random.Random(91)
        shuffled_tickets = copy.deepcopy(workspace["tickets"])
        shuffled_ledger = copy.deepcopy(workspace["ledger"])
        rng.shuffle(shuffled_tickets)
        rng.shuffle(shuffled_ledger)
        shuffled = build_full_samples(shuffled_tickets, shuffled_ledger)
        self.assertEqual(_signatures(shuffled["samples"]), expected)

    def test_invalid_tickets_do_not_change_valid_sample_hashes(self) -> None:
        root = self._generate()
        workspace = load_workspace(root)
        baseline = build_full_samples(workspace["tickets"], workspace["ledger"])
        error_lines = {row["source_line"] for row in baseline["errors"]}
        valid_tickets = [
            ticket
            for line_no, ticket in enumerate(workspace["tickets"], start=1)
            if line_no not in error_lines
        ]
        filtered = build_full_samples(valid_tickets, workspace["ledger"])
        self.assertEqual(
            [(row["sample_id"], row["content_hash"]) for row in baseline["samples"]],
            [(row["sample_id"], row["content_hash"]) for row in filtered["samples"]],
        )

    def test_interrupted_resume_is_byte_identical_to_one_shot(self) -> None:
        resumed_root = self._generate("resumed")
        one_shot_root = self._generate("one-shot")
        first = recompute_workspace(resumed_root, stop_after_batches=1)
        self.assertEqual(first["status"], "interrupted")
        progress = read_json(resumed_root / "reports/recompute_progress.json")
        self.assertEqual(progress["status"], "interrupted")
        self.assertGreaterEqual(progress["committed_batches_total"], 1)

        resumed = recompute_workspace(resumed_root, resume=True)
        self.assertEqual(resumed["status"], "committed")
        self.assertGreaterEqual(
            resumed["resume"]["skipped_committed_batches_at_start"], 1
        )
        one_shot = recompute_workspace(one_shot_root)
        self.assertEqual(one_shot["status"], "committed")

        self.assertEqual(
            (resumed_root / "batches/latest.jsonl").read_bytes(),
            (one_shot_root / "batches/latest.jsonl").read_bytes(),
        )
        self.assertEqual(
            (resumed_root / "state/current.json").read_bytes(),
            (one_shot_root / "state/current.json").read_bytes(),
        )
        self.assertFalse(
            PipelinePaths.from_root(resumed_root).session_checkpoint.exists()
        )
        self.assertEqual(verify_workspace(resumed_root)["status"], "pass")

    def test_custom_status_and_ledger_events_can_be_injected(self) -> None:
        root = self._generate()
        workspace = load_workspace(root)
        initial = build_full_samples(workspace["tickets"], workspace["ledger"])
        scheduled_tickets = {
            (event.get("ticket_no"), event.get("report_seq"))
            for event in workspace["events"]
            if event.get("kind") == "ticket_status"
        }
        sample = next(
            row
            for row in initial["samples"]
            if (row["source_ticket_no"], row["source_report_seq"])
            not in scheduled_tickets
            and row["facility_id"] != "FAC-001"
        )
        latest = max(
            (
                row
                for row in workspace["ledger"]
                if row["facility_id"] == "FAC-001"
            ),
            key=lambda row: row["version"],
        )
        ledger_event = {
            "event_id": "EVT-CUSTOM-LEDGER",
            "kind": "ledger_version",
            "effective_at": "2025-05-01T00:00:00",
            "facility_id": "FAC-001",
            "new_version": {
                "version": int(latest["version"]) + 1,
                "effective_from": "2025-05-01T00:00:00",
                "effective_to": None,
                "building_id": latest["building_id"],
                "room_no": latest["room_no"],
                "facility_type": latest["facility_type"],
                "maintenance_cycle_days": 60,
                "maintenance_records": [],
            },
        }
        status_event = {
            "event_id": "EVT-CUSTOM-STATUS",
            "kind": "ticket_status",
            "effective_at": "2025-10-15T10:00:00",
            "ticket_no": sample["source_ticket_no"],
            "report_seq": sample["source_report_seq"],
            "patch": {
                "status": "closed",
                "resolution": "manual_backfill",
                "duration_minutes": 80,
            },
        }
        append_event(root, ledger_event)
        append_event(root, status_event)
        result = recompute_workspace(root)
        self.assertEqual(result["status"], "committed")
        self.assertGreater(result["counts"]["direct_hash_changes"], 1)
        self.assertEqual(verify_workspace(root)["status"], "pass")


if __name__ == "__main__":
    unittest.main()
