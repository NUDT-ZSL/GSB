"""SQLite 持久化与复盘回读（业务要求 8）。仅使用标准库 sqlite3。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .pipeline import AdjudicationResult

SCHEMA = """
CREATE TABLE IF NOT EXISTS windows (
    window_id TEXT NOT NULL PRIMARY KEY,
    start_iso TEXT,
    window_minutes INTEGER,
    rules_json TEXT,
    seed INTEGER,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS changes (
    window_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    team TEXT,
    title TEXT,
    change_type TEXT,
    affected_services_json TEXT,
    service_id TEXT,
    planned_start_minute INTEGER,
    duration_minutes INTEGER,
    planned_end_minute INTEGER,
    shared_resources_json TEXT,
    order_after_json TEXT,
    field_sources_json TEXT,
    PRIMARY KEY (window_id, change_id)
);

CREATE TABLE IF NOT EXISTS invalid_applications (
    window_id TEXT NOT NULL,
    ref TEXT,
    change_id TEXT,
    source_index INTEGER,
    reasons_json TEXT,
    raw_json TEXT,
    row_seq INTEGER PRIMARY KEY AUTOINCREMENT
);

CREATE TABLE IF NOT EXISTS conflict_pairs (
    window_id TEXT NOT NULL,
    pair_key TEXT NOT NULL,
    change_a TEXT NOT NULL,
    change_b TEXT NOT NULL,
    conflict_types_json TEXT NOT NULL,
    primary_type TEXT NOT NULL,
    basis_json TEXT NOT NULL,
    same_window INTEGER,
    time_overlap INTEGER,
    overlap_minutes INTEGER,
    PRIMARY KEY (window_id, pair_key)
);

CREATE TABLE IF NOT EXISTS batches (
    window_id TEXT NOT NULL,
    batch_uid TEXT NOT NULL,
    batch_index INTEGER NOT NULL,
    change_ids_json TEXT NOT NULL,
    ordered_change_ids_json TEXT NOT NULL,
    duration_minutes_serial INTEGER,
    span_minutes_parallel INTEGER,
    capacity_ok INTEGER,
    capacity_split INTEGER,
    notes_json TEXT,
    PRIMARY KEY (window_id, batch_uid)
);

CREATE TABLE IF NOT EXISTS batch_members (
    window_id TEXT NOT NULL,
    batch_uid TEXT NOT NULL,
    batch_index INTEGER NOT NULL,
    change_id TEXT NOT NULL,
    intra_position INTEGER NOT NULL,
    global_position INTEGER NOT NULL,
    PRIMARY KEY (window_id, change_id)
);

CREATE TABLE IF NOT EXISTS advice (
    window_id TEXT NOT NULL,
    change_id TEXT NOT NULL,
    recommended_action TEXT NOT NULL,
    recommended_action_label TEXT,
    conflict_degree INTEGER,
    reason_code TEXT,
    reason TEXT,
    targets_json TEXT,
    basis_entries_json TEXT,
    alternative_actions_json TEXT,
    PRIMARY KEY (window_id, change_id)
);

CREATE TABLE IF NOT EXISTS adjudication_runs (
    run_id TEXT PRIMARY KEY,
    window_id TEXT NOT NULL,
    run_at TEXT NOT NULL,
    input_fingerprint TEXT,
    result_fingerprint TEXT,
    report_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_conflict_a ON conflict_pairs(window_id, change_a);
CREATE INDEX IF NOT EXISTS idx_conflict_b ON conflict_pairs(window_id, change_b);
CREATE INDEX IF NOT EXISTS idx_member_change ON batch_members(window_id, change_id);
CREATE INDEX IF NOT EXISTS idx_advice_change ON advice(window_id, change_id);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    if str(path) != ":memory:":
        path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def persist_result(db_path: str | Path, result: AdjudicationResult,
                   seed: int | None = None) -> dict[str, Any]:
    """把一次裁决的全部结论写入 SQLite（同窗口重跑先清旧行，保留 runs 历史）。"""
    conn = connect(db_path)
    try:
        now = datetime.now(timezone.utc).isoformat()
        wid = result.window.window_id
        with conn:
            for table in ("batch_members", "batches", "advice", "conflict_pairs",
                          "invalid_applications", "changes", "windows"):
                conn.execute(f"DELETE FROM {table} WHERE window_id = ?", (wid,))

            conn.execute(
                "INSERT INTO windows(window_id, start_iso, window_minutes, rules_json, seed, updated_at) "
                "VALUES (?,?,?,?,?,?)",
                (wid, result.window.start_iso, result.window.minutes,
                 json.dumps(result.window.rules, ensure_ascii=False), seed, now))

            for change in result.changes:
                conn.execute(
                    "INSERT INTO changes(window_id, change_id, team, title, change_type, "
                    "affected_services_json, service_id, planned_start_minute, duration_minutes, "
                    "planned_end_minute, shared_resources_json, order_after_json, field_sources_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (wid, change.change_id, change.team, change.title, change.change_type,
                     json.dumps(change.affected_services, ensure_ascii=False),
                     change.service_id, change.planned_start_minute, change.duration_minutes,
                     change.planned_end_minute,
                     json.dumps(change.shared_resources, ensure_ascii=False),
                     json.dumps(change.order_after, ensure_ascii=False),
                     json.dumps(change.sources, ensure_ascii=False)))

            for invalid in result.invalid:
                conn.execute(
                    "INSERT INTO invalid_applications(window_id, ref, change_id, source_index, "
                    "reasons_json, raw_json) VALUES (?,?,?,?,?,?)",
                    (wid, invalid.ref, invalid.change_id, invalid.index,
                     json.dumps([i.to_dict() for i in invalid.issues], ensure_ascii=False),
                     json.dumps(invalid.raw, ensure_ascii=False)))

            for pair in result.analysis.pairs:
                conn.execute(
                    "INSERT INTO conflict_pairs(window_id, pair_key, change_a, change_b, "
                    "conflict_types_json, primary_type, basis_json, same_window, time_overlap, "
                    "overlap_minutes) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (wid, pair.pair_key, pair.change_a, pair.change_b,
                     json.dumps(pair.conflict_types, ensure_ascii=False), pair.primary_type,
                     json.dumps(pair.basis, ensure_ascii=False),
                     1 if pair.same_window else 0,
                     1 if pair.time_overlap else 0, pair.overlap_minutes))

            global_pos = 0
            for batch in result.batches:
                conn.execute(
                    "INSERT INTO batches(window_id, batch_uid, batch_index, change_ids_json, "
                    "ordered_change_ids_json, duration_minutes_serial, span_minutes_parallel, "
                    "capacity_ok, capacity_split, notes_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (wid, batch.batch_uid, batch.batch_index,
                     json.dumps(batch.change_ids, ensure_ascii=False),
                     json.dumps(batch.ordered_change_ids, ensure_ascii=False),
                     batch.duration_minutes, batch.span_minutes,
                     1 if batch.capacity_ok else 0,
                     1 if batch.capacity_split else 0,
                     json.dumps(batch.notes, ensure_ascii=False)))
                for intra, cid in enumerate(batch.ordered_change_ids, start=1):
                    global_pos += 1
                    conn.execute(
                        "INSERT INTO batch_members(window_id, batch_uid, batch_index, change_id, "
                        "intra_position, global_position) VALUES (?,?,?,?,?,?)",
                        (wid, batch.batch_uid, batch.batch_index, cid, intra, global_pos))

            for item in result.advice:
                conn.execute(
                    "INSERT INTO advice(window_id, change_id, recommended_action, "
                    "recommended_action_label, conflict_degree, reason_code, reason, "
                    "targets_json, basis_entries_json, alternative_actions_json) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (wid, item.change_id, item.action, item.action_label,
                     item.conflict_degree, item.reason_code, item.reason,
                     json.dumps(item.targets, ensure_ascii=False),
                     json.dumps(item.basis_entries, ensure_ascii=False),
                     json.dumps(item.alternative_actions, ensure_ascii=False)))

            run_id = f"{wid}-{result.result_fingerprint[:16]}"
            report_json = json.dumps(result.to_report_dict(), ensure_ascii=False)
            conn.execute(
                "INSERT OR REPLACE INTO adjudication_runs(run_id, window_id, run_at, "
                "input_fingerprint, result_fingerprint, report_json) VALUES (?,?,?,?,?,?)",
                (run_id, wid, now, result.input_fingerprint, result.result_fingerprint,
                 report_json))
        return {"db_path": str(db_path), "window_id": wid, "run_id": run_id,
                "persisted_at": now,
                "counts": {
                    "changes": len(result.changes),
                    "invalid": len(result.invalid),
                    "conflict_pairs": len(result.analysis.pairs),
                    "batches": len(result.batches),
                    "advice": len(result.advice),
                }}
    finally:
        conn.close()


def readback_change(db_path: str | Path, window_id: str, change_id: str) -> dict[str, Any]:
    """按窗口与变更标识回读当初的冲突类型、批次归属与建议依据。"""
    conn = connect(db_path)
    try:
        window_row = conn.execute("SELECT * FROM windows WHERE window_id=?", (window_id,)).fetchone()
        change_row = conn.execute(
            "SELECT * FROM changes WHERE window_id=? AND change_id=?",
            (window_id, change_id)).fetchone()
        invalid_row = conn.execute(
            "SELECT * FROM invalid_applications WHERE window_id=? AND change_id=?",
            (window_id, change_id)).fetchone()
        conflict_rows = conn.execute(
            "SELECT * FROM conflict_pairs WHERE window_id=? AND (change_a=? OR change_b=?) "
            "ORDER BY pair_key", (window_id, change_id, change_id)).fetchall()
        member_row = conn.execute(
            "SELECT * FROM batch_members WHERE window_id=? AND change_id=?",
            (window_id, change_id)).fetchone()
        batch_row = None
        if member_row:
            batch_row = conn.execute(
                "SELECT * FROM batches WHERE window_id=? AND batch_uid=?",
                (window_id, member_row["batch_uid"])).fetchone()
        advice_row = conn.execute(
            "SELECT * FROM advice WHERE window_id=? AND change_id=?",
            (window_id, change_id)).fetchone()
        run_row = conn.execute(
            "SELECT run_id, run_at, result_fingerprint FROM adjudication_runs "
            "WHERE window_id=? ORDER BY run_at DESC LIMIT 1", (window_id,)).fetchone()

        def loads(value: Any, default: Any) -> Any:
            if value is None:
                return default
            return json.loads(value)

        return {
            "window": dict(window_row) if window_row else None,
            "change": dict(change_row) if change_row else None,
            "invalid_application": dict(invalid_row) if invalid_row else None,
            "conflicts": [
                {
                    "pair_key": r["pair_key"],
                    "counterpart": r["change_b"] if r["change_a"] == change_id else r["change_a"],
                    "conflict_types": loads(r["conflict_types_json"], []),
                    "primary_type": r["primary_type"],
                    "basis": loads(r["basis_json"], {}),
                    "time_overlap": bool(r["time_overlap"]),
                } for r in conflict_rows
            ],
            "batch_assignment": (
                {
                    "batch_uid": member_row["batch_uid"],
                    "batch_index": member_row["batch_index"],
                    "intra_position": member_row["intra_position"],
                    "global_position": member_row["global_position"],
                    "batch_ordered_change_ids": loads(
                        batch_row["ordered_change_ids_json"], []) if batch_row else [],
                    "duration_minutes_serial": batch_row["duration_minutes_serial"] if batch_row else None,
                } if member_row else None
            ),
            "advice": (
                {
                    "recommended_action": advice_row["recommended_action"],
                    "recommended_action_label": advice_row["recommended_action_label"],
                    "conflict_degree": advice_row["conflict_degree"],
                    "reason_code": advice_row["reason_code"],
                    "reason": advice_row["reason"],
                    "targets": loads(advice_row["targets_json"], []),
                    "basis_entries": loads(advice_row["basis_entries_json"], []),
                    "alternative_actions": loads(advice_row["alternative_actions_json"], []),
                } if advice_row else None
            ),
            "recorded_run": dict(run_row) if run_row else None,
        }
    finally:
        conn.close()


def list_windows(db_path: str | Path) -> list[dict[str, Any]]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT w.window_id, w.start_iso, w.window_minutes, w.updated_at, "
            "(SELECT COUNT(*) FROM changes c WHERE c.window_id=w.window_id) AS change_count, "
            "(SELECT COUNT(*) FROM conflict_pairs p WHERE p.window_id=w.window_id) AS conflict_count, "
            "(SELECT COUNT(*) FROM batches b WHERE b.window_id=w.window_id) AS batch_count, "
            "(SELECT COUNT(*) FROM advice a WHERE a.window_id=w.window_id) AS advice_count "
            "FROM windows w ORDER BY w.updated_at DESC").fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def list_changes(db_path: str | Path, window_id: str) -> list[dict[str, Any]]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT c.change_id, c.team, c.service_id, c.change_type, "
            "m.batch_index, m.intra_position, a.recommended_action, a.reason_code "
            "FROM changes c LEFT JOIN batch_members m "
            "ON c.window_id=m.window_id AND c.change_id=m.change_id "
            "LEFT JOIN advice a ON c.window_id=a.window_id AND c.change_id=a.change_id "
            "WHERE c.window_id=? ORDER BY c.change_id", (window_id,)).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()
