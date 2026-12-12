from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from oral_archive.engine import run_pipeline
from oral_archive.discovery import InputPaths
from oral_archive.verifier import verify_run


def write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8") as handle:
        for row in rows:
            handle.write(json.dumps(row, ensure_ascii=False) + "\n")


class OralArchiveTests(unittest.TestCase):
    def test_handcrafted_rules_and_query_distinction(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            data = root / "input"
            out = root / "output"
            data.mkdir()

            write_jsonl(data / "sessions.jsonl", [
                {
                    "session_id": "S1", "object_key": "obj/S1", "terminal_id": "T-Q",
                    "created_at": 0, "declared_shard_count": 2, "declared_target_bytes": 300,
                    "shard_start": 1,
                },
                {
                    "session_id": "S2", "object_key": "obj/S2", "terminal_id": "T-Q",
                    "created_at": 0, "declared_shard_count": 1, "declared_target_bytes": 10,
                    "shard_start": 1,
                },
                {
                    "session_id": "S3", "object_key": "obj/S3", "terminal_id": "T-Q",
                    "created_at": 0, "declared_shard_count": 1, "declared_target_bytes": 20,
                    "shard_start": 1,
                },
                {
                    "session_id": "S4", "object_key": "obj/S4", "terminal_id": "T-Q",
                    "created_at": 0, "declared_shard_count": 1, "declared_target_bytes": 5,
                    "shard_start": 1,
                },
            ])
            write_jsonl(data / "shard_events.jsonl", [
                {"event_id": "E1-OLD", "session_id": "S1", "shard_no": 1, "size_bytes": 100,
                 "arrived_at": 10, "sequence": 1, "content_hash": "old"},
                {"event_id": "E1-LAST", "session_id": "S1", "shard_no": 1, "size_bytes": 120,
                 "arrived_at": 20, "sequence": 2, "content_hash": "last"},
                {"event_id": "E2", "session_id": "S1", "shard_no": 2, "size_bytes": 180,
                 "arrived_at": 30, "sequence": 3, "content_hash": "shard2"},
                {"event_id": "E-OOR", "session_id": "S1", "shard_no": 3, "size_bytes": 50,
                 "arrived_at": 40, "sequence": 4, "content_hash": "oor"},
                {"event_id": "E-BOUND", "session_id": "S2", "shard_no": 1, "size_bytes": 10,
                 "arrived_at": 900, "sequence": 5, "content_hash": "boundary"},
                {"event_id": "E-ACTIVE", "session_id": "S3", "shard_no": 1, "size_bytes": 20,
                 "arrived_at": 950, "sequence": 6, "content_hash": "active"},
                {"event_id": "E-ABORT", "session_id": "S4", "shard_no": 1, "size_bytes": 5,
                 "arrived_at": 90, "sequence": 7, "content_hash": "abort"},
            ])
            write_jsonl(data / "requests.jsonl", [
                {"request_id": "REQ-ABORT-S4", "session_id": "S4", "request_type": "abort_request",
                 "requested_at": 100, "sequence": 1},
                {"request_id": "REQ-MERGE-S4-LATE", "session_id": "S4", "request_type": "merge_commit",
                 "requested_at": 100, "sequence": 2},
                {"request_id": "REQ-MERGE-S1", "session_id": "S1", "request_type": "merge_commit",
                 "requested_at": 30, "sequence": 3},
            ])
            (data / "expiry_config.json").write_text(json.dumps({
                "time_unit": "seconds",
                "idle_timeout_seconds": 100,
                "cutoff_time": 1000,
                "boundary": "gte",
                "shard_start": 1,
            }), encoding="utf-8")
            write_jsonl(data / "existing_objects.jsonl", [
                {"object_key": "old/obj", "bytes": 999, "status": "finished"}
            ])

            paths = InputPaths(
                sessions=data / "sessions.jsonl",
                shards=data / "shard_events.jsonl",
                requests=data / "requests.jsonl",
                config=data / "expiry_config.json",
                existing=data / "existing_objects.jsonl",
                input_dir=data,
            )
            result = run_pipeline(paths, out)
            report = verify_run(out)
            self.assertTrue(report["ok"], json.dumps(report["failed_checks"], ensure_ascii=False, indent=2))

            decisions = {
                row["session_id"]: row
                for row in map(json.loads, (out / "decision_ledger.jsonl").read_text(encoding="utf-8").splitlines())
            }
            self.assertEqual(decisions["S1"]["final_status"], "merged")
            self.assertTrue(decisions["S1"]["composition_matches_declared_bytes"])
            self.assertEqual(decisions["S1"]["decision_basis"]["completing_shard_no"], 2)
            self.assertEqual(decisions["S1"]["decision_basis"]["completing_event_sequence"], 3)
            self.assertEqual(decisions["S2"]["final_status"], "reclaimed")
            self.assertTrue(decisions["S2"]["expiry_candidate_by_arrival"])
            self.assertEqual(decisions["S3"]["final_status"], "in_progress")
            self.assertEqual(decisions["S4"]["final_status"], "aborted")
            self.assertEqual(decisions["S4"]["decisive_request"]["request_id"], "REQ-ABORT-S4")

            composition = [
                json.loads(line)
                for line in (out / "composition_shards.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            s1_composition = {row["shard_no"]: row for row in composition if row["session_id"] == "S1"}
            self.assertEqual(set(s1_composition), {1, 2})
            self.assertEqual(s1_composition[1]["event_id"], "E1-LAST")
            self.assertEqual(s1_composition[1]["content_hash"], "last")

            dispositions = [
                json.loads(line)
                for line in (out / "dispositions.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            disposition_ids = {row["event_id"] for row in dispositions}
            self.assertEqual(disposition_ids, {"E1-OLD", "E-OOR"})
            self.assertEqual({row["disposition_type"] for row in dispositions},
                             {"duplicate_same_shard_loser", "out_of_range_shard"})

            reclaim = [
                json.loads(line)
                for line in (out / "reclaimed_shards.jsonl").read_text(encoding="utf-8").splitlines()
            ]
            self.assertEqual({row["event_id"] for row in reclaim}, {"E-BOUND"})

            from oral_archive.engine import query_terminal_view

            known = query_terminal_view(out, "T-Q")
            self.assertTrue(known["terminal_known"])
            self.assertEqual(known["matched_session_count"], 4)
            self.assertEqual(known["reclaimed_session_count"], 1)
            self.assertEqual(known["reclaimed_bytes"], 10)
            self.assertEqual(known["in_progress_session_count"], 1)
            self.assertEqual(known["in_progress_received_bytes"], 20)

            empty = query_terminal_view(
                out, "T-Q",
                "2020-01-01T00:00:00+00:00",
                "2020-01-01T00:01:00+00:00",
            )
            self.assertTrue(empty["terminal_known"])
            self.assertTrue(empty["empty_interval"])
            self.assertEqual(empty["result_kind"], "empty_interval")

            unknown = query_terminal_view(out, "T-DOES-NOT-EXIST")
            self.assertFalse(unknown["terminal_known"])
            self.assertEqual(unknown["result_kind"], "unknown_terminal")

    def test_generated_smoke_pipeline_and_cli(self) -> None:
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            dataset = root / "data"
            output = root / "out"
            generated = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "generate", "--preset", "smoke", "--out", str(dataset)],
                cwd=ROOT, check=True, capture_output=True, text=True,
            )
            self.assertIn('"event_count": 6000', generated.stdout)
            ran = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "run", "--input-dir", str(dataset),
                 "--output-dir", str(output)],
                cwd=ROOT, check=True, capture_output=True, text=True,
            )
            verified = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "verify", "--output-dir", str(output)],
                cwd=ROOT, check=True, capture_output=True, text=True,
            )
            self.assertIn('"verification_ok": true', verified.stdout)
            query = subprocess.run(
                [sys.executable, str(ROOT / "main.py"), "query", "--output-dir", str(output),
                 "--terminal", "T-0001"],
                cwd=ROOT, check=True, capture_output=True, text=True,
            )
            self.assertIn('"terminal_known": true', query.stdout)


if __name__ == "__main__":
    unittest.main()
