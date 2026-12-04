"""SQLite persistence and restart-continuation tests."""
from __future__ import annotations

import unittest

from rescue.compare import compare_reports
from rescue.kernel import ReassemblyKernel
from rescue.storage import StateStore, snapshot_database

from .support import generate_in, temp_dir


class RestartContinuationTests(unittest.TestCase):
    def test_partial_then_resume_matches_uninterrupted(self) -> None:
        work = temp_dir()
        cfg, records, events, _truth = generate_in(
            work, seed=31337, num_packets=60, window_w=10, timeout_ms=120,
            max_timeouts=3, loss_rate=0.2, reorder_depth=4, dup_rate=0.15,
        )
        cutoff = 700
        resume_db = work / "resume.db"
        fresh_db = work / "fresh.db"

        # Phase 1: process events up to the cutoff, then flush timers and stop.
        store = StateStore(resume_db)
        kernel = ReassemblyKernel(store, cfg, records)
        processed = 0
        for index, event in enumerate(events):
            if event["arrival_ts_ms"] > cutoff:
                break
            kernel.handle_arrival(event, cursor_index=index)
            processed += 1
        kernel.advance_to(cutoff)
        store.set_meta("clock_ms", str(cutoff))
        store.commit()
        partial_requests = len(kernel.requests)
        partial_timeout_rows = kernel.counters["retrans_request_total"]
        store.close()

        self.assertGreater(processed, 0)
        self.assertTrue(partial_requests > 0 or partial_timeout_rows > 0,
                        "cutoff should leave timeout/request state")

        # Phase 2: reopen the same database and continue to completion.
        store = StateStore(resume_db)
        kernel = ReassemblyKernel(store, cfg, records)
        self.assertEqual(kernel.event_cursor(), processed)
        cursor = kernel.event_cursor()
        for index, event in enumerate(events):
            if index < cursor:
                continue
            kernel.handle_arrival(event, cursor_index=index)
        kernel.drain_timeouts()
        resumed_report = kernel.build_report()
        store.close()

        # Reference uninterrupted run on a fresh database.
        store = StateStore(fresh_db)
        kernel = ReassemblyKernel(store, cfg, records)
        for index, event in enumerate(events):
            kernel.handle_arrival(event, cursor_index=index)
        kernel.drain_timeouts()
        fresh_report = kernel.build_report()
        store.close()

        comparison = compare_reports(resumed_report, fresh_report)
        self.assertTrue(comparison["match"], msg=comparison["mismatches"][:8])
        self.assertEqual(len(resumed_report["delivered_sorted"]),
                         len(set(resumed_report["delivered_sorted"])))
        # Full table snapshots must be identical after both reach completion.
        self.assertEqual(snapshot_database(resume_db), snapshot_database(fresh_db))

    def test_completed_database_reloads_without_duplicate_delivery(self) -> None:
        work = temp_dir()
        cfg, records, events, _ = generate_in(work, seed=5, num_packets=20)
        db = work / "done.db"
        store = StateStore(db)
        kernel = ReassemblyKernel(store, cfg, records)
        for index, event in enumerate(events):
            kernel.handle_arrival(event, cursor_index=index)
        kernel.drain_timeouts()
        delivered_count = len(kernel.delivered)
        cursor = kernel.event_cursor()
        store.close()

        store = StateStore(db)
        reloaded = ReassemblyKernel(store, cfg, records)
        self.assertEqual(reloaded.event_cursor(), cursor)
        self.assertEqual(len(reloaded.delivered), delivered_count)
        self.assertEqual(len(reloaded.delivered_set), delivered_count)
        self.assertEqual(reloaded.expected_seq, reloaded.end_seq + 1)
        # No holes or pending requests remain after draining.
        self.assertEqual(reloaded.holes, {})
        self.assertEqual(reloaded.requests, {})
        store.close()

    def test_pending_requests_survive_restart(self) -> None:
        work = temp_dir()
        cfg = {"window_w": 4, "timeout_ms": 10, "max_timeouts": 3, "seed": 9}
        records = [{"seq": seq, "send_ts_ms": 0, "payload_hex": "00"}
                   for seq in range(1, 5)]
        # Only seq 1 arrives; seqs 2..4 become holes and fire twice by t=25.
        events = [{"seq": 1, "arrival_ts_ms": 5, "payload_hex": "00", "event_id": 1}]
        db = work / "req.db"
        store = StateStore(db)
        kernel = ReassemblyKernel(store, cfg, records)
        kernel.handle_arrival(events[0], cursor_index=0)
        kernel.advance_to(25)
        store.commit()
        self.assertEqual(set(kernel.requests), {2, 3, 4})
        self.assertTrue(all(req["timeout_count"] == 2 for req in kernel.requests.values()))
        store.close()

        store = StateStore(db)
        reloaded = ReassemblyKernel(store, cfg, records)
        self.assertEqual(set(reloaded.requests), {2, 3, 4})
        self.assertEqual(reloaded.requests[2]["timeout_count"], 2)
        self.assertEqual(len(reloaded.timeout_events), 6)
        store.close()


if __name__ == "__main__":
    unittest.main()
