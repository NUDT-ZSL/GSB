"""SQLite 本地持久化（仅标准库 sqlite3）。

存放统一模型维度、规范事件流、每轮裁决、队列位置变化、配额账本、
准入顺序与增量重算场景结论；支持按任务标识与逻辑时刻回查裁决依据。
"""

from __future__ import annotations

import json
import pathlib
import sqlite3
from typing import Any


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT
);

CREATE TABLE IF NOT EXISTS dim_instruments (
    run_id TEXT NOT NULL,
    instrument_id TEXT NOT NULL,
    name TEXT,
    capabilities_json TEXT,
    slots INTEGER,
    initial_busy INTEGER,
    raw_tags_json TEXT,
    source_schema TEXT,
    PRIMARY KEY (run_id, instrument_id)
);

CREATE TABLE IF NOT EXISTS dim_reservations (
    run_id TEXT NOT NULL,
    reservation_id TEXT NOT NULL,
    owner_id TEXT,
    owner_name TEXT,
    window_start INTEGER,
    window_end INTEGER,
    window_label TEXT,
    source_schema TEXT,
    PRIMARY KEY (run_id, reservation_id)
);

CREATE TABLE IF NOT EXISTS dim_tasks (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    file_name TEXT,
    reservation_id TEXT,
    priority_raw TEXT,
    priority_level INTEGER,
    cap_raw TEXT,
    required_cap TEXT,
    submit_time INTEGER,
    duration_min INTEGER,
    source_schema TEXT,
    PRIMARY KEY (run_id, task_id)
);

CREATE TABLE IF NOT EXISTS dim_quota_specs (
    run_id TEXT NOT NULL,
    spec_id TEXT NOT NULL,
    doc_id TEXT,
    reservation_id TEXT,
    window_id TEXT,
    window_start INTEGER,
    window_end INTEGER,
    limit_min INTEGER,
    uom TEXT,
    cap_scope_json TEXT,
    schema_version INTEGER,
    schema_marker TEXT,
    revision INTEGER,
    effective_time INTEGER,
    raw_amount REAL,
    raw_unit TEXT,
    raw_paths_json TEXT,
    PRIMARY KEY (run_id, spec_id)
);

CREATE TABLE IF NOT EXISTS events (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    time INTEGER,
    kind TEXT,
    data_json TEXT,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS normalization_diffs (
    run_id TEXT NOT NULL,
    diff_id TEXT NOT NULL,
    reservation_id TEXT,
    window_id TEXT,
    location TEXT,
    field TEXT,
    field_label TEXT,
    change_type TEXT,
    from_json TEXT,
    to_json TEXT,
    PRIMARY KEY (run_id, diff_id)
);

CREATE TABLE IF NOT EXISTS decisions (
    run_id TEXT NOT NULL,
    checkpoint_index INTEGER,
    time INTEGER NOT NULL,
    task_id TEXT NOT NULL,
    reservation_id TEXT,
    required_cap TEXT,
    priority_level INTEGER,
    priority_raw TEXT,
    waited INTEGER,
    rank_no INTEGER,
    rank_key_json TEXT,
    decision TEXT,
    queue_position INTEGER,
    instrument_id TEXT,
    quota_spec_id TEXT,
    quota_amount INTEGER,
    reason TEXT,
    blockers_json TEXT,
    PRIMARY KEY (run_id, time, task_id)
);

CREATE TABLE IF NOT EXISTS queue_positions (
    run_id TEXT NOT NULL,
    time INTEGER NOT NULL,
    task_id TEXT NOT NULL,
    position INTEGER,
    priority_level INTEGER,
    waited INTEGER,
    rank_key_json TEXT,
    PRIMARY KEY (run_id, time, task_id)
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    time INTEGER,
    kind TEXT,
    reservation_id TEXT,
    window_id TEXT,
    spec_id TEXT,
    task_id TEXT,
    amount_min INTEGER,
    delta_used INTEGER,
    delta_held INTEGER,
    reason TEXT,
    schema_version INTEGER,
    revision INTEGER,
    PRIMARY KEY (run_id, seq)
);

CREATE TABLE IF NOT EXISTS admission_order (
    run_id TEXT NOT NULL,
    admit_seq INTEGER NOT NULL,
    task_id TEXT,
    time INTEGER,
    instrument_id TEXT,
    wait_min INTEGER,
    duration_min INTEGER,
    rank_no INTEGER,
    reservation_id TEXT,
    required_cap TEXT,
    priority_level INTEGER,
    PRIMARY KEY (run_id, admit_seq)
);

CREATE TABLE IF NOT EXISTS recompute_scenarios (
    run_id TEXT NOT NULL,
    event_seq INTEGER NOT NULL,
    time INTEGER,
    kind TEXT,
    target_json TEXT,
    closure_json TEXT,
    stats_json TEXT,
    suffix_matched INTEGER,
    completeness_matched INTEGER,
    ledger_matched INTEGER,
    outcome_json TEXT,
    PRIMARY KEY (run_id, event_seq)
);

CREATE INDEX IF NOT EXISTS idx_decisions_task ON decisions(run_id, task_id, time);
CREATE INDEX IF NOT EXISTS idx_ledger_task ON ledger_entries(run_id, task_id);
CREATE INDEX IF NOT EXISTS idx_queue_task ON queue_positions(run_id, task_id, time);
"""


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


class Store:
    def __init__(self, path: str | pathlib.Path) -> None:
        self.path = str(path)
        pathlib.Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys=ON")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    @classmethod
    def open_fresh(cls, path: str | pathlib.Path) -> "Store":
        target = pathlib.Path(path)
        if target.exists():
            target.unlink()
        return cls(target)

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Store":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def set_meta(self, key: str, value: Any) -> None:
        self.conn.execute(
            "INSERT INTO meta(key, value) VALUES(?, ?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (key, _dumps(value) if not isinstance(value, str) else value),
        )
        self.conn.commit()

    def persist_dimensions(self, run_id: str, bundle: Any, norm: Any | None = None) -> None:
        for inst in bundle.instruments:
            self.conn.execute(
                "INSERT OR REPLACE INTO dim_instruments VALUES (?,?,?,?,?,?,?,?)",
                (run_id, inst.instrument_id, inst.name, _dumps(list(inst.capabilities)),
                 inst.slots, inst.initial_busy, _dumps(list(inst.raw_capability_tags)),
                 inst.source_schema),
            )
        for resv in bundle.reservations:
            self.conn.execute(
                "INSERT OR REPLACE INTO dim_reservations VALUES (?,?,?,?,?,?,?,?)",
                (run_id, resv.reservation_id, resv.owner_id, resv.owner_name,
                 resv.window_start, resv.window_end, resv.window_label, resv.source_schema),
            )
        for task in bundle.tasks:
            self.conn.execute(
                "INSERT OR REPLACE INTO dim_tasks VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, task.task_id, task.file_name, task.reservation_id, task.priority_raw,
                 task.priority_level, task.cap_raw, task.required_cap, task.submit_time,
                 task.duration_min, task.source_schema),
            )
        for spec in bundle.quota_specs:
            self.conn.execute(
                "INSERT OR REPLACE INTO dim_quota_specs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, spec.spec_id, spec.doc_id, spec.reservation_id, spec.window_id,
                 spec.window_start, spec.window_end, spec.limit_min, spec.uom,
                 _dumps(list(spec.cap_scope)), spec.schema_version, spec.schema_marker,
                 spec.revision, spec.effective_time, spec.raw_amount, spec.raw_unit,
                 _dumps(spec.raw_paths)),
            )
        for ev in bundle.events:
            self.conn.execute(
                "INSERT OR REPLACE INTO events VALUES (?,?,?,?,?)",
                (run_id, ev.seq, ev.time, ev.kind, _dumps(ev.data)),
            )
        if norm is not None:
            for diff in norm.diffs:
                self.conn.execute(
                    "INSERT OR REPLACE INTO normalization_diffs VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (run_id, diff["diff_id"], diff["reservation_id"], diff["window_id"],
                     diff["location"], diff["field"], diff["field_label"], diff["change_type"],
                     _dumps(diff["from_version"]), _dumps(diff["to_version"])),
                )
        self.conn.commit()

    def persist_run(self, result: Any, bundle: Any | None = None, norm: Any | None = None,
                    persist_dimensions: bool = True) -> None:
        run_id = result.run_id
        if persist_dimensions and bundle is not None:
            self.persist_dimensions(run_id, bundle, norm)

        for rec in result.records:
            self.conn.execute(
                "INSERT OR REPLACE INTO decisions VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, rec.get("checkpoint_index"), rec["time"], rec["task_id"],
                 rec.get("reservation_id"), rec.get("required_cap"), rec.get("priority_level"),
                 rec.get("priority_raw"), rec.get("waited"), rec.get("rank_no"),
                 _dumps(rec.get("rank_key")), rec["decision"], rec.get("queue_position"),
                 rec.get("instrument_id"), rec.get("quota_spec_id"), rec.get("quota_amount"),
                 rec.get("reason"), _dumps(rec.get("blockers", []))),
            )
        for pos in result.queue_position_history:
            self.conn.execute(
                "INSERT OR REPLACE INTO queue_positions VALUES (?,?,?,?,?,?,?)",
                (run_id, pos["time"], pos["task_id"], pos["position"],
                 pos["priority_level"], pos["waited"], _dumps(pos["rank_key"])),
            )
        if result.ledger is not None:
            for entry in result.ledger.entries:
                self.conn.execute(
                    "INSERT OR REPLACE INTO ledger_entries VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, entry.seq, entry.time, entry.kind, entry.reservation_id,
                     entry.window_id, entry.spec_id, entry.task_id, entry.amount_min,
                     entry.delta_used, entry.delta_held, entry.reason,
                     entry.schema_version, entry.revision),
                )
        for item in result.admission_order:
            self.conn.execute(
                "INSERT OR REPLACE INTO admission_order VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, item["admit_seq"], item["task_id"], item["time"],
                 item["instrument_id"], item.get("wait_min"), item.get("duration_min"),
                 item.get("rank_no"), item.get("reservation_id"), item.get("required_cap"),
                 item.get("priority_level")),
            )
        self.conn.commit()

    def persist_recompute(self, run_id: str, outcome: dict[str, Any]) -> None:
        closure = outcome["closure"]
        stats = outcome["recompute_stats"]
        self.conn.execute(
            "INSERT OR REPLACE INTO recompute_scenarios VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, outcome["event_seq"], outcome["time"], outcome["kind"],
             _dumps(outcome["target"]), _dumps(closure), _dumps(stats),
             1 if outcome["suffix_equality"]["matched"] else 0,
             1 if outcome["closure_completeness"]["matched"] else 0,
             1 if outcome["merged_ledger"]["matched"] else 0,
             _dumps(outcome)),
        )
        self.conn.commit()

    # -- 回查接口 ----------------------------------------------------------
    def query_decisions(self, task_id: str, run_id: str = "main",
                        at_time: int | None = None) -> list[dict[str, Any]]:
        sql = ("SELECT * FROM decisions WHERE run_id=? AND task_id=?")
        params: list[Any] = [run_id, task_id]
        if at_time is not None:
            sql += " AND time<=?"
            params.append(at_time)
        sql += " ORDER BY time, rank_no"
        rows = self.conn.execute(sql, params).fetchall()
        return [dict(row) for row in rows]

    def query_latest_basis(self, task_id: str, at_time: int, run_id: str = "main") -> dict[str, Any] | None:
        rows = self.query_decisions(task_id, run_id=run_id, at_time=at_time)
        return rows[-1] if rows else None

    def query_ledger(self, task_id: str, run_id: str = "main") -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM ledger_entries WHERE run_id=? AND task_id=? ORDER BY seq",
            (run_id, task_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def query_account(self, reservation_id: str, run_id: str = "main") -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT DISTINCT reservation_id, window_id, spec_id, kind, time, "
            "amount_min, delta_used, delta_held, reason FROM ledger_entries "
            "WHERE run_id=? AND reservation_id=? ORDER BY time, seq",
            (run_id, reservation_id),
        ).fetchall()
        return [dict(row) for row in rows]

    def table_counts(self) -> dict[str, int]:
        tables = ["dim_instruments", "dim_reservations", "dim_tasks", "dim_quota_specs",
                  "events", "normalization_diffs", "decisions", "queue_positions",
                  "ledger_entries", "admission_order", "recompute_scenarios"]
        return {table: self.conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]
                for table in tables}
