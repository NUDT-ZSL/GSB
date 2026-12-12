from __future__ import annotations

import tempfile
import unittest
import json
from pathlib import Path

from app.engine import process_run
from app.parsing import parse_submission_object, parse_uploaded_files
from app.reporting import write_result_files
from app.storage import (
    connect,
    create_run,
    init_db,
    query_inconsistencies,
    segment_summaries,
)


ROOT = Path(__file__).resolve().parent.parent


class InspectionServiceTests(unittest.TestCase):
    def test_single_wrapped_json_file_is_split_by_kind(self):
        payload = {
            "replicas": [{
                "replica_id": "r1",
                "vram_budget_gb": 8,
                "max_concurrency": 4,
            }],
            "artifacts": [{
                "artifact_id": "a1",
                "version": "v1",
                "size_mb": 1024,
                "vram_gb": 2,
                "shard_count": 4,
                "available_shards": 4,
                "checksum": "x",
                "checksum_actual": "x",
            }],
            "requests": [{
                "request_id": "q1",
                "segment_id": "s1",
                "terminal_id": "t1",
                "fragment_size_mb": 2,
                "arrival": 0.0,
                "deadline_s": 1.0,
            }],
            "events": [],
        }
        inputs = parse_uploaded_files([
            ("batch.json", json.dumps(payload).encode("utf-8"))
        ])
        self.assertEqual(len(inputs.replicas), 1)
        self.assertEqual(inputs.replicas[0].vram_budget_mb, 8192)
        self.assertEqual(inputs.artifacts[0].vram_mb, 2048)
        self.assertEqual(inputs.requests[0].size_bytes, 2 * 1024**2)

    def test_event_version_names_resolve_to_artifact_ids(self):
        inputs = parse_submission_object({
            "replicas": [{"replica_id": "r1", "vram_budget_mb": 4096}],
            "artifacts": [
                {"artifact_id": "a0", "version": "v0", "vram_mb": 1000, "initial": True},
                {"artifact_id": "a1", "version": "v1", "vram_mb": 1000},
            ],
            "requests": [{
                "request_id": "q1",
                "segment_id": "s1",
                "terminal_id": "t1",
                "size_bytes": 1,
                "arrival": 1.0,
            }],
            "events": [{
                "replica_id": "r1",
                "event_type": "swap",
                "start": 1.0,
                "end": 2.0,
                "from_version": "v0",
                "to_version": "v1",
            }],
        })
        self.assertEqual(inputs.events[0].old_artifact_id, "a0")
        self.assertEqual(inputs.events[0].new_artifact_id, "a1")

    def _run(self, artifacts, events, request_count=240):
        replicas = [
            {
                "replica_id": f"r{index}",
                "resource_pool": "pool",
                "vram_budget_mb": 4096,
                "max_concurrency": 4,
            }
            for index in range(1, 4)
        ]
        requests = [
            {
                "request_id": f"q{index:05d}",
                "segment_id": f"s{index % 12}",
                "terminal_id": f"t{index % 5}",
                "size_bytes": 1_000_000 + index * 1000,
                "arrival": index / 20.0,
                "deadline_s": 2.0,
            }
            for index in range(request_count)
        ]
        inputs = parse_submission_object({
            "replicas": replicas,
            "artifacts": artifacts,
            "requests": requests,
            "events": events,
        })
        temp = tempfile.TemporaryDirectory(dir=ROOT, prefix=".test-")
        root = Path(temp.name)
        db_path = root / "inspection.db"
        result_dir = root / "run"
        result_dir.mkdir()
        init_db(db_path)
        run_id = "test"
        conn = connect(db_path)
        try:
            create_run(conn, run_id, len(inputs.requests), str(result_dir), inputs.warnings)
        finally:
            conn.close()
        metrics = process_run(db_path, result_dir, run_id, inputs, batch_size=50)
        summary = write_result_files(db_path, run_id, result_dir)
        conn = connect(db_path)
        try:
            segments = segment_summaries(conn, run_id)
            inconsistencies = query_inconsistencies(conn, run_id, limit=1000)
        finally:
            conn.close()
        self.addCleanup(temp.cleanup)
        return inputs, metrics, segments, inconsistencies, summary

    def _artifacts(self, invalid_new=False):
        return [
            {
                "artifact_id": "a0",
                "version": "v0",
                "size_bytes": 1024**3,
                "vram_mb": 1000,
                "shard_count": 8,
                "available_shards": 8,
                "checksum": "sha256:ok0",
                "checksum_actual": "sha256:ok0",
                "initial": True,
            },
            {
                "artifact_id": "a1",
                "version": "v1",
                "size_bytes": 1024**3,
                "vram_mb": 1200,
                "shard_count": 8,
                "available_shards": 6 if invalid_new else 8,
                "checksum": "sha256:ok1",
                "checksum_actual": "sha256:bad1" if invalid_new else "sha256:ok1",
            },
        ]

    def _events(self):
        events = []
        for index in range(1, 4):
            events.extend([
                {
                    "replica_id": f"r{index}",
                    "event_type": "swap_start",
                    "time": 5.0,
                    "from_artifact": "a0",
                    "to_artifact": "a1",
                },
                {
                    "replica_id": f"r{index}",
                    "event_type": "swap_end",
                    "time": 6.0,
                    "from_artifact": "a0",
                    "to_artifact": "a1",
                    "status": "success",
                },
            ])
        return events

    def test_valid_swap_has_unique_attribution_and_consistent_lists(self):
        inputs, metrics, segments, inconsistencies, summary = self._run(
            self._artifacts(), self._events()
        )
        self.assertEqual(metrics["request_count"], len(inputs.requests))
        self.assertEqual(metrics["missing_outcome_count"], 0)
        self.assertEqual(metrics["duplicate_assignment_count"], 0)
        self.assertEqual(metrics["vram_over_budget_replica_moments"], 0)
        self.assertTrue(metrics["activation_sla_all_met"])
        self.assertTrue(metrics["all_zero_violation_checks_met"])
        self.assertEqual(
            sum(segment["inconsistent_count"] for segment in segments),
            len(inconsistencies),
        )
        for segment in segments:
            self.assertEqual(
                bool(segment["inconsistent_request_ids"]),
                not segment["credible"],
            )
        self.assertEqual(summary["counts"]["assignments"], len(inputs.requests))

    def test_invalid_new_artifact_never_serves_and_old_keeps_working(self):
        _, metrics, _, _, _ = self._run(
            self._artifacts(invalid_new=True), self._events()
        )
        self.assertEqual(metrics["failed_count"], 0)
        self.assertEqual(metrics["invalid_artifact_served_request_count"], 0)
        self.assertGreater(metrics["concluded_count"], 0)
        bad_swaps = [
            item for item in metrics["swap_outcomes"] if not item["serviceable"]
        ]
        self.assertEqual(len(bad_swaps), 3)
        self.assertTrue(all(
            item["reason_code"] == "ARTIFACT_SHARDS_MISSING"
            for item in bad_swaps
        ))

    def test_event_checksum_mismatch_does_not_activate_new_version(self):
        events = self._events()
        for event in events:
            if event["event_type"] == "swap_end":
                event["status"] = "checksum_mismatch"
        artifacts = self._artifacts()
        _, metrics, _, _, _ = self._run(artifacts, events)
        self.assertEqual(metrics["failed_count"], 0)
        self.assertEqual(metrics["invalid_artifact_served_request_count"], 0)
        bad_swaps = [
            item for item in metrics["swap_outcomes"] if not item["serviceable"]
        ]
        self.assertEqual(len(bad_swaps), 3)
        self.assertTrue(all(
            item["reason_code"] == "ARTIFACT_CHECKSUM_MISMATCH"
            for item in bad_swaps
        ))

    def test_failed_attempt_recovers_after_retry(self):
        events = []
        for index in range(1, 4):
            events.extend([
                {
                    "replica_id": f"r{index}",
                    "event_type": "swap_start",
                    "time": 4.0,
                    "from_artifact": "a0",
                    "to_artifact": "a1",
                },
                {
                    "replica_id": f"r{index}",
                    "event_type": "load_failed",
                    "time": 5.0,
                    "from_artifact": "a0",
                    "to_artifact": "a1",
                    "reason": "transient load error",
                },
                {
                    "replica_id": f"r{index}",
                    "event_type": "retry",
                    "time": 5.2,
                    "from_artifact": "a0",
                    "to_artifact": "a1",
                },
                {
                    "replica_id": f"r{index}",
                    "event_type": "swap_end",
                    "time": 6.0,
                    "from_artifact": "a0",
                    "to_artifact": "a1",
                    "status": "success",
                },
            ])
        _, metrics, _, _, _ = self._run(self._artifacts(), events)
        self.assertEqual(metrics["failed_count"], 0)
        self.assertEqual(metrics["invalid_artifact_served_request_count"], 0)
        self.assertEqual(len(metrics["swap_outcomes"]), 3)
        self.assertTrue(all(item["serviceable"] for item in metrics["swap_outcomes"]))
        self.assertTrue(all(item["retry_recovered"] for item in metrics["swap_outcomes"]))

    def test_load_distribution_finishes_swap_when_end_event_is_absent(self):
        artifacts = self._artifacts()
        artifacts[1]["load_time_p95_ms"] = 1000
        events = [
            {
                "replica_id": f"r{index}",
                "event_type": "swap_start",
                "time": 5.0,
                "from_artifact": "a0",
                "to_artifact": "a1",
            }
            for index in range(1, 4)
        ]
        _, metrics, _, _, _ = self._run(artifacts, events)
        self.assertEqual(metrics["failed_count"], 0)
        self.assertEqual(len(metrics["swap_outcomes"]), 3)
        self.assertTrue(all(item["serviceable"] for item in metrics["swap_outcomes"]))
        self.assertTrue(all(
            abs(item["first_request_at_s"] - 6.0) <= 1.5
            for item in metrics["swap_outcomes"]
        ))


if __name__ == "__main__":
    unittest.main()
