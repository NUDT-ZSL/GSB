"""SQLite-backed, time-partitioned monitoring cache."""

from __future__ import annotations

import sqlite3
import threading
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Optional

from .clock import LogicalClock
from .models import CompositeKey, Measurement, QuerySpec


ENTRY_STATES = frozenset({"active", "expired", "evicted"})
PENDING_ACK_STATES = frozenset({"pending", "failed"})


@dataclass(frozen=True)
class CacheEntry:
    composite_key: str
    plant_id: str
    process_section: str
    item_code: str
    sample_ts_ms: int
    value: float
    status_code: int
    write_seq: int
    partition_id: str
    written_at_ms: int
    expires_at_ms: int
    state: str
    ack_state: str
    failure_reason: str | None
    retry_required: bool
    replay_attempts: int
    last_replay_at_ms: int | None
    evicted_at_ms: int | None = None
    eviction_reason: str | None = None

    @property
    def key(self) -> CompositeKey:
        return CompositeKey(
            self.plant_id,
            self.process_section,
            self.item_code,
            self.sample_ts_ms,
        )

    @property
    def measurement(self) -> Measurement:
        return Measurement(
            self.plant_id,
            self.process_section,
            self.item_code,
            self.sample_ts_ms,
            self.value,
            self.status_code,
        )

    @property
    def pending_replay(self) -> bool:
        return self.state != "evicted" and self.ack_state in PENDING_ACK_STATES

    def as_dict(self) -> dict[str, Any]:
        return {
            "composite_key": self.composite_key,
            "plant_id": self.plant_id,
            "process_section": self.process_section,
            "item_code": self.item_code,
            "sample_ts_ms": self.sample_ts_ms,
            "value": self.value,
            "status_code": self.status_code,
            "write_seq": self.write_seq,
            "partition_id": self.partition_id,
            "written_at_ms": self.written_at_ms,
            "expires_at_ms": self.expires_at_ms,
            "state": self.state,
            "ack_state": self.ack_state,
            "failure_reason": self.failure_reason,
            "retry_required": self.retry_required,
            "replay_attempts": self.replay_attempts,
            "last_replay_at_ms": self.last_replay_at_ms,
            "evicted_at_ms": self.evicted_at_ms,
            "eviction_reason": self.eviction_reason,
        }


@dataclass(frozen=True)
class CacheQueryResult:
    entries: tuple[CacheEntry, ...]

    def __len__(self) -> int:
        return len(self.entries)

    @property
    def measurements(self) -> tuple[Measurement, ...]:
        return tuple(entry.measurement for entry in self.entries)

    @property
    def write_sequences(self) -> tuple[int, ...]:
        return tuple(entry.write_seq for entry in self.entries)


class TimePartitionedCache:
    """A cache whose entries are partitioned by sample time window.

    The write sequence is allocated and persisted in the same SQLite
    transaction as the cache upsert.  A process restart therefore continues at
    the next sequence without relying on in-memory state.
    """

    def __init__(
        self,
        db_path: str | Path,
        *,
        partition_ms: int = 60_000,
        ttl_ms: int = 300_000,
        capacity: int = 1_000,
        clock: Optional[LogicalClock] = None,
    ) -> None:
        if partition_ms <= 0:
            raise ValueError("partition_ms must be positive")
        if ttl_ms < 0:
            raise ValueError("ttl_ms must be non-negative")
        if capacity < 0:
            raise ValueError("capacity must be non-negative")
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        self.partition_ms = int(partition_ms)
        self.ttl_ms = int(ttl_ms)
        self.capacity = int(capacity)
        self.clock = clock or LogicalClock()
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._conn.execute("PRAGMA foreign_keys=OFF")
        self._initialize()

    def _initialize(self) -> None:
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS cache_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS partitions (
                    partition_id TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    window_start_ms INTEGER NOT NULL,
                    window_end_ms INTEGER NOT NULL,
                    created_at_ms INTEGER NOT NULL,
                    last_write_at_ms INTEGER NOT NULL,
                    UNIQUE (plant_id, window_start_ms)
                );

                CREATE TABLE IF NOT EXISTS writes (
                    write_seq INTEGER PRIMARY KEY,
                    composite_key TEXT NOT NULL,
                    plant_id TEXT NOT NULL,
                    process_section TEXT NOT NULL,
                    item_code TEXT NOT NULL,
                    sample_ts_ms INTEGER NOT NULL,
                    value REAL NOT NULL,
                    status_code INTEGER NOT NULL,
                    written_at_ms INTEGER NOT NULL,
                    partition_id TEXT NOT NULL,
                    is_current INTEGER NOT NULL DEFAULT 1,
                    superseded_by_seq INTEGER
                );

                CREATE INDEX IF NOT EXISTS idx_writes_key
                ON writes (composite_key, write_seq);

                CREATE TABLE IF NOT EXISTS cache_entries (
                    composite_key TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    process_section TEXT NOT NULL,
                    item_code TEXT NOT NULL,
                    sample_ts_ms INTEGER NOT NULL,
                    value REAL NOT NULL,
                    status_code INTEGER NOT NULL,
                    write_seq INTEGER NOT NULL UNIQUE,
                    partition_id TEXT NOT NULL,
                    written_at_ms INTEGER NOT NULL,
                    expires_at_ms INTEGER NOT NULL,
                    state TEXT NOT NULL,
                    ack_state TEXT NOT NULL,
                    failure_reason TEXT,
                    retry_required INTEGER NOT NULL DEFAULT 0,
                    replay_attempts INTEGER NOT NULL DEFAULT 0,
                    last_replay_at_ms INTEGER,
                    expired_at_ms INTEGER,
                    evicted_at_ms INTEGER,
                    eviction_reason TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_cache_query
                ON cache_entries (
                    state, sample_ts_ms, process_section, item_code, write_seq
                );

                CREATE INDEX IF NOT EXISTS idx_cache_replay
                ON cache_entries (ack_state, state, write_seq);

                CREATE TABLE IF NOT EXISTS eviction_queue (
                    queue_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    composite_key TEXT NOT NULL,
                    write_seq INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    queued_at_ms INTEGER NOT NULL,
                    state TEXT NOT NULL DEFAULT 'pending',
                    processed_at_ms INTEGER,
                    UNIQUE (composite_key, write_seq)
                );

                CREATE TABLE IF NOT EXISTS evictions (
                    eviction_order INTEGER PRIMARY KEY AUTOINCREMENT,
                    composite_key TEXT NOT NULL,
                    write_seq INTEGER NOT NULL,
                    reason TEXT NOT NULL,
                    expires_at_ms INTEGER NOT NULL,
                    evicted_at_ms INTEGER NOT NULL,
                    UNIQUE (composite_key, write_seq)
                );

                CREATE TABLE IF NOT EXISTS query_log (
                    request_seq INTEGER PRIMARY KEY AUTOINCREMENT,
                    request_id TEXT NOT NULL,
                    requested_at_ms INTEGER NOT NULL,
                    plant_ids_json TEXT NOT NULL,
                    sections_json TEXT NOT NULL,
                    item_codes_json TEXT NOT NULL,
                    start_ts_ms INTEGER NOT NULL,
                    end_ts_ms INTEGER NOT NULL,
                    path TEXT NOT NULL,
                    cache_candidate_count INTEGER NOT NULL,
                    returned_count INTEGER NOT NULL,
                    duration_ns INTEGER NOT NULL
                );

                CREATE INDEX IF NOT EXISTS idx_query_log_path
                ON query_log (path, request_seq);

                CREATE TABLE IF NOT EXISTS replay_events (
                    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
                    write_seq INTEGER NOT NULL,
                    composite_key TEXT NOT NULL,
                    attempted_at_ms INTEGER NOT NULL,
                    outcome TEXT NOT NULL,
                    failure_reason TEXT
                );

                CREATE INDEX IF NOT EXISTS idx_replay_events_seq
                ON replay_events (write_seq, event_id);
                """
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO cache_meta (key, value) VALUES ('next_write_seq', '1')"
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO cache_meta (key, value) VALUES ('schema_version', '1')"
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO cache_meta (key, value) VALUES ('partition_ms', ?)",
                (str(self.partition_ms),),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO cache_meta (key, value) VALUES ('ttl_ms', ?)",
                (str(self.ttl_ms),),
            )
            self._conn.execute(
                "INSERT OR IGNORE INTO cache_meta (key, value) VALUES ('capacity', ?)",
                (str(self.capacity),),
            )
            max_seq_row = self._conn.execute(
                "SELECT COALESCE(MAX(write_seq), 0) AS max_seq FROM writes"
            ).fetchone()
            expected_next = max(1, int(max_seq_row["max_seq"]) + 1)
            self._conn.execute(
                "UPDATE cache_meta SET value = ? WHERE key = 'next_write_seq'",
                (str(expected_next),),
            )

    @property
    def next_write_seq(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT value FROM cache_meta WHERE key = 'next_write_seq'"
            ).fetchone()
        return int(row["value"]) if row is not None else 1

    @property
    def last_write_seq(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COALESCE(MAX(write_seq), 0) AS max_seq FROM writes"
            ).fetchone()
        return int(row["max_seq"])

    def _window_start(self, sample_ts_ms: int) -> int:
        return (sample_ts_ms // self.partition_ms) * self.partition_ms

    def partition_id_for(self, plant_id: str, sample_ts_ms: int) -> str:
        start = self._window_start(sample_ts_ms)
        return f"{plant_id}{FIELD_PARTITION_SEPARATOR}{start}"

    def write(
        self,
        record: Measurement,
        *,
        written_at_ms: Optional[int] = None,
        ttl_ms: Optional[int] = None,
    ) -> CacheEntry:
        """Persist a write and atomically allocate the next write sequence.

        A newer observation with the same composite key replaces the current
        cache entry.  The old journal row remains for audit, while the cache
        and replay view contain exactly one row per composite key.
        """

        written = self.clock.now_ms if written_at_ms is None else int(written_at_ms)
        ttl = self.ttl_ms if ttl_ms is None else int(ttl_ms)
        if ttl < 0:
            raise ValueError("ttl_ms must be non-negative")
        if written < 0:
            raise ValueError("written_at_ms must be non-negative")
        expires = written + ttl
        window_start = self._window_start(record.sample_ts_ms)
        window_end = window_start + self.partition_ms - 1
        partition_id = self.partition_id_for(record.plant_id, record.sample_ts_ms)

        with self._lock, self._conn:
            meta_row = self._conn.execute(
                "SELECT value FROM cache_meta WHERE key = 'next_write_seq'"
            ).fetchone()
            write_seq = int(meta_row["value"])
            self._conn.execute(
                "UPDATE cache_meta SET value = ? WHERE key = 'next_write_seq'",
                (str(write_seq + 1),),
            )

            old_entry = self._conn.execute(
                "SELECT write_seq FROM cache_entries WHERE composite_key = ?",
                (record.key.text,),
            ).fetchone()
            if old_entry is not None:
                self._conn.execute(
                    """
                    UPDATE writes
                    SET is_current = 0, superseded_by_seq = ?
                    WHERE write_seq = ?
                    """,
                    (write_seq, int(old_entry["write_seq"])),
                )
                # A replaced key must never leave a stale replay/eviction
                # candidate behind.
                self._conn.execute(
                    "DELETE FROM eviction_queue WHERE composite_key = ? AND state = 'pending'",
                    (record.key.text,),
                )

            self._conn.execute(
                """
                INSERT INTO partitions (
                    partition_id, plant_id, window_start_ms, window_end_ms,
                    created_at_ms, last_write_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?)
                ON CONFLICT(partition_id) DO UPDATE SET
                    last_write_at_ms=excluded.last_write_at_ms
                """,
                (
                    partition_id,
                    record.plant_id,
                    window_start,
                    window_end,
                    written,
                    written,
                ),
            )
            self._conn.execute(
                """
                INSERT INTO writes (
                    write_seq, composite_key, plant_id, process_section,
                    item_code, sample_ts_ms, value, status_code, written_at_ms,
                    partition_id, is_current, superseded_by_seq
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, NULL)
                """,
                (
                    write_seq,
                    record.key.text,
                    record.plant_id,
                    record.process_section,
                    record.item_code,
                    record.sample_ts_ms,
                    float(record.value),
                    record.status_code,
                    written,
                    partition_id,
                ),
            )
            self._conn.execute(
                """
                INSERT INTO cache_entries (
                    composite_key, plant_id, process_section, item_code,
                    sample_ts_ms, value, status_code, write_seq, partition_id,
                    written_at_ms, expires_at_ms, state, ack_state,
                    failure_reason, retry_required, replay_attempts,
                    last_replay_at_ms, expired_at_ms, evicted_at_ms,
                    eviction_reason
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', 'pending',
                    NULL, 0, 0, NULL, NULL, NULL, NULL
                )
                ON CONFLICT(composite_key) DO UPDATE SET
                    plant_id=excluded.plant_id,
                    process_section=excluded.process_section,
                    item_code=excluded.item_code,
                    sample_ts_ms=excluded.sample_ts_ms,
                    value=excluded.value,
                    status_code=excluded.status_code,
                    write_seq=excluded.write_seq,
                    partition_id=excluded.partition_id,
                    written_at_ms=excluded.written_at_ms,
                    expires_at_ms=excluded.expires_at_ms,
                    state='active',
                    ack_state='pending',
                    failure_reason=NULL,
                    retry_required=0,
                    replay_attempts=0,
                    last_replay_at_ms=NULL,
                    expired_at_ms=NULL,
                    evicted_at_ms=NULL,
                    eviction_reason=NULL
                """,
                (
                    record.key.text,
                    record.plant_id,
                    record.process_section,
                    record.item_code,
                    record.sample_ts_ms,
                    float(record.value),
                    record.status_code,
                    write_seq,
                    partition_id,
                    written,
                    expires,
                ),
            )

        row = self._entry_row_by_seq(write_seq)
        if row is None:
            raise RuntimeError("cache write was not persisted")
        return self._row_to_entry(row)

    def expire_entries(self, now_ms: Optional[int] = None) -> list[CacheEntry]:
        """Move due entries out of the queryable set and enqueue them."""

        now = self.clock.now_ms if now_ms is None else int(now_ms)
        expired_keys: list[str] = []
        with self._lock, self._conn:
            rows = self._conn.execute(
                """
                SELECT composite_key
                FROM cache_entries
                WHERE state = 'active' AND expires_at_ms <= ?
                ORDER BY expires_at_ms ASC, write_seq ASC
                """,
                (now,),
            ).fetchall()
            for row in rows:
                composite_key = str(row["composite_key"])
                entry_row = self._conn.execute(
                    "SELECT write_seq, expires_at_ms FROM cache_entries WHERE composite_key = ?",
                    (composite_key,),
                ).fetchone()
                if entry_row is None:
                    continue
                self._conn.execute(
                    """
                    UPDATE cache_entries
                    SET state = 'expired', expired_at_ms = ?,
                        retry_required = CASE
                            WHEN ack_state IN ('pending', 'failed') THEN 1
                            ELSE retry_required
                        END
                    WHERE composite_key = ? AND state = 'active'
                    """,
                    (now, composite_key),
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO eviction_queue (
                        composite_key, write_seq, reason, queued_at_ms, state
                    ) VALUES (?, ?, 'ttl_expired', ?, 'pending')
                    """,
                    (composite_key, int(entry_row["write_seq"]), now),
                )
                expired_keys.append(composite_key)
        return self.entries_by_keys(expired_keys, include_evicted=True)

    def enforce_capacity(
        self,
        *,
        now_ms: Optional[int] = None,
        capacity: Optional[int] = None,
    ) -> list[dict[str, Any]]:
        """Evict expired entries first, then the shortest-expiry write.

        The cache includes expired-but-not-physically-removed rows in the
        capacity count.  Ties are resolved by the monotonically increasing
        write sequence.  Each eviction is persisted before it is returned.
        """

        now = self.clock.now_ms if now_ms is None else int(now_ms)
        limit = self.capacity if capacity is None else int(capacity)
        if limit < 0:
            raise ValueError("capacity must be non-negative")
        self.expire_entries(now)
        evicted: list[dict[str, Any]] = []
        with self._lock, self._conn:
            total = int(
                self._conn.execute(
                    "SELECT COUNT(*) FROM cache_entries WHERE state != 'evicted'"
                ).fetchone()[0]
            )
            needed = max(0, total - limit)
            if needed == 0:
                return []
            rows = self._conn.execute(
                """
                SELECT composite_key, write_seq, expires_at_ms
                FROM cache_entries
                WHERE state != 'evicted'
                ORDER BY
                    CASE state WHEN 'expired' THEN 0 ELSE 1 END,
                    expires_at_ms ASC,
                    write_seq ASC
                LIMIT ?
                """,
                (needed,),
            ).fetchall()
            for row in rows:
                composite_key = str(row["composite_key"])
                write_seq = int(row["write_seq"])
                expires_at = int(row["expires_at_ms"])
                current = self._conn.execute(
                    """
                    SELECT state, reason
                    FROM eviction_queue
                    WHERE composite_key = ? AND write_seq = ?
                    """,
                    (composite_key, write_seq),
                ).fetchone()
                if current is None:
                    self._conn.execute(
                        """
                        INSERT INTO eviction_queue (
                            composite_key, write_seq, reason, queued_at_ms,
                            state, processed_at_ms
                        ) VALUES (?, ?, 'capacity', ?, 'processed', ?)
                        """,
                        (composite_key, write_seq, now, now),
                    )
                    reason = "capacity"
                elif str(current["state"]) == "pending":
                    reason = str(current["reason"])
                    self._conn.execute(
                        """
                        UPDATE eviction_queue
                        SET state = 'processed', processed_at_ms = ?
                        WHERE composite_key = ? AND write_seq = ?
                        """,
                        (now, composite_key, write_seq),
                    )
                else:
                    reason = str(current["reason"])
                self._conn.execute(
                    """
                    UPDATE cache_entries
                    SET state = 'evicted', evicted_at_ms = ?,
                        eviction_reason = ?
                    WHERE composite_key = ? AND write_seq = ?
                    """,
                    (now, reason, composite_key, write_seq),
                )
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO evictions (
                        composite_key, write_seq, reason, expires_at_ms,
                        evicted_at_ms
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (composite_key, write_seq, reason, expires_at, now),
                )
                eviction_order = int(
                    self._conn.execute(
                        """
                        SELECT eviction_order FROM evictions
                        WHERE composite_key = ? AND write_seq = ?
                        """,
                        (composite_key, write_seq),
                    ).fetchone()["eviction_order"]
                )
                evicted.append(
                    {
                        "eviction_order": eviction_order,
                        "composite_key": composite_key,
                        "write_seq": write_seq,
                        "reason": reason,
                        "expires_at_ms": expires_at,
                        "evicted_at_ms": now,
                    }
                )
        return evicted

    def purge_evicted(self) -> int:
        """Physically remove evicted rows while retaining the audit manifest."""

        with self._lock, self._conn:
            cursor = self._conn.execute(
                "DELETE FROM cache_entries WHERE state = 'evicted'"
            )
            return int(cursor.rowcount)

    def query(
        self,
        spec: QuerySpec,
        *,
        now_ms: Optional[int] = None,
    ) -> CacheQueryResult:
        now = self.clock.now_ms if now_ms is None else int(now_ms)
        self.expire_entries(now)
        if not spec.sections or not spec.item_codes:
            return CacheQueryResult(())

        clauses = [
            "e.state = 'active'",
            "p.window_start_ms <= ?",
            "p.window_end_ms >= ?",
            "e.sample_ts_ms BETWEEN ? AND ?",
            f"e.process_section IN ({_placeholders(len(spec.sections))})",
            f"e.item_code IN ({_placeholders(len(spec.item_codes))})",
        ]
        params: list[object] = [spec.end_ts_ms, spec.start_ts_ms]
        params.extend([spec.start_ts_ms, spec.end_ts_ms])
        params.extend(sorted(spec.sections))
        params.extend(sorted(spec.item_codes))
        if spec.plant_ids is not None:
            if not spec.plant_ids:
                return CacheQueryResult(())
            clauses.append(f"e.plant_id IN ({_placeholders(len(spec.plant_ids))})")
            params.extend(sorted(spec.plant_ids))
        sql = f"""
            SELECT e.*
            FROM cache_entries e
            JOIN partitions p ON e.partition_id = p.partition_id
            WHERE {' AND '.join(clauses)}
            ORDER BY e.sample_ts_ms ASC, e.write_seq ASC
        """
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return CacheQueryResult(tuple(self._row_to_entry(row) for row in rows))

    def get_entry(self, composite_key: str) -> CacheEntry | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM cache_entries WHERE composite_key = ?",
                (composite_key,),
            ).fetchone()
        return self._row_to_entry(row) if row is not None else None

    def entries_by_keys(
        self, composite_keys: Iterable[str], *, include_evicted: bool = False
    ) -> list[CacheEntry]:
        keys = list(composite_keys)
        if not keys:
            return []
        placeholders = _placeholders(len(keys))
        clause = "" if include_evicted else " AND state != 'evicted'"
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM cache_entries
                WHERE composite_key IN ({placeholders}){clause}
                ORDER BY sample_ts_ms ASC, write_seq ASC
                """,
                keys,
            ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def all_entries(
        self, *, include_evicted: bool = False
    ) -> list[CacheEntry]:
        clause = "" if include_evicted else "WHERE state != 'evicted'"
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT * FROM cache_entries {clause}
                ORDER BY sample_ts_ms ASC, write_seq ASC
                """
            ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def queryable_entries(self) -> list[CacheEntry]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM cache_entries
                WHERE state = 'active'
                ORDER BY sample_ts_ms ASC, write_seq ASC
                """
            ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def unconfirmed_entries(self) -> list[CacheEntry]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM cache_entries
                WHERE state != 'evicted' AND ack_state IN ('pending', 'failed')
                ORDER BY write_seq ASC
                """
            ).fetchall()
        return [self._row_to_entry(row) for row in rows]

    def confirmed_count(self) -> int:
        with self._lock:
            return int(
                self._conn.execute(
                    """
                    SELECT COUNT(*) FROM cache_entries
                    WHERE state != 'evicted' AND ack_state = 'confirmed'
                    """
                ).fetchone()[0]
            )

    def mark_confirmed(self, write_seq: int, *, at_ms: Optional[int] = None) -> bool:
        at = self.clock.now_ms if at_ms is None else int(at_ms)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE cache_entries
                SET ack_state = 'confirmed', failure_reason = NULL,
                    retry_required = 0, replay_attempts = replay_attempts + 1,
                    last_replay_at_ms = ?
                WHERE write_seq = ? AND state != 'evicted'
                """,
                (at, int(write_seq)),
            )
            return cursor.rowcount > 0

    def mark_replay_failure(
        self,
        write_seq: int,
        reason: str,
        *,
        at_ms: Optional[int] = None,
    ) -> bool:
        at = self.clock.now_ms if at_ms is None else int(at_ms)
        with self._lock, self._conn:
            cursor = self._conn.execute(
                """
                UPDATE cache_entries
                SET ack_state = 'failed', failure_reason = ?,
                    retry_required = 1,
                    replay_attempts = replay_attempts + 1,
                    last_replay_at_ms = ?
                WHERE write_seq = ? AND state != 'evicted'
                """,
                (reason, at, int(write_seq)),
            )
            return cursor.rowcount > 0

    def record_replay_event(
        self,
        *,
        write_seq: int,
        composite_key: str,
        attempted_at_ms: int,
        outcome: str,
        failure_reason: str | None = None,
    ) -> None:
        if outcome not in {"success", "failure"}:
            raise ValueError("replay outcome must be success or failure")
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO replay_events (
                    write_seq, composite_key, attempted_at_ms, outcome,
                    failure_reason
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    int(write_seq),
                    composite_key,
                    int(attempted_at_ms),
                    outcome,
                    failure_reason,
                ),
            )

    def record_delivery_attempt(self, write_seq: int, *, at_ms: Optional[int] = None) -> None:
        """Increment attempt metadata for an initial write-through failure."""

        at = self.clock.now_ms if at_ms is None else int(at_ms)
        with self._lock, self._conn:
            self._conn.execute(
                """
                UPDATE cache_entries
                SET replay_attempts = replay_attempts + 1,
                    last_replay_at_ms = ?
                WHERE write_seq = ? AND state != 'evicted'
                """,
                (at, int(write_seq)),
            )

    def pending_evictions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM eviction_queue
                WHERE state = 'pending'
                ORDER BY queued_at_ms ASC, write_seq ASC
                """
            ).fetchall()
        return [dict(row) for row in rows]

    def list_evictions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM evictions ORDER BY eviction_order ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_partitions(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM partitions ORDER BY window_start_ms, plant_id"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_writes(self, *, limit: Optional[int] = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM writes ORDER BY write_seq ASC"
        params: tuple[object, ...] = ()
        if limit is not None:
            if limit < 0:
                raise ValueError("limit must be non-negative")
            sql += " LIMIT ?"
            params = (int(limit),)
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def _entry_row_by_seq(self, write_seq: int) -> sqlite3.Row | None:
        with self._lock:
            return self._conn.execute(
                "SELECT * FROM cache_entries WHERE write_seq = ?",
                (int(write_seq),),
            ).fetchone()

    def _row_to_entry(self, row: sqlite3.Row) -> CacheEntry:
        return CacheEntry(
            composite_key=str(row["composite_key"]),
            plant_id=str(row["plant_id"]),
            process_section=str(row["process_section"]),
            item_code=str(row["item_code"]),
            sample_ts_ms=int(row["sample_ts_ms"]),
            value=float(row["value"]),
            status_code=int(row["status_code"]),
            write_seq=int(row["write_seq"]),
            partition_id=str(row["partition_id"]),
            written_at_ms=int(row["written_at_ms"]),
            expires_at_ms=int(row["expires_at_ms"]),
            state=str(row["state"]),
            ack_state=str(row["ack_state"]),
            failure_reason=row["failure_reason"],
            retry_required=bool(row["retry_required"]),
            replay_attempts=int(row["replay_attempts"]),
            last_replay_at_ms=(
                int(row["last_replay_at_ms"])
                if row["last_replay_at_ms"] is not None
                else None
            ),
            evicted_at_ms=(
                int(row["evicted_at_ms"]) if row["evicted_at_ms"] is not None else None
            ),
            eviction_reason=row["eviction_reason"],
        )

    def log_query(
        self,
        *,
        request_id: str,
        requested_at_ms: int,
        spec: QuerySpec,
        path: str,
        cache_candidate_count: int,
        returned_count: int,
        duration_ns: int,
    ) -> None:
        import json

        if path not in {"cache", "primary"}:
            raise ValueError("query path must be 'cache' or 'primary'")
        with self._lock, self._conn:
            self._conn.execute(
                """
                INSERT INTO query_log (
                    request_id, requested_at_ms, plant_ids_json,
                    sections_json, item_codes_json, start_ts_ms, end_ts_ms,
                    path, cache_candidate_count, returned_count, duration_ns
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    request_id,
                    int(requested_at_ms),
                    json.dumps(
                        sorted(spec.plant_ids)
                        if spec.plant_ids is not None
                        else None
                    ),
                    json.dumps(sorted(spec.sections)),
                    json.dumps(sorted(spec.item_codes)),
                    spec.start_ts_ms,
                    spec.end_ts_ms,
                    path,
                    int(cache_candidate_count),
                    int(returned_count),
                    int(duration_ns),
                ),
            )

    def list_query_log(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM query_log ORDER BY request_seq ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def list_replay_events(self) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM replay_events ORDER BY event_id ASC"
            ).fetchall()
        return [dict(row) for row in rows]

    def query_stats(self) -> dict[str, Any]:
        by_path = {
            "cache": {
                "requests": 0,
                "returned_records": 0,
                "total_duration_ns": 0,
                "avg_response_ms": 0.0,
            },
            "primary": {
                "requests": 0,
                "returned_records": 0,
                "total_duration_ns": 0,
                "avg_response_ms": 0.0,
            },
        }
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT path, COUNT(*) AS requests,
                       COALESCE(SUM(returned_count), 0) AS returned_records,
                       COALESCE(SUM(duration_ns), 0) AS total_duration_ns
                FROM query_log
                GROUP BY path
                """
            ).fetchall()
        for row in rows:
            path = str(row["path"])
            if path not in by_path:
                continue
            requests = int(row["requests"])
            total_ns = int(row["total_duration_ns"])
            by_path[path] = {
                "requests": requests,
                "returned_records": int(row["returned_records"]),
                "total_duration_ns": total_ns,
                "avg_response_ms": (
                    (total_ns / requests) / 1_000_000 if requests else 0.0
                ),
            }
        total = {
            "requests": sum(item["requests"] for item in by_path.values()),
            "returned_records": sum(
                item["returned_records"] for item in by_path.values()
            ),
            "total_duration_ns": sum(
                item["total_duration_ns"] for item in by_path.values()
            ),
            "avg_response_ms": (
                sum(item["total_duration_ns"] for item in by_path.values())
                / sum(item["requests"] for item in by_path.values())
                / 1_000_000
                if sum(item["requests"] for item in by_path.values())
                else 0.0
            ),
        }
        return {
            "by_path": by_path,
            "total": total,
            "source": "query_log",
        }

    def metadata(self) -> dict[str, str]:
        with self._lock:
            rows = self._conn.execute("SELECT key, value FROM cache_meta").fetchall()
        return {str(row["key"]): str(row["value"]) for row in rows}

    def close(self) -> None:
        self._conn.close()


FIELD_PARTITION_SEPARATOR = "@"


def _placeholders(count: int) -> str:
    return ", ".join("?" for _ in range(count))

