from __future__ import annotations

import json
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

from wwtp_monitor import (
    CompositeKey,
    LogicalClock,
    Measurement,
    MonitoringCacheService,
    PrimaryStore,
    QuerySpec,
    TimePartitionedCache,
)
from wwtp_monitor.cli import run_demo
from wwtp_monitor.generator import generate_queries, generate_stream
from wwtp_monitor.models import filter_measurement_stream


class CacheTestCase(unittest.TestCase):
    def setUp(self) -> None:
        self._tempdir = tempfile.TemporaryDirectory()
        self.root = Path(self._tempdir.name)
        self.clock = LogicalClock(1_000_000)

    def tearDown(self) -> None:
        self._tempdir.cleanup()

    def build_service(
        self,
        *,
        ttl_ms: int = 100_000,
        capacity: int = 1_000,
        partition_ms: int = 5_000,
        available: bool = False,
        suffix: str = "",
    ) -> MonitoringCacheService:
        cache = TimePartitionedCache(
            self.root / f"cache{suffix}.db",
            partition_ms=partition_ms,
            ttl_ms=ttl_ms,
            capacity=capacity,
            clock=self.clock,
        )
        primary = PrimaryStore(
            self.root / f"primary{suffix}.db",
            clock=self.clock,
            available=available,
        )
        return MonitoringCacheService(cache, primary, clock=self.clock)


class ModelTests(unittest.TestCase):
    def test_composite_key_round_trip_and_closed_range(self) -> None:
        key = CompositeKey("PLANT-01", "biochemical", "NH3_N", 1234567890123)
        self.assertEqual(CompositeKey.parse(key.text), key)
        query = QuerySpec(
            sections={"biochemical"},
            item_codes={"NH3_N"},
            start_ts_ms=1234567890123,
            end_ts_ms=1234567890123,
        )
        self.assertTrue(
            query.matches(Measurement("PLANT-01", "biochemical", "NH3_N", 1234567890123, 2.0))
        )

    def test_reference_filter_keeps_latest_duplicate(self) -> None:
        stream = [
            Measurement("P", "influent", "COD", 100, 20.0, 0),
            Measurement("P", "influent", "COD", 200, 30.0, 0),
            Measurement("P", "influent", "COD", 100, 21.0, 2),
            Measurement("P", "effluent", "pH", 150, 7.2, 0),
        ]
        query = QuerySpec({"influent"}, {"COD"}, 50, 250)
        expected = filter_measurement_stream(stream, query)
        self.assertEqual(len(expected), 2)
        self.assertEqual(expected[0].sample_ts_ms, 100)
        self.assertEqual(expected[0].value, 21.0)
        self.assertEqual(expected[0].status_code, 2)


class QueryAndPersistenceTests(CacheTestCase):
    def test_cache_query_matches_raw_stream_and_stable_order(self) -> None:
        service = self.build_service()
        stream = generate_stream(seed=11, count=80, start_ts_ms=1_000_000)
        for record in stream:
            self.clock.advance(5)
            service.ingest(record)

        queries = generate_queries(stream, seed=12, count=5, interval_ms=1_000)
        for query in queries:
            actual = service.cache.query(query, now_ms=self.clock.now_ms)
            expected = filter_measurement_stream(stream, query)
            self.assertEqual([entry.measurement for entry in actual.entries], expected)
            self.assertEqual(
                list(actual.entries),
                sorted(
                    actual.entries,
                    key=lambda entry: (entry.sample_ts_ms, entry.write_seq),
                ),
            )

    def test_restart_continues_sequence_and_keeps_pending(self) -> None:
        service = self.build_service()
        records = [
            Measurement("P", "influent", "COD", 1_000_000 + i * 100, 20 + i, 0)
            for i in range(5)
        ]
        for record in records:
            service.ingest(record)
        next_sequence = service.cache.next_write_seq
        pending_before = [entry.composite_key for entry in service.cache.unconfirmed_entries()]
        service.cache.close()

        reopened = TimePartitionedCache(
            self.root / "cache.db",
            partition_ms=5_000,
            ttl_ms=100_000,
            capacity=1_000,
            clock=self.clock,
        )
        self.assertEqual(reopened.next_write_seq, next_sequence)
        self.assertEqual(
            [entry.composite_key for entry in reopened.unconfirmed_entries()],
            pending_before,
        )
        entry = reopened.write(
            Measurement("P", "influent", "COD", 1_000_600, 26, 0)
        )
        self.assertEqual(entry.write_seq, next_sequence)
        self.assertEqual(
            reopened.metadata()["next_write_seq"], str(next_sequence + 1)
        )
        reopened.close()
        service.primary.close()

    def test_eviction_and_replay_confirmation_survive_restart(self) -> None:
        service = self.build_service(capacity=3)
        for index in range(6):
            self.clock.advance(10)
            service.ingest(
                Measurement(
                    "P",
                    "influent",
                    "COD",
                    1_000_000 + index * 100,
                    20 + index,
                    0,
                )
            )
        manifest_before = service.eviction_manifest()
        self.assertEqual(len(manifest_before), 3)
        service.primary.set_available(True)
        replay = service.replay_pending()
        self.assertEqual(len(replay.succeeded), 3)
        next_sequence = service.cache.next_write_seq
        partitions_before = service.cache.list_partitions()
        service.cache.close()
        service.primary.close()

        cache = TimePartitionedCache(
            self.root / "cache.db",
            partition_ms=5_000,
            ttl_ms=100_000,
            capacity=3,
            clock=self.clock,
        )
        primary = PrimaryStore(self.root / "primary.db", clock=self.clock)
        self.assertEqual(cache.next_write_seq, next_sequence)
        self.assertEqual(cache.list_evictions(), manifest_before)
        self.assertEqual(cache.list_partitions(), partitions_before)
        self.assertEqual(cache.unconfirmed_entries(), [])
        self.assertEqual(cache.confirmed_count(), 3)
        self.assertEqual(primary.count(), 3)
        cache.close()
        primary.close()

    def test_cli_demo_checks_reports_and_recomputation(self) -> None:
        workspace = self.root / "demo"
        summary = run_demo(
            Namespace(
                workspace=str(workspace),
                keep=False,
                seed=123,
                records=60,
                capacity=20,
                ttl_ms=30_000,
                partition_ms=60_000,
                query_count=4,
                start_ms=1_700_000_000_000,
            )
        )
        self.assertTrue(summary["checks_passed"], summary["checks"])
        self.assertGreater(summary["counts"]["evictions"], 0)
        self.assertGreater(summary["counts"]["first_replay_failed"], 0)
        for filename in (
            "query_consistency.json",
            "evictions.json",
            "replay.json",
            "reconciliation.json",
            "query_stats.json",
            "run_summary.json",
        ):
            self.assertTrue((workspace / filename).exists(), filename)
        stats = json.loads((workspace / "query_stats.json").read_text("utf-8"))
        self.assertTrue(stats["matches"])
        reconcile = json.loads(
            (workspace / "reconciliation.json").read_text("utf-8")
        )
        self.assertTrue(
            reconcile["recomputed_from_cache_and_primary_snapshot"]["matches"]
        )


class ExpirationAndEvictionTests(CacheTestCase):
    def test_expired_entries_leave_query_and_enter_queue(self) -> None:
        service = self.build_service(ttl_ms=100, capacity=100)
        service.ingest(
            Measurement("P", "influent", "COD", 1_000_000, 25.0, 0)
        )
        self.clock.advance(100)
        query = QuerySpec({"influent"}, {"COD"}, 999_000, 1_100_000)
        result = service.cache.query(query, now_ms=self.clock.now_ms)
        self.assertEqual(len(result), 0)
        entry = service.cache.all_entries()[0]
        self.assertEqual(entry.state, "expired")
        queue = service.cache.pending_evictions()
        self.assertEqual(len(queue), 1)
        self.assertEqual(queue[0]["composite_key"], entry.composite_key)
        self.assertEqual(queue[0]["reason"], "ttl_expired")

    def test_capacity_eviction_uses_expiry_then_write_seq(self) -> None:
        service = self.build_service(ttl_ms=10_000, capacity=3)
        records = [
            Measurement("P", "influent", "COD", 1_000_000 + i * 100, 20 + i, 0)
            for i in range(5)
        ]
        for record in records:
            self.clock.advance(10)
            service.ingest(record)
        manifest = service.eviction_manifest()
        self.assertEqual([item["write_seq"] for item in manifest], [1, 2])
        self.assertEqual(
            [item["composite_key"] for item in manifest],
            [entry.composite_key for entry in service.cache.all_entries()[:0]]
            or [records[0].key.text, records[1].key.text],
        )
        active = service.cache.queryable_entries()
        self.assertEqual([item.write_seq for item in active], [3, 4, 5])
        self.assertTrue(all(item["reason"] == "capacity" for item in manifest))

    def test_overwrite_does_not_create_duplicate_replay(self) -> None:
        service = self.build_service(ttl_ms=10_000, capacity=20)
        original = Measurement("P", "biochemical", "TP", 1_000_000, 1.0, 0)
        service.ingest(original)
        correction = Measurement("P", "biochemical", "TP", 1_000_000, 1.25, 2)
        result = service.ingest(correction)
        self.assertEqual(result.entry.write_seq, 2)
        self.assertEqual(service.cache.get_entry(original.key.text).value, 1.25)
        pending = service.cache.unconfirmed_entries()
        self.assertEqual(len(pending), 1)
        self.assertEqual(pending[0].write_seq, 2)
        service.primary.set_available(True)
        report = service.replay_pending()
        self.assertEqual(report.attempted, 1)
        self.assertEqual(report.succeeded[0]["write_seq"], 2)
        self.assertEqual(service.primary.count(), 1)
        self.assertEqual(
            service.primary.get(original.key.text)["value"], 1.25
        )


class ReplayReconcileStatsTests(CacheTestCase):
    def test_replay_order_skip_confirmed_retry_failure(self) -> None:
        service = self.build_service(available=True)
        confirmed = Measurement("P", "influent", "flow", 1_000_000, 100.0, 0)
        service.ingest(confirmed)
        service.primary.set_available(False)
        pending_records = [
            Measurement("P", "influent", "COD", 1_000_100, 20.0, 0),
            Measurement("P", "influent", "COD", 1_000_200, 21.0, 1),
            Measurement("P", "influent", "COD", 1_000_300, 22.0, 0),
        ]
        for record in pending_records:
            service.ingest(record)
        service.primary.set_available(True)
        first = service.replay_pending(
            fail_write_seqs={3}, failure_reason="injected transient error"
        )
        self.assertEqual(first.attempted, 3)
        self.assertEqual([item["write_seq"] for item in first.succeeded], [2, 4])
        self.assertEqual([item["write_seq"] for item in first.failed], [3])
        self.assertEqual(first.skipped_confirmed, 1)
        failed_entry = service.cache.all_entries(
            include_evicted=False
        )
        failed_entry = next(item for item in failed_entry if item.write_seq == 3)
        self.assertEqual(failed_entry.ack_state, "failed")
        self.assertTrue(failed_entry.retry_required)
        self.assertEqual(failed_entry.failure_reason, "injected transient error")

        second = service.replay_pending()
        self.assertEqual(second.attempted, 1)
        self.assertEqual([item["write_seq"] for item in second.succeeded], [3])
        self.assertEqual(second.failed, ())
        self.assertEqual(service.cache.unconfirmed_entries(), [])
        self.assertEqual(service.primary.count(), 4)

    def test_reconcile_distinguishes_three_differences(self) -> None:
        service = self.build_service(available=True)
        same = Measurement("P", "influent", "COD", 1_000_000, 20.0, 0)
        mismatch = Measurement("P", "influent", "NH3_N", 1_000_100, 2.0, 0)
        cache_only = Measurement("P", "effluent", "TP", 1_000_200, 0.2, 0)
        for record in (same, mismatch, cache_only):
            service.ingest(record)
        # Simulate a primary value altered after delivery.
        service.primary.write(
            Measurement("P", "influent", "NH3_N", 1_000_100, 2.4, 1),
            write_seq=3,
        )
        # Simulate a pre-existing primary row that is absent from cache.
        service.primary.write(
            Measurement("P", "secondary", "pH", 900_000, 7.1, 0), write_seq=10
        )
        # New cache-only record while primary is offline.
        service.primary.set_available(False)
        service.ingest(Measurement("P", "influent", "flow", 1_000_300, 300.0, 0))
        report = service.reconcile()
        self.assertEqual(report.identical_count, 2)
        self.assertEqual(len(report.value_mismatch), 1)
        self.assertEqual(
            report.value_mismatch[0]["composite_key"], mismatch.key.text
        )
        self.assertEqual(
            report.value_mismatch[0]["mismatch_fields"], ["value", "status_code"]
        )
        self.assertEqual(len(report.cache_only), 1)
        self.assertEqual(len(report.primary_only), 1)
        self.assertEqual(
            report.primary_only[0]["composite_key"],
            "P|secondary|pH|900000",
        )

    def test_query_stats_recomputable_from_query_log(self) -> None:
        service = self.build_service(available=True)
        service.ingest(Measurement("P", "influent", "COD", 1_000_000, 20.0, 0))
        service.ingest(Measurement("P", "influent", "COD", 1_000_100, 21.0, 0))
        spec = QuerySpec({"influent"}, {"COD"}, 1_000_000, 1_000_200)
        cache_outcome = service.query_cache(spec, request_id="cache-query")
        primary_outcome = service.query_primary(spec, request_id="primary-query")
        self.assertEqual(cache_outcome.path, "cache")
        self.assertEqual(cache_outcome.as_dict()["count"], 2)
        self.assertEqual(primary_outcome.path, "primary")
        self.assertEqual(primary_outcome.as_dict()["count"], 2)

        stats = service.query_stats()
        log_rows = service.cache.list_query_log()
        self.assertEqual(len(log_rows), 2)
        for path in ("cache", "primary"):
            rows = [row for row in log_rows if row["path"] == path]
            expected_requests = len(rows)
            expected_records = sum(row["returned_count"] for row in rows)
            expected_ns = sum(row["duration_ns"] for row in rows)
            actual = stats["by_path"][path]
            self.assertEqual(actual["requests"], expected_requests)
            self.assertEqual(actual["returned_records"], expected_records)
            self.assertEqual(actual["total_duration_ns"], expected_ns)
            expected_avg = expected_ns / expected_requests / 1_000_000
            self.assertEqual(actual["avg_response_ms"], expected_avg)
        self.assertEqual(stats["total"]["requests"], 2)
        self.assertEqual(stats["total"]["returned_records"], 4)


if __name__ == "__main__":
    unittest.main()

