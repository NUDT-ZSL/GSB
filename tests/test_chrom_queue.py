from __future__ import annotations

import hashlib
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from chromqueue.generator import GeneratorConfig, generate_plan, plan_bytes
from chromqueue.models import ChromatogramBatch
from chromqueue.queue import PersistentQueue
from chromqueue.storage import read_segment_file, segment_path


BASE = datetime(2026, 12, 5, 8, 0, tzinfo=timezone.utc)


def make_batch(
    index: int,
    *,
    digest_override: str | None = None,
    batch_id_override: str | None = None,
) -> ChromatogramBatch:
    batch_id = batch_id_override or f"TEST-{index:06d}"
    start = BASE + timedelta(seconds=index * 10)
    end = start + timedelta(seconds=5)
    digest = digest_override or hashlib.sha256(f"payload-{index}".encode("utf-8")).hexdigest()
    return ChromatogramBatch(
        instrument_id=f"GC-{index % 2 + 1:02d}",
        batch_id=batch_id,
        start_time=start.isoformat(),
        end_time=end.isoformat(),
        data_bytes=1000 + index,
        digest=digest,
    )


class GeneratorTests(unittest.TestCase):
    def test_fixed_seed_stream_is_byte_identical(self) -> None:
        config = GeneratorConfig(seed=77, batch_count=12)
        first = generate_plan(config)
        second = generate_plan(config)
        self.assertEqual(plan_bytes(first), plan_bytes(second))
        self.assertEqual(
            hashlib.sha256(plan_bytes(first)).hexdigest(),
            hashlib.sha256(plan_bytes(second)).hexdigest(),
        )

    def test_generated_stream_contains_duplicates_conflicts_and_interruption(self) -> None:
        plan = generate_plan(GeneratorConfig(seed=77, batch_count=12))
        kinds = {event.get("kind") for event in plan["events"]}
        self.assertIn("exact_duplicate", kinds)
        self.assertIn("digest_conflict", kinds)
        self.assertIn("duplicate_completion", kinds)
        self.assertGreater(plan["crash"]["after_event_index"], 0)
        self.assertLess(plan["crash"]["after_event_index"], len(plan["events"]))
        self.assertEqual(
            plan["expected_original_batch_ids"],
            [
                event["batch"]["batch_id"]
                for event in plan["events"]
                if event["event"] == "enqueue" and event["kind"] == "original"
            ],
        )


class QueueTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.data_dir = Path(self.temporary.name)

    def queue(self, **kwargs: int) -> PersistentQueue:
        defaults = {
            "segment_size_limit": 100_000,
            "flush_record_threshold": 2,
            "flush_byte_threshold": 1_000_000,
        }
        defaults.update(kwargs)
        return PersistentQueue(self.data_dir, **defaults)

    def test_positions_flush_progress_and_segment_digest(self) -> None:
        queue = self.queue()
        first = queue.enqueue(make_batch(1))
        second = queue.enqueue(make_batch(2))
        self.assertEqual(first.status, "queued")
        self.assertEqual(first.offset, 0)
        self.assertEqual(second.offset, first.record_bytes)

        flush = second.flush_report
        self.assertIsNotNone(flush)
        assert flush is not None
        self.assertEqual(flush.trigger, "record_threshold")
        self.assertEqual(flush.records_flushed, 2)
        self.assertEqual(flush.before.buffered_batches, 2)
        self.assertEqual(flush.after.buffered_batches, 0)
        self.assertEqual(flush.after.persisted_batches, 2)
        self.assertEqual(flush.positions[0]["batch_id"], "TEST-000001")
        self.assertEqual(flush.positions[1]["offset"], first.record_bytes)

        path = segment_path(self.data_dir / "segments", 1)
        decoded = read_segment_file(path, 1)
        self.assertEqual(len(decoded.records), 2)
        self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), flush.segment_digest)
        self.assertEqual(decoded.records[1].offset, first.record_bytes)

    def test_segment_full_rotation_preserves_sequence_and_restarts(self) -> None:
        queue = self.queue(segment_size_limit=300, flush_record_threshold=10)
        first = queue.enqueue(make_batch(1))
        second = queue.enqueue(make_batch(2))
        third = queue.enqueue(make_batch(3))
        final_flush = queue.force_flush()

        self.assertEqual([first.segment_id, second.segment_id, third.segment_id], [1, 2, 3])
        self.assertIsNotNone(second.rotation_report)
        assert second.rotation_report is not None
        self.assertEqual(second.rotation_report.new_segment_id, 2)
        self.assertIsNotNone(second.flush_report)
        assert second.flush_report is not None
        self.assertEqual(second.flush_report.new_segment_id, 2)
        self.assertIsNotNone(final_flush)

        queue.record_completion(
            "TEST-000002",
            make_batch(2).digest,
            "2026-12-05T08:01:00+00:00",
        )
        reloaded = self.queue(segment_size_limit=300, flush_record_threshold=10)
        report = reloaded.recover_unfinished(
            expected_enqueue_order=["TEST-000001", "TEST-000002", "TEST-000003"]
        )
        self.assertEqual(report["pending_batch_ids"], ["TEST-000001", "TEST-000003"])
        self.assertEqual(report["pending_sequence"], [1, 3])
        self.assertTrue(report["order_check"]["elementwise_equal"])
        self.assertTrue(report["order_check"]["sequence_strictly_increasing"])
        self.assertTrue(report["consistency"]["matches"])

    def test_exact_duplicate_returns_existing_location_and_conflict_keeps_first(self) -> None:
        queue = self.queue()
        original = queue.enqueue(make_batch(1))
        queue.force_flush()

        duplicate = queue.enqueue(make_batch(1))
        self.assertEqual(duplicate.status, "deduplicated")
        self.assertEqual(duplicate.segment_id, original.segment_id)
        self.assertEqual(duplicate.offset, original.offset)
        self.assertEqual(duplicate.sequence, original.sequence)
        self.assertEqual(queue.dedup_hits, 1)

        conflict_digest = hashlib.sha256(b"conflicting-payload").hexdigest()
        conflict = queue.enqueue(make_batch(1, digest_override=conflict_digest))
        self.assertEqual(conflict.status, "digest_conflict")
        self.assertEqual(conflict.existing_digest, make_batch(1).digest)
        self.assertEqual(conflict.incoming_digest, conflict_digest)
        self.assertEqual(conflict.segment_id, original.segment_id)
        self.assertEqual(queue.digest_conflicts, 1)
        self.assertEqual(
            queue.known_batches[0].batch.digest,
            make_batch(1).digest,
        )

    def test_completion_is_idempotent_and_digest_conflict_is_rejected(self) -> None:
        queue = self.queue()
        queue.enqueue(make_batch(1))
        queue.enqueue(make_batch(2))
        queue.force_flush()

        first = queue.record_completion(
            "TEST-000001",
            make_batch(1).digest,
            "2026-12-05T08:00:30+00:00",
            receipt_id="RECEIPT-A",
        )
        self.assertEqual(first.status, "completed")
        duplicate = queue.record_completion(
            "TEST-000001",
            make_batch(1).digest,
            "2026-12-05T08:00:31+00:00",
        )
        self.assertEqual(duplicate.status, "duplicate_completion")
        self.assertEqual(queue.duplicate_completions, 1)

        bad_digest = hashlib.sha256(b"bad-completion").hexdigest()
        conflict = queue.record_completion(
            "TEST-000001",
            bad_digest,
            "2026-12-05T08:00:32+00:00",
        )
        self.assertEqual(conflict.status, "digest_conflict")
        self.assertEqual(conflict.existing_digest, make_batch(1).digest)
        self.assertEqual(conflict.incoming_digest, bad_digest)

        report = queue.completion_status_report()
        self.assertEqual([item["batch_id"] for item in report["completed"]], ["TEST-000001"])
        self.assertEqual([item["batch_id"] for item in report["unfinished"]], ["TEST-000002"])
        self.assertEqual(report["receipt_missing"], ["TEST-000002"])

        reloaded = self.queue()
        reloaded_report = reloaded.completion_status_report()
        self.assertEqual([item["batch_id"] for item in reloaded_report["completed"]], ["TEST-000001"])
        self.assertEqual(reloaded_report["duplicate_completion_count"], 0)

    def test_incremental_state_matches_full_replay_after_each_change(self) -> None:
        queue = self.queue(segment_size_limit=300)
        for index in range(1, 6):
            queue.enqueue(make_batch(index))
            self.assertTrue(queue.verify_consistency().matches)

        for index in (2, 4):
            queue.record_completion(
                f"TEST-{index:06d}",
                make_batch(index).digest,
                (BASE + timedelta(seconds=index * 10 + 6)).isoformat(),
            )
            self.assertTrue(queue.verify_consistency().matches)

        queue.force_flush()
        self.assertTrue(queue.verify_consistency().matches)
        self.assertEqual(
            queue.verify_consistency().incremental,
            queue.full_replay_state(),
        )

    def test_invalid_partial_tail_is_truncated_before_restart(self) -> None:
        queue = self.queue()
        queue.enqueue(make_batch(1))
        queue.enqueue(make_batch(2))
        queue.force_flush()
        path = segment_path(self.data_dir / "segments", 1)
        with path.open("ab") as handle:
            handle.write(b"\x00\x01partial")
            handle.flush()

        reloaded = self.queue()
        report = reloaded.recover_unfinished(
            expected_enqueue_order=["TEST-000001", "TEST-000002"]
        )
        self.assertEqual(report["pending_batch_ids"], ["TEST-000001", "TEST-000002"])
        self.assertTrue(report["consistency"]["matches"])
        self.assertTrue(
            any(
                item["kind"] == "truncated_invalid_tail"
                for item in report["load_diagnostics"]
            )
        )
        repaired = read_segment_file(path, 1)
        self.assertFalse(repaired.invalid_tail)
        self.assertEqual(repaired.physical_size, repaired.valid_size)


if __name__ == "__main__":
    unittest.main()

