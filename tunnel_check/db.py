"""SQLite 存储：按班次追加记录，支持历史回看与趋势对比。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    shift_id TEXT NOT NULL,
    shift_time TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    config_json TEXT NOT NULL,
    input_digest TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS terminal_status (
    run_id INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    position_m REAL,
    status TEXT NOT NULL,
    reason_code TEXT,
    reason_detail TEXT,
    input_digest TEXT,
    changed_since_prev INTEGER
);
CREATE TABLE IF NOT EXISTS transfer (
    run_id INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    lag_samples INTEGER,
    lag_deviation INTEGER,
    xcorr_conf REAL,
    degraded INTEGER,
    reg_epsilon REAL,
    max_inverse_gain_db REAL,
    resp_before_json TEXT,
    resp_after_json TEXT,
    tf_curve_json TEXT
);
CREATE TABLE IF NOT EXISTS metrics (
    run_id INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    band_idx INTEGER NOT NULL,
    band_lo REAL,
    band_hi REAL,
    snr_db REAL,
    thd REAL,
    clip_ratio REAL,
    resp_before_db REAL,
    resp_after_db REAL,
    exceed_flags TEXT
);
CREATE TABLE IF NOT EXISTS attribution (
    run_id INTEGER NOT NULL,
    terminal_id TEXT NOT NULL,
    conclusion TEXT,
    confidence REAL,
    action TEXT,
    reasons_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_status_tid ON terminal_status(terminal_id, run_id);
CREATE INDEX IF NOT EXISTS idx_metrics_tid ON metrics(terminal_id, run_id);
CREATE INDEX IF NOT EXISTS idx_attr_tid ON attribution(terminal_id, run_id);
"""


def connect(db_path) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.executescript(SCHEMA)
    return conn


def create_run(conn, shift_id, shift_time, config, input_digest, created_at) -> int:
    cur = conn.execute(
        "INSERT INTO runs(shift_id, shift_time, config_hash, config_json, input_digest, created_at)"
        " VALUES (?,?,?,?,?,?)",
        (shift_id, shift_time, config.hash(), config.canonical_json(), input_digest, created_at))
    return int(cur.lastrowid)


def prev_digest(conn, terminal_id, before_run_id):
    row = conn.execute(
        "SELECT input_digest FROM terminal_status WHERE terminal_id=? AND run_id<?"
        " ORDER BY run_id DESC LIMIT 1", (terminal_id, before_run_id)).fetchone()
    return row[0] if row else None


def insert_status(conn, run_id, entry):
    conn.execute(
        "INSERT INTO terminal_status VALUES (?,?,?,?,?,?,?,?)",
        (run_id, entry["terminal_id"], entry.get("position_m"), entry["status"],
         entry.get("reason_code"), entry.get("reason_detail"),
         entry.get("input_digest"), entry.get("changed_since_prev")))


def insert_transfer(conn, run_id, tid, tr):
    conn.execute(
        "INSERT INTO transfer VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, tid, tr["lag"], tr["lag_deviation"], tr["xcorr_conf"], int(tr["degraded"]),
         tr["reg_epsilon"], tr["max_inverse_gain_db"],
         json.dumps(tr["resp_before_db"]), json.dumps(tr["resp_after_db"]),
         json.dumps(tr["tf_curve_db"])))


def insert_metric(conn, run_id, tid, band_idx, band, row):
    conn.execute(
        "INSERT INTO metrics VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (run_id, tid, band_idx, band[0], band[1], row["snr_db"], row["thd"],
         row["clip_ratio"], row["resp_before_db"], row["resp_after_db"],
         json.dumps(row["exceed_flags"], ensure_ascii=False)))


def insert_attribution(conn, run_id, tid, attr):
    conn.execute(
        "INSERT INTO attribution VALUES (?,?,?,?,?,?)",
        (run_id, tid, attr["conclusion"], attr["confidence"], attr["action"],
         json.dumps(attr["reasons"], ensure_ascii=False)))


def latest_run_id(conn):
    row = conn.execute("SELECT MAX(run_id) FROM runs").fetchone()
    return row[0]


def load_run(conn, run_id) -> dict:
    run = conn.execute("SELECT * FROM runs WHERE run_id=?", (run_id,)).fetchone()
    if run is None:
        raise KeyError(f"run_id {run_id} 不存在")
    status = conn.execute(
        "SELECT * FROM terminal_status WHERE run_id=? ORDER BY terminal_id", (run_id,)).fetchall()
    transfer = conn.execute(
        "SELECT * FROM transfer WHERE run_id=? ORDER BY terminal_id", (run_id,)).fetchall()
    metrics = conn.execute(
        "SELECT * FROM metrics WHERE run_id=? ORDER BY terminal_id, band_idx", (run_id,)).fetchall()
    attr = conn.execute(
        "SELECT * FROM attribution WHERE run_id=? ORDER BY terminal_id", (run_id,)).fetchall()
    return {"run": run, "status": status, "transfer": transfer,
            "metrics": metrics, "attribution": attr}


def history(conn, terminal_id) -> dict:
    runs = conn.execute(
        "SELECT run_id, shift_id, shift_time, config_hash FROM runs ORDER BY run_id").fetchall()
    metrics = conn.execute(
        "SELECT run_id, band_idx, snr_db, thd, clip_ratio, resp_before_db, resp_after_db"
        " FROM metrics WHERE terminal_id=? ORDER BY run_id, band_idx", (terminal_id,)).fetchall()
    attr = conn.execute(
        "SELECT run_id, conclusion, confidence, action FROM attribution"
        " WHERE terminal_id=? ORDER BY run_id", (terminal_id,)).fetchall()
    return {"runs": runs, "metrics": metrics, "attribution": attr}
