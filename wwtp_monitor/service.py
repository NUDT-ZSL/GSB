"""Application services tying cache, simulated primary and audit reports.""" 

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from .cache import CacheEntry, TimePartitionedCache
from .clock import LogicalClock
from .models import Measurement, QuerySpec
from .primary import PrimaryStore, PrimaryUnavailableError


@dataclass(frozen=True)
class IngestResult:
    entry: CacheEntry
    primary_written: bool
    evicted: tuple[dict[str, Any], ...]

    def as_dict(self) -> dict[str, Any]:
        return {
            "entry": self.entry.as_dict(),
            "primary_written": self.primary_written,
            "evicted": list(self.evicted),
        }


@dataclass(frozen=True)
class QueryOutcome:
    request_id: str
    path: str
    records: tuple[Measurement, ...]
    write_sequences: tuple[int, ...]
    cache_candidate_count: int
    elapsed_ns: int

    def __len__(self) -> int:
        return len(self.records)

    def as_dict(self) -> dict[str, Any]:
        return {
            "request_id": self.request_id,
            "path": self.path,
            "count": len(self.records),
            "cache_candidate_count": self.cache_candidate_count,
            "elapsed_ns": self.elapsed_ns,
            "records": [
                {
                    **record.key.as_dict(),
                    "value": record.value,
                    "status_code": record.status_code,
                    "write_seq": self.write_sequences[index],
                }
                for index, record in enumerate(self.records)
            ],
        }


@dataclass(frozen=True)
class ReplayReport:
    started_at_ms: int
    attempted: int
    succeeded: tuple[dict[str, Any], ...]
    failed: tuple[dict[str, Any], ...]
    skipped_confirmed: int

    @property
    def retry_required(self) -> int:
        return len(self.failed)

    def as_dict(self) -> dict[str, Any]:
        return {
            "started_at_ms": self.started_at_ms,
            "attempted": self.attempted,
            "succeeded_count": len(self.succeeded),
            "failed_count": len(self.failed),
            "retry_required": self.retry_required,
            "skipped_confirmed": self.skipped_confirmed,
            "succeeded": list(self.succeeded),
            "failed": list(self.failed),
        }


@dataclass(frozen=True)
class ReconcileReport:
    checked_at_ms: int
    cache_entry_count: int
    primary_record_count: int
    identical_count: int
    value_mismatch: tuple[dict[str, Any], ...]
    cache_only: tuple[dict[str, Any], ...]
    primary_only: tuple[dict[str, Any], ...]

    @property
    def consistent(self) -> bool:
        return not (self.value_mismatch or self.cache_only or self.primary_only)

    def as_dict(self) -> dict[str, Any]:
        difference_counts = {
            "value_mismatch": len(self.value_mismatch),
            "cache_only": len(self.cache_only),
            "primary_only": len(self.primary_only),
        }
        return {
            "checked_at_ms": self.checked_at_ms,
            "cache_entry_count": self.cache_entry_count,
            "primary_record_count": self.primary_record_count,
            "identical_count": self.identical_count,
            "consistent": self.consistent,
            "difference_counts": difference_counts,
            "differences": {
                "value_mismatch": list(self.value_mismatch),
                "cache_only": list(self.cache_only),
                "primary_only": list(self.primary_only),
            },
        }


class MonitoringCacheService:
    """Write-through cache facade with deterministic logical time."""

    def __init__(
        self,
        cache: TimePartitionedCache,
        primary: PrimaryStore,
        *,
        clock: Optional[LogicalClock] = None,
    ) -> None:
        self.cache = cache
        self.primary = primary
        self.clock = clock or cache.clock

    def ingest(self, record: Measurement) -> IngestResult:
        """Write to cache first, then attempt immediate primary delivery.

        If the primary is down, the record stays pending for later ordered
        replay.  Capacity enforcement runs after every write.
        """

        self.cache.expire_entries(self.clock.now_ms)
        entry = self.cache.write(record, written_at_ms=self.clock.now_ms)
        primary_written = False
        if self.primary.available:
            try:
                self.primary.write(entry.measurement, entry.write_seq)
                self.cache.mark_confirmed(entry.write_seq, at_ms=self.clock.now_ms)
                primary_written = True
            except PrimaryUnavailableError:
                # Availability may change between the check and the write.
                self.cache.record_delivery_attempt(
                    entry.write_seq, at_ms=self.clock.now_ms
                )
        evicted = self.cache.enforce_capacity(now_ms=self.clock.now_ms)
        latest = self.cache.get_entry(entry.composite_key)
        if latest is None:
            latest = entry
        return IngestResult(
            entry=latest,
            primary_written=primary_written,
            evicted=tuple(evicted),
        )

    def ingest_many(self, records: Iterable[Measurement]) -> list[IngestResult]:
        return [self.ingest(record) for record in records]

    def write(self, record: Measurement) -> IngestResult:
        """Alias for :meth:`ingest`."""

        return self.ingest(record)

    def query(
        self,
        spec: QuerySpec,
        *,
        force_primary: bool = False,
        request_id: Optional[str] = None,
    ) -> QueryOutcome:
        """Serve a query from cache when it has a candidate, else source primary.

        A candidate means at least one live, query-matching cache entry.  A
        completely empty cache result is treated as a miss so that records
        present only in the primary store remain visible.  ``force_primary`` is
        useful for an explicit fallback-path exercise and audit statistics.
        """

        started = time.perf_counter_ns()
        cache_result = self.cache.query(spec, now_ms=self.clock.now_ms)
        cache_candidate_count = len(cache_result)
        if force_primary or cache_candidate_count == 0:
            path = "primary"
            rows = self.primary.query(spec)
            records = tuple(
                Measurement(
                    row["plant_id"],
                    row["process_section"],
                    row["item_code"],
                    int(row["sample_ts_ms"]),
                    float(row["value"]),
                    int(row["status_code"]),
                )
                for row in rows
            )
            write_sequences = tuple(int(row["write_seq"]) for row in rows)
        else:
            path = "cache"
            records = cache_result.measurements
            write_sequences = cache_result.write_sequences
        elapsed_ns = time.perf_counter_ns() - started
        outcome = QueryOutcome(
            request_id=request_id or f"query-{uuid.uuid4().hex}",
            path=path,
            records=records,
            write_sequences=write_sequences,
            cache_candidate_count=cache_candidate_count,
            elapsed_ns=elapsed_ns,
        )
        self.cache.log_query(
            request_id=outcome.request_id,
            requested_at_ms=self.clock.now_ms,
            spec=spec,
            path=outcome.path,
            cache_candidate_count=outcome.cache_candidate_count,
            returned_count=len(outcome.records),
            duration_ns=outcome.elapsed_ns,
        )
        return outcome

    def query_cache(
        self, spec: QuerySpec, *, request_id: Optional[str] = None
    ) -> QueryOutcome:
        return self.query(spec, request_id=request_id)

    def query_primary(
        self, spec: QuerySpec, *, request_id: Optional[str] = None
    ) -> QueryOutcome:
        return self.query(spec, force_primary=True, request_id=request_id)

    def replay_pending(
        self,
        *,
        fail_write_seqs: Iterable[int] = (),
        failure_reason: str = "simulated primary write failure",
    ) -> ReplayReport:
        """Send unconfirmed records to primary in write-sequence order.

        Failed records remain in the cache with ``retry_required=True`` and a
        human-readable reason.  A later replay call includes the same records
        unless supplied the same failure injection again.
        """

        if not self.primary.available:
            raise PrimaryUnavailableError("primary store is unavailable")
        started_at = self.clock.now_ms
        fail_set = {int(value) for value in fail_write_seqs}
        candidates = self.cache.unconfirmed_entries()
        skipped_confirmed = self.cache.confirmed_count()
        succeeded: list[dict[str, Any]] = []
        failed: list[dict[str, Any]] = []

        for entry in candidates:
            if entry.write_seq in fail_set:
                self.cache.mark_replay_failure(
                    entry.write_seq, failure_reason, at_ms=self.clock.now_ms
                )
                self.cache.record_replay_event(
                    write_seq=entry.write_seq,
                    composite_key=entry.composite_key,
                    attempted_at_ms=self.clock.now_ms,
                    outcome="failure",
                    failure_reason=failure_reason,
                )
                failed_entry = (
                    self.cache.get_entry(entry.composite_key) or entry
                )
                failed.append(
                    {
                        **failed_entry.as_dict(),
                        "failure_reason": failure_reason,
                        "retry_required": True,
                    }
                )
                continue
            try:
                self.primary.write(entry.measurement, entry.write_seq)
            except Exception as exc:  # primary availability or SQLite failure
                reason = f"{type(exc).__name__}: {exc}"
                self.cache.mark_replay_failure(
                    entry.write_seq, reason, at_ms=self.clock.now_ms
                )
                self.cache.record_replay_event(
                    write_seq=entry.write_seq,
                    composite_key=entry.composite_key,
                    attempted_at_ms=self.clock.now_ms,
                    outcome="failure",
                    failure_reason=reason,
                )
                failed_entry = (
                    self.cache.get_entry(entry.composite_key) or entry
                )
                failed.append(
                    {
                        **failed_entry.as_dict(),
                        "failure_reason": reason,
                        "retry_required": True,
                    }
                )
                continue
            self.cache.mark_confirmed(entry.write_seq, at_ms=self.clock.now_ms)
            self.cache.record_replay_event(
                write_seq=entry.write_seq,
                composite_key=entry.composite_key,
                attempted_at_ms=self.clock.now_ms,
                outcome="success",
            )
            confirmed_entry = (
                self.cache.get_entry(entry.composite_key) or entry
            )
            succeeded.append(confirmed_entry.as_dict())

        return ReplayReport(
            started_at_ms=started_at,
            attempted=len(candidates),
            succeeded=tuple(succeeded),
            failed=tuple(failed),
            skipped_confirmed=skipped_confirmed,
        )

    def reconcile(
        self,
        *,
        include_expired: bool = True,
        value_tolerance: float = 0.0,
    ) -> ReconcileReport:
        """Compare the latest cache entry for each composite key to primary.

        Expired entries are included by default because they still exist in
        the local cache and may reveal an unreplayed primary gap.  Evicted rows
        are excluded because they are no longer cache residents.
        """

        cache_entries = self.cache.all_entries(include_evicted=False)
        if not include_expired:
            cache_entries = [
                entry for entry in cache_entries if entry.state == "active"
            ]
        cache_map = {entry.composite_key: entry for entry in cache_entries}
        primary_map = {
            row["composite_key"]: row for row in self.primary.all_records()
        }
        mismatches: list[dict[str, Any]] = []
        cache_only: list[dict[str, Any]] = []
        primary_only: list[dict[str, Any]] = []
        identical_count = 0
        tolerance = abs(float(value_tolerance))

        for composite_key in sorted(set(cache_map) | set(primary_map)):
            entry = cache_map.get(composite_key)
            primary_row = primary_map.get(composite_key)
            if entry is not None and primary_row is not None:
                value_equal = abs(entry.value - float(primary_row["value"])) <= tolerance
                status_equal = entry.status_code == int(primary_row["status_code"])
                if value_equal and status_equal:
                    identical_count += 1
                    continue
                mismatch_fields = []
                if not value_equal:
                    mismatch_fields.append("value")
                if not status_equal:
                    mismatch_fields.append("status_code")
                mismatches.append(
                    {
                        "composite_key": composite_key,
                        "mismatch_fields": mismatch_fields,
                        "cache": {
                            "value": entry.value,
                            "status_code": entry.status_code,
                            "write_seq": entry.write_seq,
                            "state": entry.state,
                        },
                        "primary": {
                            "value": float(primary_row["value"]),
                            "status_code": int(primary_row["status_code"]),
                            "write_seq": int(primary_row["write_seq"]),
                        },
                    }
                )
            elif entry is not None:
                cache_only.append(
                    {
                        "composite_key": composite_key,
                        **entry.key.as_dict(),
                        "value": entry.value,
                        "status_code": entry.status_code,
                        "write_seq": entry.write_seq,
                        "state": entry.state,
                        "ack_state": entry.ack_state,
                    }
                )
            else:
                assert primary_row is not None
                primary_only.append(
                    {
                        "composite_key": composite_key,
                        "plant_id": primary_row["plant_id"],
                        "process_section": primary_row["process_section"],
                        "item_code": primary_row["item_code"],
                        "sample_ts_ms": int(primary_row["sample_ts_ms"]),
                        "value": float(primary_row["value"]),
                        "status_code": int(primary_row["status_code"]),
                        "write_seq": int(primary_row["write_seq"]),
                    }
                )
        return ReconcileReport(
            checked_at_ms=self.clock.now_ms,
            cache_entry_count=len(cache_entries),
            primary_record_count=len(primary_map),
            identical_count=identical_count,
            value_mismatch=tuple(mismatches),
            cache_only=tuple(cache_only),
            primary_only=tuple(primary_only),
        )

    def expire_entries(self, now_ms: Optional[int] = None) -> list[CacheEntry]:
        return self.cache.expire_entries(now_ms)

    def enforce_capacity(
        self, *, capacity: Optional[int] = None
    ) -> list[dict[str, Any]]:
        return self.cache.enforce_capacity(
            now_ms=self.clock.now_ms, capacity=capacity
        )

    def query_stats(self) -> dict[str, Any]:
        return self.cache.query_stats()

    def eviction_manifest(self) -> list[dict[str, Any]]:
        return self.cache.list_evictions()

    def close(self) -> None:
        self.cache.close()
        self.primary.close()

