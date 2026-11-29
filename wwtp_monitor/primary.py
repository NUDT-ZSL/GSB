"""A local SQLite primary-store simulator.

Keeping the primary store in its own SQLite file makes failover tests
realistic: the cache database can be inspected independently and replaying a
record is a distinct write operation.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Iterable, Optional, Sequence

from .clock import LogicalClock
from .models import Measurement, QuerySpec


class PrimaryUnavailableError(RuntimeError):
    """Raised when a write cannot reach the simulated primary store."""


class PrimaryStore:
    def __init__(
        self,
        path: str | Path,
        *,
        clock: Optional[LogicalClock] = None,
        available: bool = True,
    ) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.clock = clock or LogicalClock()
        self._available = bool(available)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self.path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA synchronous=FULL")
        self._initialize()

    def _initialize(self) -> None:
        with self._conn:
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS primary_records (
                    composite_key TEXT PRIMARY KEY,
                    plant_id TEXT NOT NULL,
                    process_section TEXT NOT NULL,
                    item_code TEXT NOT NULL,
                    sample_ts_ms INTEGER NOT NULL,
                    value REAL NOT NULL,
                    status_code INTEGER NOT NULL,
                    write_seq INTEGER NOT NULL,
                    received_at_ms INTEGER NOT NULL
                )
                """
            )
            self._conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_primary_filter
                ON primary_records (sample_ts_ms, process_section, item_code)
                """
            )
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS primary_meta (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL
                )
                """
            )

    @property
    def available(self) -> bool:
        return self._available

    def set_available(self, available: bool) -> None:
        self._available = bool(available)

    def write(self, record: Measurement, write_seq: int) -> bool:
        """Write one sample; duplicates are idempotent.

        An older sequence cannot overwrite a newer primary value for the same
        composite key.  This protects reconciliation from delayed replay.
        """

        if not self._available:
            raise PrimaryUnavailableError("primary store is unavailable")
        with self._lock, self._conn:
            row = self._conn.execute(
                "SELECT write_seq FROM primary_records WHERE composite_key = ?",
                (record.key.text,),
            ).fetchone()
            if row is not None and int(row["write_seq"]) >= int(write_seq):
                return False
            self._conn.execute(
                """
                INSERT INTO primary_records (
                    composite_key, plant_id, process_section, item_code,
                    sample_ts_ms, value, status_code, write_seq, received_at_ms
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(composite_key) DO UPDATE SET
                    plant_id=excluded.plant_id,
                    process_section=excluded.process_section,
                    item_code=excluded.item_code,
                    sample_ts_ms=excluded.sample_ts_ms,
                    value=excluded.value,
                    status_code=excluded.status_code,
                    write_seq=excluded.write_seq,
                    received_at_ms=excluded.received_at_ms
                """,
                (
                    record.key.text,
                    record.plant_id,
                    record.process_section,
                    record.item_code,
                    record.sample_ts_ms,
                    float(record.value),
                    record.status_code,
                    int(write_seq),
                    self.clock.now_ms,
                ),
            )
            return True

    def get(self, composite_key: str) -> dict | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM primary_records WHERE composite_key = ?",
                (composite_key,),
            ).fetchone()
        return dict(row) if row is not None else None

    def query(self, spec: QuerySpec) -> list[dict]:
        if not spec.sections or not spec.item_codes:
            return []
        clauses = [
            "sample_ts_ms BETWEEN ? AND ?",
            f"process_section IN ({self._placeholders(len(spec.sections))})",
            f"item_code IN ({self._placeholders(len(spec.item_codes))})",
        ]
        params: list[object] = [spec.start_ts_ms, spec.end_ts_ms]
        params.extend(sorted(spec.sections))
        params.extend(sorted(spec.item_codes))
        if spec.plant_ids is not None:
            if not spec.plant_ids:
                return []
            clauses.append(f"plant_id IN ({self._placeholders(len(spec.plant_ids))})")
            params.extend(sorted(spec.plant_ids))
        sql = (
            "SELECT * FROM primary_records WHERE "
            + " AND ".join(clauses)
            + " ORDER BY sample_ts_ms ASC, write_seq ASC"
        )
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def all_records(self) -> list[dict]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM primary_records ORDER BY composite_key"
            ).fetchall()
        return [dict(row) for row in rows]

    def count(self) -> int:
        with self._lock:
            return int(
                self._conn.execute("SELECT COUNT(*) FROM primary_records").fetchone()[0]
            )

    def close(self) -> None:
        self._conn.close()

    @staticmethod
    def _placeholders(count: int) -> str:
        return ", ".join("?" for _ in range(count))

