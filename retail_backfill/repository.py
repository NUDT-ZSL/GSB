"""SQLite persistence with batch commit points and restart-safe queries."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from . import CHECKPOINT_VERSION, SCHEMA_VERSION
from .analysis import Analysis
from .errors import E_STATE_INCONSISTENT, BusinessError
from .ledger import BudgetLedger, LedgerEntry
from .model import InputBundle, RepairEvent

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS terminals (
    terminal_id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    urgency_weight INTEGER NOT NULL,
    last_commit_seq INTEGER NOT NULL,
    initial_last_commit_seq INTEGER NOT NULL,
    held_shards_json TEXT NOT NULL,
    source_id TEXT NOT NULL,
    online INTEGER NOT NULL,
    initial_online INTEGER NOT NULL,
    lag_count_initial INTEGER NOT NULL DEFAULT 0,
    lag_ratio_initial REAL NOT NULL DEFAULT 0,
    lag_level TEXT NOT NULL DEFAULT 'L0_CLEAR',
    updated_batch_seq INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS shards (
    shard_id TEXT PRIMARY KEY,
    terminal_id TEXT NOT NULL,
    category TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    expected_digest TEXT NOT NULL,
    commit_seq INTEGER NOT NULL,
    is_lagging INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    attempts INTEGER NOT NULL DEFAULT 0,
    observed_digest TEXT,
    last_batch_id TEXT,
    last_error_code TEXT,
    repaired_batch_seq INTEGER,
    updated_batch_seq INTEGER NOT NULL DEFAULT 0,
    FOREIGN KEY(terminal_id) REFERENCES terminals(terminal_id)
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    batch_seq INTEGER NOT NULL UNIQUE,
    status TEXT NOT NULL,
    logical_start REAL NOT NULL,
    logical_end REAL NOT NULL,
    terminal_ids_json TEXT NOT NULL,
    shard_ids_json TEXT NOT NULL,
    bandwidth_requested_bytes INTEGER NOT NULL,
    bandwidth_bytes INTEGER NOT NULL,
    budget_split INTEGER NOT NULL,
    rate_limit_bps INTEGER NOT NULL,
    terminal_rates_json TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    result_summary_json TEXT NOT NULL,
    freeze_amount INTEGER NOT NULL,
    release_amount INTEGER NOT NULL,
    committed_at_logical REAL NOT NULL
);

CREATE TABLE IF NOT EXISTS batch_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    batch_seq INTEGER NOT NULL,
    shard_id TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    attempt INTEGER NOT NULL,
    outcome TEXT NOT NULL,
    expected_digest TEXT NOT NULL,
    observed_digest TEXT,
    detail TEXT NOT NULL,
    UNIQUE(batch_id, shard_id, attempt)
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    batch_id TEXT,
    kind TEXT NOT NULL,
    amount INTEGER NOT NULL,
    frozen_after INTEGER NOT NULL,
    consumed_after INTEGER NOT NULL,
    cap_after INTEGER NOT NULL,
    logical_time REAL NOT NULL,
    reason TEXT NOT NULL,
    created_batch_seq INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    event_seq INTEGER PRIMARY KEY,
    logical_time REAL NOT NULL,
    type TEXT NOT NULL,
    terminal_id TEXT,
    amount INTEGER,
    payload_json TEXT NOT NULL,
    status TEXT NOT NULL,
    applied_batch_seq INTEGER,
    applied_logical_time REAL,
    detail TEXT NOT NULL DEFAULT ''
);

CREATE TABLE IF NOT EXISTS global_state (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    run_id TEXT NOT NULL,
    fingerprint TEXT NOT NULL,
    last_committed_batch_seq INTEGER NOT NULL DEFAULT 0,
    last_batch_id TEXT,
    logical_clock REAL NOT NULL DEFAULT 0,
    run_status TEXT NOT NULL DEFAULT 'RUNNING',
    updated_batch_seq INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_shards_terminal_status ON shards(terminal_id, status);
CREATE INDEX IF NOT EXISTS idx_results_batch ON batch_results(batch_id);
CREATE INDEX IF NOT EXISTS idx_ledger_batch ON ledger_entries(batch_id);
"""


@dataclass
class BatchCommit:
    batch: dict[str, Any]
    shard_updates: list[dict[str, Any]]
    terminal_updates: list[dict[str, Any]]
    results: list[dict[str, Any]]
    ledger_entries: list[LedgerEntry]
    global_seq: int
    logical_clock: float


class Repository:
    def __init__(self, db_path: str | Path) -> None:
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path), isolation_level=None, timeout=30)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.execute("PRAGMA synchronous=FULL")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.execute(f"PRAGMA user_version={SCHEMA_VERSION}")

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Repository":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, str(value)),
        )

    def get_meta(self, key: str, default: str | None = None) -> str | None:
        row = self.conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
        return row["value"] if row else default

    def initialize(self, bundle: InputBundle, analysis: Analysis, run_id: str) -> None:
        lag_matrix = {
            item.terminal.terminal_id: item.matrix
            for item in analysis.terminals
        }
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            metadata = {
                "run_id": run_id,
                "input_fingerprint": bundle.fingerprint,
                "seed": str(bundle.seed),
                "kernel_version": __import__("retail_backfill", fromlist=["__version__"]).__version__,
                "checkpoint_version": CHECKPOINT_VERSION,
                "schema_version": str(SCHEMA_VERSION),
                "initial_budget": str(bundle.policy.read_budget_bytes),
                "budget_cap": str(bundle.policy.read_budget_bytes),
            }
            for key, value in metadata.items():
                self.conn.execute(
                    "INSERT INTO meta(key, value) VALUES(?, ?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                    (key, value),
                )

            for item in analysis.terminals:
                terminal = item.terminal
                self.conn.execute(
                    """
                    INSERT INTO terminals(
                        terminal_id, name, urgency_weight, last_commit_seq, initial_last_commit_seq,
                        held_shards_json, source_id, online, initial_online, lag_count_initial,
                        lag_ratio_initial, lag_level, updated_batch_seq
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0)
                    """,
                    (
                        terminal.terminal_id,
                        terminal.name,
                        terminal.urgency_weight,
                        terminal.last_commit_seq,
                        terminal.last_commit_seq,
                        json.dumps(terminal.held_shards, ensure_ascii=False),
                        terminal.source_id,
                        1 if terminal.online else 0,
                        1 if terminal.online else 0,
                        item.lag_count,
                        item.lag_ratio,
                        item.level,
                    ),
                )

            for shard in bundle.shards:
                cell = lag_matrix[shard.terminal_id][shard.shard_id]
                is_lagging = bool(cell["is_lagging"])
                self.conn.execute(
                    """
                    INSERT INTO shards(
                        shard_id, terminal_id, category, bytes, expected_digest, commit_seq,
                        is_lagging, status, attempts, observed_digest, last_batch_id,
                        last_error_code, repaired_batch_seq, updated_batch_seq
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL, NULL, 0)
                    """,
                    (
                        shard.shard_id,
                        shard.terminal_id,
                        shard.category,
                        shard.bytes,
                        shard.digest,
                        shard.commit_seq,
                        1 if is_lagging else 0,
                        "PENDING" if is_lagging else "CURRENT",
                    ),
                )

            self.conn.execute(
                """
                INSERT INTO global_state(id, run_id, fingerprint, last_committed_batch_seq,
                                        last_batch_id, logical_clock, run_status, updated_batch_seq)
                VALUES(1, ?, ?, 0, NULL, 0, 'RUNNING', 0)
                """,
                (run_id, bundle.fingerprint),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def global_state(self) -> dict[str, Any]:
        row = self.conn.execute("SELECT * FROM global_state WHERE id=1").fetchone()
        if row is None:
            raise BusinessError(E_STATE_INCONSISTENT, "SQLite 中缺少全局批次状态", details={"db": str(self.path)})
        return dict(row)

    def last_committed_batch_seq(self) -> int:
        return int(self.global_state()["last_committed_batch_seq"])

    def list_terminals(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM terminals ORDER BY terminal_id").fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            item = dict(row)
            item["held_shards"] = json.loads(item.pop("held_shards_json"))
            item["online"] = bool(item["online"])
            item["initial_online"] = bool(item["initial_online"])
            result.append(item)
        return result

    def list_shards(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM shards ORDER BY terminal_id, commit_seq, shard_id")]

    def list_batches(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM batches ORDER BY batch_seq").fetchall()
        result = []
        for row in rows:
            item = dict(row)
            for key in ("terminal_ids_json", "shard_ids_json", "terminal_rates_json", "decision_json", "result_summary_json"):
                item[key.removesuffix("_json")] = json.loads(item.pop(key))
            result.append(item)
        return result

    def list_results(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM batch_results ORDER BY id")]

    def list_ledger_rows(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM ledger_entries ORDER BY id")]

    def applied_event_seqs(self) -> set[int]:
        return {int(row["event_seq"]) for row in self.conn.execute("SELECT event_seq FROM events WHERE status='APPLIED'")}

    def set_terminal_online(self, terminal_id: str, online: bool, batch_seq: int) -> None:
        cursor = self.conn.execute(
            "UPDATE terminals SET online=?, updated_batch_seq=? WHERE terminal_id=?",
            (1 if online else 0, batch_seq, terminal_id),
        )
        if cursor.rowcount != 1:
            raise BusinessError(E_STATE_INCONSISTENT, f"事件引用未知终端 {terminal_id}")

    def update_budget_cap(self, cap: int) -> None:
        self.set_meta("budget_cap", cap)

    def budget_cap(self) -> int:
        return int(self.get_meta("budget_cap", self.get_meta("initial_budget", "0")) or 0)

    def rebuild_ledger(self) -> BudgetLedger:
        initial_cap = int(self.get_meta("initial_budget", "0") or 0)
        return BudgetLedger.from_rows(initial_cap, self.list_ledger_rows())

    def record_event(
        self,
        event: RepairEvent,
        *,
        status: str,
        applied_batch_seq: int | None,
        applied_logical_time: float | None,
        detail: str = "",
    ) -> None:
        self.conn.execute(
            """
            INSERT INTO events(event_seq, logical_time, type, terminal_id, amount, payload_json,
                               status, applied_batch_seq, applied_logical_time, detail)
            VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(event_seq) DO UPDATE SET
                status=excluded.status,
                applied_batch_seq=excluded.applied_batch_seq,
                applied_logical_time=excluded.applied_logical_time,
                detail=excluded.detail,
                payload_json=excluded.payload_json
            """,
            (
                event.event_seq,
                event.logical_time,
                event.type,
                event.terminal_id,
                event.amount,
                json.dumps(event.payload, ensure_ascii=False, sort_keys=True),
                status,
                applied_batch_seq,
                applied_logical_time,
                detail,
            ),
        )

    def apply_boundary_event(
        self,
        event: RepairEvent,
        *,
        online: bool | None,
        budget_entry: LedgerEntry | None,
        budget_cap: int,
        applied_batch_seq: int,
        applied_logical_time: float,
        logical_clock: float,
        detail: str,
        run_id: str,
        added_terminal: dict[str, Any] | None = None,
        added_shards: list[dict[str, Any]] | None = None,
    ) -> None:
        """Persist an event's state effect and audit row in one transaction."""
        try:
            self.conn.execute("BEGIN IMMEDIATE")
            if added_terminal is not None:
                self.conn.execute(
                    """
                    INSERT INTO terminals(
                        terminal_id, name, urgency_weight, last_commit_seq, initial_last_commit_seq,
                        held_shards_json, source_id, online, initial_online, lag_count_initial,
                        lag_ratio_initial, lag_level, updated_batch_seq
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        added_terminal["terminal_id"],
                        added_terminal["name"],
                        added_terminal["urgency_weight"],
                        added_terminal["last_commit_seq"],
                        added_terminal["initial_last_commit_seq"],
                        json.dumps(added_terminal.get("held_shards", []), ensure_ascii=False),
                        added_terminal["source_id"],
                        1 if added_terminal["online"] else 0,
                        1 if added_terminal.get("initial_online", added_terminal["online"]) else 0,
                        added_terminal["lag_count_initial"],
                        added_terminal["lag_ratio_initial"],
                        added_terminal["lag_level"],
                        applied_batch_seq,
                    ),
                )
                for shard in added_shards or []:
                    self.conn.execute(
                        """
                        INSERT INTO shards(
                            shard_id, terminal_id, category, bytes, expected_digest, commit_seq,
                            is_lagging, status, attempts, observed_digest, last_batch_id,
                            last_error_code, repaired_batch_seq, updated_batch_seq
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, NULL, NULL, ?)
                        """,
                        (
                            shard["shard_id"],
                            shard["terminal_id"],
                            shard["category"],
                            shard["bytes"],
                            shard["expected_digest"],
                            shard["commit_seq"],
                            1 if shard["is_lagging"] else 0,
                            shard["status"],
                            applied_batch_seq,
                        ),
                    )
            if online is not None:
                cursor = self.conn.execute(
                    "UPDATE terminals SET online=?, updated_batch_seq=? WHERE terminal_id=?",
                    (1 if online else 0, applied_batch_seq, event.terminal_id),
                )
                if cursor.rowcount != 1:
                    raise BusinessError(E_STATE_INCONSISTENT, f"事件引用未知终端 {event.terminal_id}")
            if budget_entry is not None:
                cursor = self.conn.execute(
                    """
                    INSERT INTO ledger_entries(
                        run_id, batch_id, kind, amount, frozen_after, consumed_after, cap_after,
                        logical_time, reason, created_batch_seq
                    ) VALUES(?, NULL, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        budget_entry.kind,
                        budget_entry.amount,
                        budget_entry.frozen_after,
                        budget_entry.consumed_after,
                        budget_entry.cap_after,
                        budget_entry.logical_time,
                        budget_entry.reason,
                        applied_batch_seq,
                    ),
                )
                budget_entry.id = int(cursor.lastrowid)
                self.set_meta("budget_cap", budget_cap)
            self.conn.execute(
                """
                INSERT INTO events(event_seq, logical_time, type, terminal_id, amount, payload_json,
                                   status, applied_batch_seq, applied_logical_time, detail)
                VALUES(?, ?, ?, ?, ?, ?, 'APPLIED', ?, ?, ?)
                ON CONFLICT(event_seq) DO UPDATE SET
                    status='APPLIED',
                    applied_batch_seq=excluded.applied_batch_seq,
                    applied_logical_time=excluded.applied_logical_time,
                    detail=excluded.detail,
                    payload_json=excluded.payload_json
                """,
                (
                    event.event_seq,
                    event.logical_time,
                    event.type,
                    event.terminal_id,
                    event.amount,
                    json.dumps(event.payload, ensure_ascii=False, sort_keys=True),
                    applied_batch_seq,
                    applied_logical_time,
                    detail,
                ),
            )
            self.conn.execute(
                "UPDATE global_state SET logical_clock=? WHERE id=1",
                (logical_clock,),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def commit_batch(self, commit: BatchCommit) -> None:
        batch = commit.batch
        run_id = self.get_meta("run_id", "") or ""
        try:
            self.conn.execute("BEGIN IMMEDIATE")

            # 1) Shard repair states first.
            for update in commit.shard_updates:
                self.conn.execute(
                    """
                    UPDATE shards SET
                        status=?, attempts=?, observed_digest=?, last_batch_id=?,
                        last_error_code=?, repaired_batch_seq=?, updated_batch_seq=?
                    WHERE shard_id=?
                    """,
                    (
                        update["status"],
                        update["attempts"],
                        update.get("observed_digest"),
                        update.get("last_batch_id"),
                        update.get("last_error_code"),
                        update.get("repaired_batch_seq"),
                        update["updated_batch_seq"],
                        update["shard_id"],
                    ),
                )

            # 2) Terminal cursor/state next.
            for update in commit.terminal_updates:
                self.conn.execute(
                    "UPDATE terminals SET last_commit_seq=?, updated_batch_seq=? WHERE terminal_id=?",
                    (update["last_commit_seq"], update["updated_batch_seq"], update["terminal_id"]),
                )

            # 3) Batch progress and details.
            self.conn.execute(
                """
                INSERT INTO batches(
                    batch_id, batch_seq, status, logical_start, logical_end, terminal_ids_json,
                    shard_ids_json, bandwidth_requested_bytes, bandwidth_bytes, budget_split,
                    rate_limit_bps, terminal_rates_json, decision_json, result_summary_json,
                    freeze_amount, release_amount, committed_at_logical
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch["batch_id"],
                    batch["batch_seq"],
                    batch["status"],
                    batch["logical_start"],
                    batch["logical_end"],
                    json.dumps(batch["terminal_ids"], ensure_ascii=False),
                    json.dumps(batch["shard_ids"], ensure_ascii=False),
                    batch["bandwidth_requested_bytes"],
                    batch["bandwidth_bytes"],
                    1 if batch["budget_split"] else 0,
                    batch["rate_limit_bps"],
                    json.dumps(batch["terminal_rates_bps"], ensure_ascii=False, sort_keys=True),
                    json.dumps(batch["decision"], ensure_ascii=False, sort_keys=True),
                    json.dumps(batch["result_summary"], ensure_ascii=False, sort_keys=True),
                    batch["freeze_amount"],
                    batch["release_amount"],
                    batch["committed_at_logical"],
                ),
            )

            for result in commit.results:
                self.conn.execute(
                    """
                    INSERT INTO batch_results(
                        batch_id, batch_seq, shard_id, terminal_id, attempt, outcome,
                        expected_digest, observed_digest, detail
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result["batch_id"],
                        result["batch_seq"],
                        result["shard_id"],
                        result["terminal_id"],
                        result["attempt"],
                        result["outcome"],
                        result["expected_digest"],
                        result.get("observed_digest"),
                        result.get("detail", ""),
                    ),
                )

            for entry in commit.ledger_entries:
                cursor = self.conn.execute(
                    """
                    INSERT INTO ledger_entries(
                        run_id, batch_id, kind, amount, frozen_after, consumed_after, cap_after,
                        logical_time, reason, created_batch_seq
                    ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        entry.batch_id,
                        entry.kind,
                        entry.amount,
                        entry.frozen_after,
                        entry.consumed_after,
                        entry.cap_after,
                        entry.logical_time,
                        entry.reason,
                        batch["batch_seq"],
                    ),
                )
                entry.id = int(cursor.lastrowid)

            # 4) Global batch sequence is advanced only after entity states.
            self.conn.execute(
                """
                UPDATE global_state
                SET last_committed_batch_seq=?, last_batch_id=?, logical_clock=?,
                    run_status='RUNNING', updated_batch_seq=?
                WHERE id=1
                """,
                (commit.global_seq, batch["batch_id"], commit.logical_clock, commit.global_seq),
            )
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def mark_completed(self, status: str = "COMPLETED") -> None:
        self.conn.execute("UPDATE global_state SET run_status=? WHERE id=1", (status,))
        self.set_meta("run_status", status)
