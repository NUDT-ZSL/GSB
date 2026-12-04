"""SQLite ledger: append-only ownership history plus drill result tables.

The database file lives in the repository working directory by default
(``gsb_ledger.db``). All timestamps are UTC ISO-8601 strings.
"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Sequence

from .errors import Issue
from .models import Member, Stream

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    started_at TEXT NOT NULL,
    seed INTEGER,
    config_json TEXT,
    note TEXT
);

CREATE TABLE IF NOT EXISTS validation_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    ref_type TEXT,
    ref_id TEXT,
    code TEXT,
    field TEXT,
    message TEXT,
    raw_json TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS streams (
    stream_id TEXT PRIMARY KEY,
    first_run_id TEXT,
    last_run_id TEXT,
    priority INTEGER,
    bandwidth_mbps REAL,
    frame_size_bytes INTEGER,
    burst_frames INTEGER,
    five_tuple_json TEXT,
    payload_json TEXT
);

CREATE TABLE IF NOT EXISTS members (
    link_id TEXT PRIMARY KEY,
    first_run_id TEXT,
    last_run_id TEXT,
    capacity_mbps REAL,
    observed_util REAL,
    health TEXT,
    weight REAL,
    payload_json TEXT
);

-- Append-only per-flow ownership ledger. Every mapping decision is an event.
CREATE TABLE IF NOT EXISTS ownership_ledger (
    ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    stage TEXT NOT NULL,
    action TEXT NOT NULL,
    stream_id TEXT NOT NULL,
    hash_value TEXT NOT NULL,  -- unsigned 64-bit decimal (may exceed signed SQLite INTEGER)
    seed INTEGER,
    from_link_id TEXT,
    to_link_id TEXT,
    rule TEXT,
    reason TEXT,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_ol_stream ON ownership_ledger(stream_id);
CREATE INDEX IF NOT EXISTS idx_ol_to ON ownership_ledger(to_link_id);
CREATE INDEX IF NOT EXISTS idx_ol_from ON ownership_ledger(from_link_id);
CREATE INDEX IF NOT EXISTS idx_ol_stage ON ownership_ledger(stage);

CREATE TABLE IF NOT EXISTS current_assignments (
    stream_id TEXT PRIMARY KEY,
    run_id TEXT,
    hash_value TEXT,  -- unsigned 64-bit decimal
    initial_link_id TEXT,
    current_link_id TEXT,
    assignment_state TEXT,
    updated_stage TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS member_runtime (
    link_id TEXT PRIMARY KEY,
    base_health TEXT,
    runtime_health TEXT,
    effective_weight REAL,
    return_state TEXT,
    updated_at TEXT,
    detail_json TEXT
);

CREATE TABLE IF NOT EXISTS member_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    stage TEXT,
    created_at TEXT NOT NULL,
    link_id TEXT,
    capacity_mbps REAL,
    demand_mbps REAL,
    utilization REAL,
    stream_count INTEGER,
    health TEXT,
    weight REAL,
    observed_util REAL
);
CREATE INDEX IF NOT EXISTS idx_mm_stage ON member_metrics(run_id, stage);

CREATE TABLE IF NOT EXISTS skew_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    stage TEXT,
    created_at TEXT NOT NULL,
    member_count INTEGER,
    total_demand_mbps REAL,
    total_capacity_mbps REAL,
    avg_utilization REAL,
    max_utilization REAL,
    min_utilization REAL,
    util_gap_max_minus_avg REAL,
    stream_count_mean REAL,
    stream_count_std REAL,
    distribution_json TEXT
);

CREATE TABLE IF NOT EXISTS migration_runs (
    migration_id TEXT PRIMARY KEY,
    run_id TEXT,
    created_at TEXT NOT NULL,
    source_link_id TEXT,
    threshold REAL,
    feasible INTEGER,
    min_stream_count INTEGER,
    moved_bandwidth_mbps REAL,
    blocked_code TEXT,
    blocked_reason TEXT,
    plan_json TEXT
);

CREATE TABLE IF NOT EXISTS migration_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    migration_id TEXT,
    seq INTEGER,
    stream_id TEXT,
    from_link_id TEXT,
    to_link_id TEXT,
    bandwidth_mbps REAL,
    reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_mi_migration ON migration_items(migration_id);

CREATE TABLE IF NOT EXISTS fault_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT,
    created_at TEXT NOT NULL,
    link_id TEXT,
    event_type TEXT,
    event_ts TEXT,
    reason TEXT,
    processed INTEGER,
    detail_json TEXT
);

CREATE TABLE IF NOT EXISTS fault_switches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    event_id TEXT,
    created_at TEXT NOT NULL,
    stream_id TEXT,
    from_link_id TEXT,
    to_link_id TEXT,
    reason TEXT,
    rule TEXT,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_fs_stream ON fault_switches(stream_id);
CREATE INDEX IF NOT EXISTS idx_fs_event ON fault_switches(event_id);
CREATE INDEX IF NOT EXISTS idx_fs_from ON fault_switches(from_link_id);

CREATE TABLE IF NOT EXISTS shaping_stats (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    stage TEXT,
    created_at TEXT NOT NULL,
    link_id TEXT,
    priority INTEGER,
    priority_name TEXT,
    offered_mbps REAL,
    burst_bytes INTEGER,
    token_rate_bps INTEGER,
    bucket_capacity_bytes INTEGER,
    queue_depth_bytes INTEGER,
    queue_depth_max_bytes INTEGER,
    offered_bytes INTEGER,
    sent_bytes INTEGER,
    dropped_bytes INTEGER,
    drop_rate REAL,
    protected_min_share_mbps REAL,
    detail_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_shaping_stage ON shaping_stats(run_id, stage);

CREATE TABLE IF NOT EXISTS shaping_member_totals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT,
    stage TEXT,
    created_at TEXT NOT NULL,
    link_id TEXT,
    capacity_mbps REAL,
    cap_per_period_bytes REAL,
    max_period_sent_bytes REAL,
    total_sent_bytes INTEGER,
    total_offered_bytes INTEGER,
    within_capacity INTEGER,
    detail_json TEXT
);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def new_run_id(action: str) -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S")
    return f"R-{action}-{stamp}-{uuid.uuid4().hex[:8]}"


class Ledger:
    """Small sqlite3-backed ledger with explicit write/query methods."""

    def __init__(self, path: str | Path = "gsb_ledger.db", reset: bool = False):
        self.path = Path(path)
        if reset and self.path.exists():
            self.path.unlink()
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.execute(
            "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version','1')"
        )
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Ledger":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    # ------------------------------------------------------------------ runs
    def new_run(
        self,
        action: str,
        seed: int | None = None,
        config: dict[str, Any] | None = None,
        note: str = "",
    ) -> str:
        run_id = new_run_id(action)
        self.conn.execute(
            "INSERT INTO runs(run_id, action, started_at, seed, config_json, note) "
            "VALUES(?,?,?,?,?,?)",
            (run_id, action, utc_now(), seed,
             json.dumps(config, ensure_ascii=False) if config is not None else None,
             note),
        )
        self.conn.commit()
        return run_id

    def latest_run(self, action: str | None = None) -> sqlite3.Row | None:
        if action:
            row = self.conn.execute(
                "SELECT * FROM runs WHERE action=? ORDER BY rowid DESC LIMIT 1",
                (action,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM runs ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
        return row

    # ------------------------------------------------------------ validation
    def record_issues(self, run_id: str, issues: Sequence[Issue]) -> int:
        now = utc_now()
        self.conn.executemany(
            "INSERT INTO validation_errors(run_id, ref_type, ref_id, code, field, "
            "message, raw_json, created_at) VALUES(?,?,?,?,?,?,?,?)",
            [
                (
                    run_id,
                    issue.ref_type,
                    issue.ref_id,
                    issue.code,
                    issue.field,
                    issue.message,
                    json.dumps(issue.raw, ensure_ascii=False, default=str) if issue.raw else None,
                    now,
                )
                for issue in issues
            ],
        )
        self.conn.commit()
        return len(issues)

    def list_validation_errors(self, run_id: str | None = None) -> list[dict[str, Any]]:
        if run_id:
            rows = self.conn.execute(
                "SELECT * FROM validation_errors WHERE run_id=? ORDER BY id", (run_id,)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM validation_errors ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------- normalized tables
    def upsert_streams(self, run_id: str, streams: Sequence[Stream]) -> None:
        for stream in streams:
            self.conn.execute(
                "INSERT INTO streams(stream_id, first_run_id, last_run_id, priority, "
                "bandwidth_mbps, frame_size_bytes, burst_frames, five_tuple_json, payload_json) "
                "VALUES(?,?,?,?,?,?,?,?,?) "
                "ON CONFLICT(stream_id) DO UPDATE SET last_run_id=excluded.last_run_id, "
                "priority=excluded.priority, bandwidth_mbps=excluded.bandwidth_mbps, "
                "frame_size_bytes=excluded.frame_size_bytes, burst_frames=excluded.burst_frames, "
                "five_tuple_json=excluded.five_tuple_json, payload_json=excluded.payload_json",
                (
                    stream.stream_id, run_id, run_id, stream.priority,
                    stream.bandwidth_mbps, stream.frame_size_bytes, stream.burst_frames,
                    json.dumps(stream.five_tuple_json(), ensure_ascii=False),
                    json.dumps(stream.to_normalized(), ensure_ascii=False),
                ),
            )
        self.conn.commit()

    def upsert_members(self, run_id: str, members: Sequence[Member]) -> None:
        for member in members:
            self.conn.execute(
                "INSERT INTO members(link_id, first_run_id, last_run_id, capacity_mbps, "
                "observed_util, health, weight, payload_json) VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(link_id) DO UPDATE SET last_run_id=excluded.last_run_id, "
                "capacity_mbps=excluded.capacity_mbps, observed_util=excluded.observed_util, "
                "health=excluded.health, weight=excluded.weight, payload_json=excluded.payload_json",
                (
                    member.link_id, run_id, run_id, member.capacity_mbps,
                    member.observed_util, member.health, member.weight,
                    json.dumps(member.to_normalized(), ensure_ascii=False),
                ),
            )
        self.conn.commit()

    def list_streams(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM streams ORDER BY stream_id")]

    def list_members(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute("SELECT * FROM members ORDER BY link_id")]

    # --------------------------------------------------------- ownership ledger
    def append_ownership(
        self,
        run_id: str,
        stage: str,
        action: str,
        rows: Iterable[dict[str, Any]],
    ) -> int:
        now = utc_now()
        payload = [
            (
                run_id,
                now,
                stage,
                action,
                row["stream_id"],
                str(int(row["hash_value"])),
                row.get("seed"),
                row.get("from_link_id"),
                row.get("to_link_id"),
                row.get("rule"),
                row.get("reason"),
                json.dumps(row.get("detail"), ensure_ascii=False, default=str)
                if row.get("detail") is not None else None,
            )
            for row in rows
        ]
        self.conn.executemany(
            "INSERT INTO ownership_ledger(run_id, created_at, stage, action, stream_id, "
            "hash_value, seed, from_link_id, to_link_id, rule, reason, detail_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
            payload,
        )
        self.conn.commit()
        return len(payload)

    def upsert_current(
        self,
        run_id: str,
        rows: Iterable[dict[str, Any]],
        *,
        reset: bool = False,
    ) -> None:
        now = utc_now()
        if reset:
            self.conn.execute("DELETE FROM current_assignments")
        for row in rows:
            self.conn.execute(
                "INSERT INTO current_assignments(stream_id, run_id, hash_value, "
                "initial_link_id, current_link_id, assignment_state, updated_stage, updated_at) "
                "VALUES(?,?,?,?,?,?,?,?) "
                "ON CONFLICT(stream_id) DO UPDATE SET run_id=excluded.run_id, "
                "hash_value=excluded.hash_value, initial_link_id=excluded.initial_link_id, "
                "current_link_id=excluded.current_link_id, assignment_state=excluded.assignment_state, "
                "updated_stage=excluded.updated_stage, updated_at=excluded.updated_at",
                (
                    row["stream_id"], run_id, str(int(row["hash_value"])),
                    row.get("initial_link_id", row["to_link_id"]),
                    row["to_link_id"], row.get("assignment_state", "assigned"),
                    row.get("stage", "initial"), now,
                ),
            )
        self.conn.commit()

    def current_assignment_map(self) -> dict[str, str]:
        rows = self.conn.execute(
            "SELECT stream_id, current_link_id FROM current_assignments"
        ).fetchall()
        return {row["stream_id"]: row["current_link_id"] for row in rows}

    def current_assignment_rows(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM current_assignments ORDER BY stream_id"
        )]

    def update_current_moves(
        self,
        run_id: str,
        moves: Sequence[Any],
        stage: str,
        state: str,
    ) -> None:
        now = utc_now()
        for move in moves:
            self.conn.execute(
                "UPDATE current_assignments SET run_id=?, current_link_id=?, "
                "assignment_state=?, updated_stage=?, updated_at=? WHERE stream_id=?",
                (run_id, move.to_link_id, state, stage, now, move.stream_id),
            )
        self.conn.commit()

    def update_current_assignment(
        self,
        run_id: str,
        changes: Sequence[tuple[str, str, str, str]],
    ) -> None:
        """Apply ``(stream_id, current_link_id, state, stage)`` changes."""
        now = utc_now()
        self.conn.executemany(
            "UPDATE current_assignments SET run_id=?, current_link_id=?, "
            "assignment_state=?, updated_stage=?, updated_at=? WHERE stream_id=?",
            [
                (run_id, link_id, state, stage, now, stream_id)
                for stream_id, link_id, state, stage in changes
            ],
        )
        self.conn.commit()

    # ----------------------------------------------------------- runtime state
    def init_runtime_from_members(self, run_id: str, members: Sequence[Member]) -> None:
        now = utc_now()
        for member in members:
            self.conn.execute(
                "INSERT INTO member_runtime(link_id, base_health, runtime_health, "
                "effective_weight, return_state, updated_at, detail_json) "
                "VALUES(?,?,?,?,?,?,?) "
                "ON CONFLICT(link_id) DO UPDATE SET base_health=excluded.base_health, "
                "runtime_health=excluded.runtime_health, effective_weight=excluded.effective_weight, "
                "return_state='active', updated_at=excluded.updated_at",
                (member.link_id, member.health, member.health, member.weight,
                 "active", now, json.dumps({"run_id": run_id})),
            )
        self.conn.commit()

    def runtime_map(self) -> dict[str, dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM member_runtime").fetchall()
        return {row["link_id"]: dict(row) for row in rows}

    def update_runtime_health(
        self, link_id: str, health: str, effective_weight: float | None = None,
        return_state: str | None = None, detail: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now()
        current = self.conn.execute(
            "SELECT * FROM member_runtime WHERE link_id=?", (link_id,)
        ).fetchone()
        if current is None:
            self.conn.execute(
                "INSERT INTO member_runtime(link_id, base_health, runtime_health, "
                "effective_weight, return_state, updated_at, detail_json) VALUES(?,?,?,?,?,?,?)",
                (link_id, health, health, effective_weight if effective_weight is not None else 1.0,
                 return_state or "active", now,
                 json.dumps(detail or {}, ensure_ascii=False)),
            )
        else:
            self.conn.execute(
                "UPDATE member_runtime SET runtime_health=?, "
                "effective_weight=COALESCE(?, effective_weight), "
                "return_state=COALESCE(?, return_state), updated_at=?, detail_json=? "
                "WHERE link_id=?",
                (health, effective_weight, return_state, now,
                 json.dumps(detail or json.loads(current["detail_json"] or "{}"),
                            ensure_ascii=False),
                 link_id),
            )
        self.conn.commit()

    # ---------------------------------------------------------------- metrics
    def insert_metrics(
        self, run_id: str, stage: str, metrics: Sequence[Any], skew: Any
    ) -> None:
        now = utc_now()
        self.conn.executemany(
            "INSERT INTO member_metrics(run_id, stage, created_at, link_id, capacity_mbps, "
            "demand_mbps, utilization, stream_count, health, weight, observed_util) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [
                (run_id, stage, now, m.link_id, m.capacity_mbps, m.demand_mbps,
                 m.utilization, m.stream_count, m.health, m.weight, m.observed_util)
                for m in metrics
            ],
        )
        skew_dict = skew.to_dict() if hasattr(skew, "to_dict") else dict(skew)
        self.conn.execute(
            "INSERT INTO skew_summary(run_id, stage, created_at, member_count, total_demand_mbps, "
            "total_capacity_mbps, avg_utilization, max_utilization, min_utilization, "
            "util_gap_max_minus_avg, stream_count_mean, stream_count_std, distribution_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                run_id, stage, now, skew_dict["member_count"],
                skew_dict["total_demand_mbps"], skew_dict["total_capacity_mbps"],
                skew_dict["avg_utilization"], skew_dict["max_utilization"],
                skew_dict["min_utilization"], skew_dict["util_gap_max_minus_avg"],
                skew_dict["stream_count_mean"], skew_dict["stream_count_std"],
                json.dumps(skew_dict["distribution"], ensure_ascii=False),
            ),
        )
        self.conn.commit()

    def metrics_for_stage(self, run_id: str | None, stage: str) -> list[dict[str, Any]]:
        if run_id is None:
            row = self.conn.execute(
                "SELECT run_id FROM member_metrics WHERE stage=? ORDER BY id DESC LIMIT 1",
                (stage,),
            ).fetchone()
            run_id = row["run_id"] if row else None
        if run_id is None:
            return []
        rows = self.conn.execute(
            "SELECT * FROM member_metrics WHERE run_id=? AND stage=? ORDER BY link_id",
            (run_id, stage),
        ).fetchall()
        return [dict(row) for row in rows]

    def latest_skew(self, stage: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM skew_summary WHERE stage=? ORDER BY id DESC LIMIT 1", (stage,)
        ).fetchone()
        return dict(row) if row else None

    # ------------------------------------------------------------- migrations
    def save_migration(self, run_id: str, plan: Any) -> str:
        migration_id = plan.migration_id
        now = utc_now()
        moved_bw = sum(move.bandwidth_mbps for move in plan.moves)
        self.conn.execute(
            "INSERT INTO migration_runs(migration_id, run_id, created_at, source_link_id, "
            "threshold, feasible, min_stream_count, moved_bandwidth_mbps, blocked_code, "
            "blocked_reason, plan_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (
                migration_id, run_id, now, plan.source_link_id, plan.threshold,
                1 if plan.feasible else 0,
                len(plan.moves) if plan.feasible else None,
                round(moved_bw, 9),
                plan.blocking.get("code", "") if plan.blocking else "",
                plan.reason,
                json.dumps(plan.to_dict(), ensure_ascii=False, default=str),
            ),
        )
        self.conn.executemany(
            "INSERT INTO migration_items(migration_id, seq, stream_id, from_link_id, "
            "to_link_id, bandwidth_mbps, reason) VALUES(?,?,?,?,?,?,?)",
            [
                (migration_id, seq, move.stream_id, move.from_link_id, move.to_link_id,
                 move.bandwidth_mbps, move.reason)
                for seq, move in enumerate(plan.moves)
            ],
        )
        self.conn.commit()
        return migration_id

    def list_migrations(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM migration_runs ORDER BY rowid"
        )]

    def migration_items(self, migration_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM migration_items WHERE migration_id=? ORDER BY seq",
            (migration_id,),
        )]

    # ----------------------------------------------------------------- faults
    def record_fault_event(self, run_id: str, event: Any) -> None:
        self.conn.execute(
            "INSERT INTO fault_events(event_id, run_id, created_at, link_id, event_type, "
            "event_ts, reason, processed, detail_json) VALUES(?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(event_id) DO UPDATE SET run_id=excluded.run_id, processed=0",
            (
                event.event_id, run_id, utc_now(), event.link_id, event.event_type,
                event.ts, event.reason, 0,
                json.dumps(event.raw, ensure_ascii=False, default=str),
            ),
        )
        self.conn.commit()

    def mark_fault_event_processed(self, event_id: str, detail: dict[str, Any]) -> None:
        self.conn.execute(
            "UPDATE fault_events SET processed=1, detail_json=? WHERE event_id=?",
            (json.dumps(detail, ensure_ascii=False, default=str), event_id),
        )
        self.conn.commit()

    def insert_fault_switches(self, run_id: str, event_id: str, switches: Sequence[dict[str, Any]]) -> int:
        now = utc_now()
        self.conn.executemany(
            "INSERT INTO fault_switches(run_id, event_id, created_at, stream_id, from_link_id, "
            "to_link_id, reason, rule, detail_json) VALUES(?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, event_id, now, item["stream_id"], item["from_link_id"],
                    item["to_link_id"], item["reason"], item.get("rule"),
                    json.dumps(item.get("detail"), ensure_ascii=False, default=str)
                    if item.get("detail") is not None else None,
                )
                for item in switches
            ],
        )
        self.conn.commit()
        return len(switches)

    def switches_from_link(self, link_id: str) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute(
            "SELECT DISTINCT stream_id, from_link_id, event_id FROM fault_switches "
            "WHERE from_link_id=? ORDER BY stream_id",
            (link_id,),
        )]

    def list_fault_switches(self) -> list[dict[str, Any]]:
        return [dict(row) for row in self.conn.execute(
            "SELECT * FROM fault_switches ORDER BY id"
        )]

    # --------------------------------------------------------------- shaping
    def save_shaping(
        self, run_id: str, stage: str, result: Any
    ) -> None:
        now = utc_now()
        self.conn.executemany(
            "INSERT INTO shaping_stats(run_id, stage, created_at, link_id, priority, "
            "priority_name, offered_mbps, burst_bytes, token_rate_bps, bucket_capacity_bytes, "
            "queue_depth_bytes, queue_depth_max_bytes, offered_bytes, sent_bytes, dropped_bytes, "
            "drop_rate, protected_min_share_mbps, detail_json) "
            "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, stage, now, row["link_id"], row["priority"], row["priority_name"],
                    row["offered_mbps"], row["burst_bytes"], row["token_rate_bps"],
                    row["bucket_capacity_bytes"], row["queue_depth_bytes"],
                    row["queue_depth_max_bytes"], row["offered_bytes"], row["sent_bytes"],
                    row["dropped_bytes"], row["drop_rate"], row["protected_min_share_mbps"],
                    json.dumps(row.get("detail"), ensure_ascii=False, default=str),
                )
                for row in result.rows
            ],
        )
        self.conn.executemany(
            "INSERT INTO shaping_member_totals(run_id, stage, created_at, link_id, capacity_mbps, "
            "cap_per_period_bytes, max_period_sent_bytes, total_sent_bytes, total_offered_bytes, "
            "within_capacity, detail_json) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, stage, now, total["link_id"], total["capacity_mbps"],
                    total["cap_per_period_bytes"], total["max_period_sent_bytes"],
                    total["total_sent_bytes"], total["total_offered_bytes"],
                    1 if total["within_capacity"] else 0,
                    json.dumps(total.get("detail"), ensure_ascii=False, default=str),
                )
                for total in result.totals
            ],
        )
        self.conn.commit()

    def shaping_rows(self, stage: str | None = None) -> list[dict[str, Any]]:
        if stage:
            rows = self.conn.execute(
                "SELECT * FROM shaping_stats WHERE stage=? ORDER BY link_id, priority", (stage,)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM shaping_stats ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    def shaping_totals(self, stage: str | None = None) -> list[dict[str, Any]]:
        if stage:
            rows = self.conn.execute(
                "SELECT * FROM shaping_member_totals WHERE stage=? ORDER BY link_id", (stage,)
            ).fetchall()
        else:
            rows = self.conn.execute(
                "SELECT * FROM shaping_member_totals ORDER BY id"
            ).fetchall()
        return [dict(row) for row in rows]

    # ----------------------------------------------------------------- query
    def history_for_stream(self, stream_id: str) -> dict[str, Any]:
        ownership = [dict(row) for row in self.conn.execute(
            "SELECT * FROM ownership_ledger WHERE stream_id=? ORDER BY ledger_id",
            (stream_id,),
        )]
        switches = [dict(row) for row in self.conn.execute(
            "SELECT * FROM fault_switches WHERE stream_id=? ORDER BY id", (stream_id,)
        )]
        migrations = [dict(row) for row in self.conn.execute(
            "SELECT mi.*, mr.source_link_id, mr.threshold FROM migration_items mi "
            "JOIN migration_runs mr ON mr.migration_id=mi.migration_id "
            "WHERE mi.stream_id=? ORDER BY mi.id",
            (stream_id,),
        )]
        current = self.conn.execute(
            "SELECT * FROM current_assignments WHERE stream_id=?", (stream_id,)
        ).fetchone()
        return {
            "stream_id": stream_id,
            "current": dict(current) if current else None,
            "ownership_history": ownership,
            "fault_switches": switches,
            "migration_records": migrations,
        }

    def history_for_member(self, link_id: str) -> dict[str, Any]:
        ownership = [dict(row) for row in self.conn.execute(
            "SELECT * FROM ownership_ledger WHERE from_link_id=? OR to_link_id=? "
            "ORDER BY ledger_id",
            (link_id, link_id),
        )]
        switches = [dict(row) for row in self.conn.execute(
            "SELECT * FROM fault_switches WHERE from_link_id=? OR to_link_id=? ORDER BY id",
            (link_id, link_id),
        )]
        migrations = [dict(row) for row in self.conn.execute(
            "SELECT mi.*, mr.threshold FROM migration_items mi "
            "JOIN migration_runs mr ON mr.migration_id=mi.migration_id "
            "WHERE mi.from_link_id=? OR mi.to_link_id=? ORDER BY mi.id",
            (link_id, link_id),
        )]
        runtime = self.conn.execute(
            "SELECT * FROM member_runtime WHERE link_id=?", (link_id,)
        ).fetchone()
        return {
            "link_id": link_id,
            "runtime": dict(runtime) if runtime else None,
            "ownership_history": ownership,
            "fault_switches": switches,
            "migration_records": migrations,
        }

    def table_counts(self) -> dict[str, int]:
        tables = [
            "runs", "validation_errors", "streams", "members", "ownership_ledger",
            "current_assignments", "member_runtime", "member_metrics", "skew_summary",
            "migration_runs", "migration_items", "fault_events", "fault_switches",
            "shaping_stats", "shaping_member_totals",
        ]
        return {
            table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
            for table in tables
        }
