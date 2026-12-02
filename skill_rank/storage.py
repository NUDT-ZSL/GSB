from __future__ import annotations

import sqlite3
import threading
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator, Sequence

from .domain import BatchPayload, Settings, SkillObservation
from .ranking import RankedSkill, ReorderSummary, increment_partition, rank_partition


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


_SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_seq INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL UNIQUE,
    logical_time TEXT NOT NULL,
    checksum TEXT NOT NULL,
    record_count INTEGER NOT NULL,
    observation_count INTEGER NOT NULL,
    source_path TEXT NOT NULL,
    status TEXT NOT NULL CHECK (status IN ('processing', 'completed', 'failed')),
    started_at TEXT NOT NULL,
    completed_at TEXT
);

CREATE TABLE IF NOT EXISTS raw_records (
    batch_seq INTEGER NOT NULL,
    record_index INTEGER NOT NULL,
    job_id TEXT NOT NULL,
    category TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    heat INTEGER NOT NULL,
    logical_time TEXT NOT NULL,
    PRIMARY KEY (batch_seq, record_index, skill_name),
    FOREIGN KEY (batch_seq) REFERENCES batches(batch_seq) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS raw_records_category_seq
    ON raw_records(category, batch_seq);

CREATE TABLE IF NOT EXISTS partition_state (
    category TEXT PRIMARY KEY,
    state_version TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    watermark_seq INTEGER NOT NULL,
    watermark_time TEXT NOT NULL,
    size INTEGER NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skill_state (
    category TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    heat INTEGER NOT NULL,
    row_number INTEGER NOT NULL,
    rank INTEGER NOT NULL,
    tie_start INTEGER NOT NULL,
    tie_size INTEGER NOT NULL,
    tie_ordinal INTEGER NOT NULL,
    window_start INTEGER NOT NULL,
    window_end INTEGER NOT NULL,
    window_size INTEGER NOT NULL,
    window_quantile REAL NOT NULL,
    is_tail_window INTEGER NOT NULL,
    PRIMARY KEY (category, skill_name),
    FOREIGN KEY (category) REFERENCES partition_state(category) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS skill_state_category_row
    ON skill_state(category, row_number);

CREATE TABLE IF NOT EXISTS audit_runs (
    batch_seq INTEGER PRIMARY KEY,
    batch_id TEXT NOT NULL,
    logical_time TEXT NOT NULL,
    touched_partition_count INTEGER NOT NULL,
    status TEXT NOT NULL,
    started_at TEXT NOT NULL,
    completed_at TEXT,
    FOREIGN KEY (batch_seq) REFERENCES batches(batch_seq) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_partitions (
    batch_seq INTEGER NOT NULL,
    category TEXT NOT NULL,
    old_size INTEGER NOT NULL,
    new_size INTEGER NOT NULL,
    input_skill_count INTEGER NOT NULL,
    resorted_element_count INTEGER NOT NULL,
    reorder_old_start INTEGER NOT NULL,
    reorder_old_end INTEGER NOT NULL,
    reorder_new_start INTEGER NOT NULL,
    reorder_new_end INTEGER NOT NULL,
    sequence_offset INTEGER NOT NULL,
    max_abs_row_number_delta INTEGER NOT NULL,
    max_abs_rank_delta INTEGER NOT NULL,
    state_version TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    logical_time TEXT NOT NULL,
    committed_at TEXT NOT NULL,
    PRIMARY KEY (batch_seq, category),
    FOREIGN KEY (batch_seq) REFERENCES batches(batch_seq) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS audit_moves (
    batch_seq INTEGER NOT NULL,
    category TEXT NOT NULL,
    skill_name TEXT NOT NULL,
    change_type TEXT NOT NULL,
    old_heat INTEGER,
    new_heat INTEGER,
    old_row_number INTEGER,
    new_row_number INTEGER,
    old_rank INTEGER,
    new_rank INTEGER,
    old_tie_size INTEGER,
    new_tie_size INTEGER,
    row_number_delta INTEGER NOT NULL,
    rank_delta INTEGER NOT NULL,
    PRIMARY KEY (batch_seq, category, skill_name),
    FOREIGN KEY (batch_seq, category)
        REFERENCES audit_partitions(batch_seq, category) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS recovery_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    category TEXT NOT NULL,
    reason TEXT NOT NULL,
    old_state_version TEXT,
    old_config_hash TEXT,
    old_watermark_seq INTEGER,
    new_watermark_seq INTEGER NOT NULL,
    rebuilt_size INTEGER NOT NULL,
    rebuilt_at TEXT NOT NULL
);
"""


class StateError(RuntimeError):
    """Raised when an incoming batch conflicts with the durable watermark."""


class SkillRankStore:
    def __init__(self, db_path: str | Path, settings: Settings):
        self.db_path = Path(db_path)
        self.settings = settings
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.execute("PRAGMA journal_mode = WAL")
        self.conn.execute("PRAGMA synchronous = FULL")
        self.conn.executescript(_SCHEMA)
        self._tx_lock = threading.RLock()
        self._ensure_meta()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "SkillRankStore":
        return self

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        with self._tx_lock:
            self.conn.execute("BEGIN IMMEDIATE")
            try:
                yield self.conn
            except BaseException:
                self.conn.execute("ROLLBACK")
                raise
            else:
                self.conn.execute("COMMIT")

    def _meta(self, key: str) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return None if row is None else str(row["value"])

    def _set_meta(self, conn: sqlite3.Connection, key: str, value: str) -> None:
        conn.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (key, value),
        )

    def _ensure_meta(self) -> None:
        defaults = {
            "schema_version": "1",
            "state_version": self.settings.state_version,
            "config_hash": self.settings.signature,
            "last_completed_batch_seq": "0",
            "last_completed_logical_time": "",
            "window_width": str(self.settings.window_width),
            "quantile": str(self.settings.quantile),
            "merge_policy": self.settings.merge_policy,
        }
        with self.transaction() as conn:
            for key, value in defaults.items():
                conn.execute(
                    "INSERT INTO meta(key, value) VALUES (?, ?) "
                    "ON CONFLICT(key) DO NOTHING",
                    (key, value),
                )
            existing_hash = self._meta("config_hash")
            if existing_hash != self.settings.signature:
                self._set_meta(conn, "state_version", self.settings.state_version)
                self._set_meta(conn, "config_hash", self.settings.signature)
                self._set_meta(conn, "window_width", str(self.settings.window_width))
                self._set_meta(conn, "quantile", str(self.settings.quantile))
                self._set_meta(conn, "merge_policy", self.settings.merge_policy)

    def initialize(self) -> dict[str, Any]:
        self.reconcile()
        return {
            "db": str(self.db_path),
            "config_hash": self.settings.signature,
            "partitions": self.partition_count(),
            "watermark_seq": self.watermark_seq(),
            "watermark_time": self.watermark_time(),
        }

    def watermark_seq(self) -> int:
        return int(self._meta("last_completed_batch_seq") or 0)

    def watermark_time(self) -> str:
        return self._meta("last_completed_logical_time") or ""

    def partition_count(self) -> int:
        return int(
            self.conn.execute("SELECT COUNT(*) AS count FROM partition_state").fetchone()[
                "count"
            ]
        )

    def _accepted_watermarks(self) -> dict[str, tuple[int, str]]:
        rows = self.conn.execute(
            """
            SELECT r.category, MAX(r.batch_seq) AS watermark_seq
            FROM raw_records AS r
            JOIN batches AS b ON b.batch_seq = r.batch_seq
            WHERE b.status = 'completed'
               OR EXISTS (
                   SELECT 1
                   FROM audit_partitions AS p
                   WHERE p.batch_seq = r.batch_seq
                     AND p.category = r.category
               )
            GROUP BY r.category
            """
        ).fetchall()
        watermarks: dict[str, tuple[int, str]] = {}
        for row in rows:
            category = str(row["category"])
            seq = int(row["watermark_seq"])
            time_row = self.conn.execute(
                "SELECT logical_time FROM batches WHERE batch_seq = ?", (seq,)
            ).fetchone()
            watermarks[category] = (
                seq,
                str(time_row["logical_time"]) if time_row else "",
            )
        return watermarks

    def _accepted_records(
        self, category: str, watermark_seq: int
    ) -> list[SkillObservation]:
        rows = self.conn.execute(
            """
            SELECT r.batch_seq, r.record_index, r.job_id, r.category,
                   r.skill_name, r.heat, r.logical_time
            FROM raw_records AS r
            JOIN batches AS b ON b.batch_seq = r.batch_seq
            WHERE r.category = ?
              AND r.batch_seq <= ?
              AND (
                    b.status = 'completed'
                    OR EXISTS (
                        SELECT 1 FROM audit_partitions AS p
                        WHERE p.batch_seq = r.batch_seq
                          AND p.category = r.category
                    )
              )
            ORDER BY r.batch_seq, r.record_index, r.skill_name
            """,
            (category, watermark_seq),
        ).fetchall()
        return [
            SkillObservation(
                batch_seq=int(row["batch_seq"]),
                record_index=int(row["record_index"]),
                job_id=str(row["job_id"]),
                category=str(row["category"]),
                skill_name=str(row["skill_name"]),
                heat=int(row["heat"]),
                logical_time=str(row["logical_time"]),
            )
            for row in rows
        ]

    def _replay_heat_totals(self, records: Sequence[SkillObservation]) -> dict[str, int]:
        if self.settings.merge_policy == "sum":
            totals: dict[str, int] = {}
            for item in records:
                totals[item.skill_name] = totals.get(item.skill_name, 0) + item.heat
            return totals

        by_batch: dict[int, dict[str, int]] = {}
        for item in records:
            batch_totals = by_batch.setdefault(item.batch_seq, {})
            batch_totals[item.skill_name] = (
                batch_totals.get(item.skill_name, 0) + item.heat
            )
        totals = {}
        for batch_seq in sorted(by_batch):
            totals.update(by_batch[batch_seq])
        return totals

    def _rebuild_partition(
        self,
        category: str,
        watermark_seq: int,
        watermark_time: str,
        reason: str,
        old_state: sqlite3.Row | None,
    ) -> list[RankedSkill]:
        records = self._accepted_records(category, watermark_seq)
        totals = self._replay_heat_totals(records)
        rows = rank_partition(
            category,
            totals.items(),
            window_width=self.settings.window_width,
            quantile=self.settings.quantile,
        )
        with self.transaction() as conn:
            conn.execute("DELETE FROM skill_state WHERE category = ?", (category,))
            self._write_partition_state(
                conn, category, watermark_seq, watermark_time, len(rows)
            )
            self._write_skill_rows(conn, rows)
            conn.execute(
                """
                INSERT INTO recovery_log(
                    category, reason, old_state_version, old_config_hash,
                    old_watermark_seq, new_watermark_seq, rebuilt_size, rebuilt_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    category,
                    reason,
                    str(old_state["state_version"]) if old_state else None,
                    str(old_state["config_hash"]) if old_state else None,
                    int(old_state["watermark_seq"]) if old_state else None,
                    watermark_seq,
                    len(rows),
                    _utc_now(),
                ),
            )
        return rows

    def _write_partition_state(
        self,
        conn: sqlite3.Connection,
        category: str,
        watermark_seq: int,
        watermark_time: str,
        size: int,
    ) -> None:
        conn.execute(
            """
            INSERT INTO partition_state(
                category, state_version, config_hash, watermark_seq,
                watermark_time, size, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(category) DO UPDATE SET
                state_version = excluded.state_version,
                config_hash = excluded.config_hash,
                watermark_seq = excluded.watermark_seq,
                watermark_time = excluded.watermark_time,
                size = excluded.size,
                updated_at = excluded.updated_at
            """,
            (
                category,
                self.settings.state_version,
                self.settings.signature,
                watermark_seq,
                watermark_time,
                size,
                _utc_now(),
            ),
        )

    def _write_skill_rows(
        self, conn: sqlite3.Connection, rows: Sequence[RankedSkill]
    ) -> None:
        conn.executemany(
            """
            INSERT INTO skill_state(
                category, skill_name, heat, row_number, rank, tie_start,
                tie_size, tie_ordinal, window_start, window_end, window_size,
                window_quantile, is_tail_window
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    row.category,
                    row.skill_name,
                    row.heat,
                    row.row_number,
                    row.rank,
                    row.tie_start,
                    row.tie_size,
                    row.tie_ordinal,
                    row.window_start,
                    row.window_end,
                    row.window_size,
                    row.window_quantile,
                    1 if row.is_tail_window else 0,
                )
                for row in rows
            ],
        )

    def reconcile(self) -> dict[str, Any]:
        accepted = self._accepted_watermarks()
        known_categories = set(self.settings.categories)
        known_categories.update(accepted)
        known_categories.update(
            str(row["category"])
            for row in self.conn.execute(
                "SELECT category FROM partition_state"
            ).fetchall()
        )
        rebuilt: list[dict[str, Any]] = []
        for category in sorted(known_categories):
            expected_seq, expected_time = accepted.get(category, (0, ""))
            state = self.conn.execute(
                "SELECT * FROM partition_state WHERE category = ?", (category,)
            ).fetchone()
            reason = None
            if state is None:
                reason = "missing_partition_state"
            elif str(state["state_version"]) != self.settings.state_version:
                reason = "state_version_mismatch"
            elif str(state["config_hash"]) != self.settings.signature:
                reason = "config_hash_mismatch"
            elif int(state["watermark_seq"]) != expected_seq:
                reason = "watermark_seq_mismatch"
            elif str(state["watermark_time"]) != expected_time:
                reason = "watermark_time_mismatch"
            elif int(state["size"]) != int(
                self.conn.execute(
                    "SELECT COUNT(*) AS count FROM skill_state WHERE category = ?",
                    (category,),
                ).fetchone()["count"]
            ):
                reason = "row_count_mismatch"
            if reason is None:
                continue
            rows = self._rebuild_partition(
                category, expected_seq, expected_time, reason, state
            )
            rebuilt.append(
                {
                    "category": category,
                    "reason": reason,
                    "watermark_seq": expected_seq,
                    "size": len(rows),
                }
            )
        return {
            "rebuilt_partitions": rebuilt,
            "rebuilt_count": len(rebuilt),
            "watermark_seq": self.watermark_seq(),
        }

    def _pending_batch(self) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM batches WHERE status = 'processing' ORDER BY batch_seq LIMIT 1"
        ).fetchone()

    def process_batch(
        self,
        payload: BatchPayload,
        *,
        stop_requested: Callable[[], bool] | None = None,
        after_partition: Callable[[str, dict[str, Any]], None] | None = None,
        reconcile_first: bool = True,
    ) -> dict[str, Any]:
        if reconcile_first:
            self.reconcile()
        should_stop = stop_requested or (lambda: False)

        pending = self._pending_batch()
        if pending is not None and int(pending["batch_seq"]) != payload.batch_seq:
            raise StateError(
                f"batch {int(pending['batch_seq'])} is still processing; "
                "resume it before accepting a later batch"
            )

        existing = self.conn.execute(
            "SELECT * FROM batches WHERE batch_seq = ?", (payload.batch_seq,)
        ).fetchone()
        if existing is not None:
            if str(existing["checksum"]) != payload.checksum:
                raise StateError(
                    f"batch_seq {payload.batch_seq} is already registered with a "
                    "different checksum"
                )
            if str(existing["status"]) == "completed":
                affected_categories = [
                    str(row["category"])
                    for row in self.conn.execute(
                        """
                        SELECT category FROM audit_partitions
                        WHERE batch_seq = ?
                        ORDER BY category
                        """,
                        (payload.batch_seq,),
                    ).fetchall()
                ]
                return {
                    "batch_id": payload.batch_id,
                    "batch_seq": payload.batch_seq,
                    "status": "already_processed",
                    "affected_partitions": affected_categories,
                    "updated_partitions": [],
                    "watermark_seq": self.watermark_seq(),
                }
            if str(existing["status"]) == "failed":
                with self.transaction() as conn:
                    conn.execute(
                        "UPDATE batches SET status = 'processing' WHERE batch_seq = ?",
                        (payload.batch_seq,),
                    )
        else:
            last_completed = self.watermark_seq()
            if payload.batch_seq <= last_completed:
                raise StateError(
                    f"batch_seq {payload.batch_seq} is below the committed watermark "
                    f"{last_completed}"
                )
            affected_categories = sorted(
                {
                    observation.category
                    for observation in payload.observations
                }
            )
            with self.transaction() as conn:
                conn.execute(
                    """
                    INSERT INTO batches(
                        batch_seq, batch_id, logical_time, checksum, record_count,
                        observation_count, source_path, status, started_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, 'processing', ?)
                    """,
                    (
                        payload.batch_seq,
                        payload.batch_id,
                        payload.logical_time,
                        payload.checksum,
                        payload.record_count,
                        len(payload.observations),
                        payload.source_path,
                        _utc_now(),
                    ),
                )
                conn.executemany(
                    """
                    INSERT INTO raw_records(
                        batch_seq, record_index, job_id, category,
                        skill_name, heat, logical_time
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    [
                        (
                            item.batch_seq,
                            item.record_index,
                            item.job_id,
                            item.category,
                            item.skill_name,
                            item.heat,
                            item.logical_time,
                        )
                        for item in payload.observations
                    ],
                )
                conn.execute(
                    """
                    INSERT INTO audit_runs(
                        batch_seq, batch_id, logical_time, touched_partition_count,
                        status, started_at
                    ) VALUES (?, ?, ?, ?, 'processing', ?)
                    """,
                    (
                        payload.batch_seq,
                        payload.batch_id,
                        payload.logical_time,
                        len(affected_categories),
                        _utc_now(),
                    ),
                )

        batch_totals = payload.totals_by_category()
        affected_categories = sorted(batch_totals)
        outcomes: list[dict[str, Any]] = []
        interrupted = False
        for category in affected_categories:
            if should_stop():
                interrupted = True
                break
            existing_audit = self.conn.execute(
                "SELECT 1 FROM audit_partitions WHERE batch_seq = ? AND category = ?",
                (payload.batch_seq, category),
            ).fetchone()
            if existing_audit is not None:
                continue
            outcome = self._apply_partition_update(
                payload, category, batch_totals[category]
            )
            outcomes.append(outcome)
            if after_partition is not None:
                after_partition(category, outcome)
            if should_stop():
                interrupted = True
                break

        done_count = int(
            self.conn.execute(
                "SELECT COUNT(*) AS count FROM audit_partitions WHERE batch_seq = ?",
                (payload.batch_seq,),
            ).fetchone()["count"]
        )
        all_done = done_count == len(affected_categories)
        if all_done:
            with self.transaction() as conn:
                conn.execute(
                    """
                    UPDATE batches
                    SET status = 'completed', completed_at = ?
                    WHERE batch_seq = ?
                    """,
                    (_utc_now(), payload.batch_seq),
                )
                conn.execute(
                    """
                    UPDATE audit_runs
                    SET status = 'completed', completed_at = ?,
                        touched_partition_count = ?
                    WHERE batch_seq = ?
                    """,
                    (_utc_now(), len(affected_categories), payload.batch_seq),
                )
                self._set_meta(conn, "last_completed_batch_seq", str(payload.batch_seq))
                self._set_meta(
                    conn, "last_completed_logical_time", payload.logical_time
                )
            status = "completed"
        else:
            with self.transaction() as conn:
                conn.execute(
                    """
                    UPDATE audit_runs
                    SET status = ?, touched_partition_count = ?
                    WHERE batch_seq = ?
                    """,
                    (
                        "interrupted" if interrupted else "processing",
                        done_count,
                        payload.batch_seq,
                    ),
                )
            status = "interrupted" if interrupted else "partial"

        return {
            "batch_id": payload.batch_id,
            "batch_seq": payload.batch_seq,
            "status": status,
            "logical_time": payload.logical_time,
            "affected_partitions": affected_categories,
            "updated_partitions": [item["category"] for item in outcomes],
            "partition_updates": outcomes,
            "completed_partition_count": done_count,
            "watermark_seq": self.watermark_seq(),
            "watermark_time": self.watermark_time(),
        }

    def _apply_partition_update(
        self,
        payload: BatchPayload,
        category: str,
        batch_totals: dict[str, int],
    ) -> dict[str, Any]:
        with self.transaction() as conn:
            # Recheck inside the write transaction so a committed partition is
            # idempotent even if a prior crash happened just before recovery.
            if conn.execute(
                "SELECT 1 FROM audit_partitions WHERE batch_seq = ? AND category = ?",
                (payload.batch_seq, category),
            ).fetchone():
                return {"category": category, "status": "already_committed"}
            old_rows = self.snapshot_partition(category)
            new_rows, summary = increment_partition(
                category,
                old_rows,
                batch_totals,
                window_width=self.settings.window_width,
                quantile=self.settings.quantile,
                merge_policy=self.settings.merge_policy,
            )
            conn.execute("DELETE FROM skill_state WHERE category = ?", (category,))
            self._write_partition_state(
                conn,
                category,
                payload.batch_seq,
                payload.logical_time,
                len(new_rows),
            )
            self._write_skill_rows(conn, new_rows)
            self._insert_audit(conn, payload, summary)
        result = summary.to_dict()
        result["state_version"] = self.settings.state_version
        result["logical_time"] = payload.logical_time
        return result

    def _insert_audit(
        self,
        conn: sqlite3.Connection,
        payload: BatchPayload,
        summary: ReorderSummary,
    ) -> None:
        conn.execute(
            """
            INSERT INTO audit_partitions(
                batch_seq, category, old_size, new_size, input_skill_count,
                resorted_element_count, reorder_old_start, reorder_old_end,
                reorder_new_start, reorder_new_end, sequence_offset,
                max_abs_row_number_delta, max_abs_rank_delta, state_version,
                config_hash, logical_time, committed_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payload.batch_seq,
                summary.category,
                summary.old_size,
                summary.new_size,
                summary.input_skill_count,
                summary.resorted_element_count,
                summary.reorder_old_start,
                summary.reorder_old_end,
                summary.reorder_new_start,
                summary.reorder_new_end,
                summary.sequence_offset,
                summary.max_abs_row_number_delta,
                summary.max_abs_rank_delta,
                self.settings.state_version,
                self.settings.signature,
                payload.logical_time,
                _utc_now(),
            ),
        )
        conn.executemany(
            """
            INSERT INTO audit_moves(
                batch_seq, category, skill_name, change_type, old_heat, new_heat,
                old_row_number, new_row_number, old_rank, new_rank,
                old_tie_size, new_tie_size, row_number_delta, rank_delta
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    payload.batch_seq,
                    summary.category,
                    move.skill_name,
                    move.change_type,
                    move.old_heat,
                    move.new_heat,
                    move.old_row_number,
                    move.new_row_number,
                    move.old_rank,
                    move.new_rank,
                    move.old_tie_size,
                    move.new_tie_size,
                    move.row_number_delta,
                    move.rank_delta,
                )
                for move in summary.moves
            ],
        )

    def snapshot_partition(self, category: str) -> list[RankedSkill]:
        rows = self.conn.execute(
            """
            SELECT * FROM skill_state
            WHERE category = ?
            ORDER BY row_number
            """,
            (category,),
        ).fetchall()
        return [self._row_to_ranked(row) for row in rows]

    def _row_to_ranked(self, row: sqlite3.Row) -> RankedSkill:
        return RankedSkill(
            category=str(row["category"]),
            skill_name=str(row["skill_name"]),
            heat=int(row["heat"]),
            row_number=int(row["row_number"]),
            rank=int(row["rank"]),
            tie_start=int(row["tie_start"]),
            tie_size=int(row["tie_size"]),
            tie_ordinal=int(row["tie_ordinal"]),
            window_start=int(row["window_start"]),
            window_end=int(row["window_end"]),
            window_size=int(row["window_size"]),
            window_quantile=float(row["window_quantile"]),
            is_tail_window=bool(row["is_tail_window"]),
        )

    def all_partition_categories(self) -> list[str]:
        return [
            str(row["category"])
            for row in self.conn.execute(
                "SELECT category FROM partition_state ORDER BY category"
            ).fetchall()
        ]

    def snapshot(self) -> dict[str, Any]:
        partitions = []
        for category in self.all_partition_categories():
            state = self.conn.execute(
                "SELECT * FROM partition_state WHERE category = ?", (category,)
            ).fetchone()
            rows = self.snapshot_partition(category)
            partitions.append(
                {
                    "category": category,
                    "state_version": str(state["state_version"]),
                    "config_hash": str(state["config_hash"]),
                    "watermark_seq": int(state["watermark_seq"]),
                    "watermark_time": str(state["watermark_time"]),
                    "size": len(rows),
                    "ordered_index": [row.skill_name for row in rows],
                    "rankings": [row.to_dict() for row in rows],
                    "windows": [
                        {
                            "skill_name": row.skill_name,
                            "ordered_start": row.window_start,
                            "ordered_end": row.window_end,
                            "size": row.window_size,
                            "quantile": row.window_quantile,
                            "is_tail_window": row.is_tail_window,
                        }
                        for row in rows
                    ],
                }
            )
        return {
            "state_version": self.settings.state_version,
            "config_hash": self.settings.signature,
            "window_width": self.settings.window_width,
            "quantile": self.settings.quantile,
            "merge_policy": self.settings.merge_policy,
            "watermark_seq": self.watermark_seq(),
            "watermark_time": self.watermark_time(),
            "partitions": partitions,
        }

    def audit(self, batch_ref: str | int, category: str | None = None) -> dict[str, Any]:
        if isinstance(batch_ref, int) or str(batch_ref).isdigit():
            batch = self.conn.execute(
                "SELECT * FROM batches WHERE batch_seq = ?", (int(batch_ref),)
            ).fetchone()
        else:
            batch = self.conn.execute(
                "SELECT * FROM batches WHERE batch_id = ?", (str(batch_ref),)
            ).fetchone()
        if batch is None:
            raise KeyError(f"unknown batch: {batch_ref}")
        run = self.conn.execute(
            "SELECT * FROM audit_runs WHERE batch_seq = ?", (batch["batch_seq"],)
        ).fetchone()
        partition_rows = self.conn.execute(
            "SELECT * FROM audit_partitions WHERE batch_seq = ? ORDER BY category",
            (batch["batch_seq"],),
        ).fetchall()
        if category is not None:
            partition_rows = [
                row for row in partition_rows if str(row["category"]) == category
            ]
        partitions = []
        for row in partition_rows:
            moves = self.conn.execute(
                """
                SELECT * FROM audit_moves
                WHERE batch_seq = ? AND category = ?
                ORDER BY COALESCE(new_row_number, 2147483647), skill_name
                """,
                (batch["batch_seq"], row["category"]),
            ).fetchall()
            partitions.append(
                {
                    "touched": True,
                    "category": str(row["category"]),
                    "old_size": int(row["old_size"]),
                    "new_size": int(row["new_size"]),
                    "input_skill_count": int(row["input_skill_count"]),
                    "resorted_element_count": int(row["resorted_element_count"]),
                    "reorder_old_start": int(row["reorder_old_start"]),
                    "reorder_old_end": int(row["reorder_old_end"]),
                    "reorder_new_start": int(row["reorder_new_start"]),
                    "reorder_new_end": int(row["reorder_new_end"]),
                    "sequence_offset": int(row["sequence_offset"]),
                    "max_abs_row_number_delta": int(row["max_abs_row_number_delta"]),
                    "max_abs_rank_delta": int(row["max_abs_rank_delta"]),
                    "state_version": str(row["state_version"]),
                    "logical_time": str(row["logical_time"]),
                    "moves": [dict(move) for move in moves],
                }
            )
        if category is not None and not partitions:
            partitions.append({"touched": False, "category": category})
        return {
            "batch_id": str(batch["batch_id"]),
            "batch_seq": int(batch["batch_seq"]),
            "batch_status": str(batch["status"]),
            "logical_time": str(batch["logical_time"]),
            "touched_partition_count": int(run["touched_partition_count"])
            if run
            else 0,
            "audit_status": str(run["status"]) if run else "missing",
            "partitions": partitions,
        }

    def status(self) -> dict[str, Any]:
        pending = self._pending_batch()
        batch_count = int(
            self.conn.execute("SELECT COUNT(*) AS count FROM batches").fetchone()["count"]
        )
        completed_count = int(
            self.conn.execute(
                "SELECT COUNT(*) AS count FROM batches WHERE status = 'completed'"
            ).fetchone()["count"]
        )
        return {
            "db": str(self.db_path),
            "state_version": self.settings.state_version,
            "config_hash": self.settings.signature,
            "watermark_seq": self.watermark_seq(),
            "watermark_time": self.watermark_time(),
            "partition_count": self.partition_count(),
            "batch_count": batch_count,
            "completed_batch_count": completed_count,
            "pending_batch": (
                {
                    "batch_id": str(pending["batch_id"]),
                    "batch_seq": int(pending["batch_seq"]),
                    "logical_time": str(pending["logical_time"]),
                }
                if pending
                else None
            ),
            "recovery_events": [
                dict(row)
                for row in self.conn.execute(
                    "SELECT * FROM recovery_log ORDER BY id"
                ).fetchall()
            ],
        }

    def accepted_observations(self) -> list[SkillObservation]:
        """Return all observations belonging to completed batches."""

        rows = self.conn.execute(
            """
            SELECT r.batch_seq, r.record_index, r.job_id, r.category,
                   r.skill_name, r.heat, r.logical_time
            FROM raw_records AS r
            JOIN batches AS b ON b.batch_seq = r.batch_seq
            WHERE b.status = 'completed'
            ORDER BY r.batch_seq, r.record_index, r.skill_name
            """
        ).fetchall()
        return [
            SkillObservation(
                batch_seq=int(row["batch_seq"]),
                record_index=int(row["record_index"]),
                job_id=str(row["job_id"]),
                category=str(row["category"]),
                skill_name=str(row["skill_name"]),
                heat=int(row["heat"]),
                logical_time=str(row["logical_time"]),
            )
            for row in rows
        ]

    def find_batch(self, batch_ref: str | int) -> sqlite3.Row | None:
        if isinstance(batch_ref, int) or str(batch_ref).isdigit():
            return self.conn.execute(
                "SELECT * FROM batches WHERE batch_seq = ?", (int(batch_ref),)
            ).fetchone()
        return self.conn.execute(
            "SELECT * FROM batches WHERE batch_id = ?", (str(batch_ref),)
        ).fetchone()
