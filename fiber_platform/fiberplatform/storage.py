"""SQLite 持久化：批次账目、层级曝光集合、版本化覆盖快照与归因。

版本语义
--------
- 每次完整运行（``persist_run``）分配一个单调递增的 ``ledger_version``，
  同一轮的全部场景/批次共用该版本；``runs`` 表记录种子与配置哈希。
- 覆盖快照以 ``(ledger_version, batch_no, node_id)`` 为主键整体写入；
  ``snapshot_versions`` 记录每个 ``batch_no`` 的当前版本。
- 重跑同一批/同一工作区产生新版本时，旧版本快照不会被删除，而是可通过
  :func:`stale_snapshots` 识别为“已失效旧快照”，当前版本由
  :func:`latest_coverage` / 视图查询得到。
- 账目与批次清单来自同一批内存结果写入，保证逐项可对账。
"""

from __future__ import annotations

import json
import os
import sqlite3
from typing import Dict, List, Optional, Sequence

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    ledger_version INTEGER PRIMARY KEY,
    run_id TEXT NOT NULL UNIQUE,
    seed INTEGER,
    config_hash TEXT,
    data_dir TEXT,
    created_note TEXT
);

CREATE TABLE IF NOT EXISTS batch_ledger (
    ledger_version INTEGER NOT NULL,
    batch_no TEXT NOT NULL,
    scenario_id TEXT,
    batch_seq INTEGER,
    query_id TEXT,
    environment TEXT,
    strategy TEXT,
    status TEXT NOT NULL,
    reject_code TEXT,
    budget_total REAL,
    display_slots INTEGER,
    budget_consumed REAL DEFAULT 0,
    budget_remaining REAL,
    exploration_count INTEGER DEFAULT 0,
    exploitation_count INTEGER DEFAULT 0,
    item_count INTEGER DEFAULT 0,
    candidate_count INTEGER DEFAULT 0,
    exception_count INTEGER DEFAULT 0,
    PRIMARY KEY (ledger_version, batch_no)
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    ledger_version INTEGER NOT NULL,
    batch_no TEXT NOT NULL,
    seq INTEGER NOT NULL,
    material_id TEXT,
    material_name TEXT,
    node_id TEXT,
    is_exploration INTEGER NOT NULL,
    slot_kind TEXT,
    environment TEXT,
    amount REAL NOT NULL DEFAULT 0,
    initial_score REAL,
    ucb_value REAL,
    priority REAL,
    gap_at_pick REAL,
    PRIMARY KEY (ledger_version, batch_no, seq)
);

CREATE TABLE IF NOT EXISTS exceptions (
    ledger_version INTEGER NOT NULL,
    batch_no TEXT NOT NULL,
    seq INTEGER NOT NULL,
    material_id TEXT,
    business_code TEXT NOT NULL,
    message TEXT,
    raw_text TEXT,
    unmatched_terms TEXT,
    PRIMARY KEY (ledger_version, batch_no, seq)
);

CREATE TABLE IF NOT EXISTS exposure_members (
    ledger_version INTEGER NOT NULL,
    scenario_id TEXT NOT NULL,
    node_id TEXT NOT NULL,
    material_id TEXT NOT NULL,
    first_batch_no TEXT,
    last_batch_no TEXT,
    times_exposed INTEGER NOT NULL DEFAULT 1,
    PRIMARY KEY (ledger_version, scenario_id, node_id, material_id)
);

CREATE TABLE IF NOT EXISTS coverage_snapshot (
    ledger_version INTEGER NOT NULL,
    batch_no TEXT NOT NULL,
    batch_seq INTEGER,
    scenario_id TEXT,
    node_id TEXT NOT NULL,
    node_name_zh TEXT,
    node_level INTEGER,
    candidate_count INTEGER,
    exposed_distinct INTEGER,
    batch_exposure_count INTEGER,
    coverage_rate REAL,
    uncovered_streak INTEGER,
    PRIMARY KEY (ledger_version, batch_no, node_id)
);

CREATE TABLE IF NOT EXISTS attribution (
    ledger_version INTEGER NOT NULL,
    batch_no TEXT NOT NULL,
    scenario_id TEXT,
    node_id TEXT NOT NULL,
    node_name_zh TEXT,
    node_level INTEGER,
    uncovered_streak INTEGER,
    candidate_count INTEGER,
    node_max_score REAL,
    node_mean_score REAL,
    entry_gate REAL,
    score_band TEXT,
    cause_code TEXT NOT NULL,
    action TEXT,
    suggestion TEXT,
    evidence TEXT,
    PRIMARY KEY (ledger_version, batch_no, node_id)
);

CREATE TABLE IF NOT EXISTS snapshot_versions (
    batch_no TEXT PRIMARY KEY,
    current_ledger_version INTEGER NOT NULL,
    scenario_id TEXT
);

CREATE VIEW IF NOT EXISTS v_current_coverage AS
SELECT c.*
FROM coverage_snapshot c
JOIN snapshot_versions v
  ON c.batch_no = v.batch_no
 AND c.ledger_version = v.current_ledger_version;

CREATE VIEW IF NOT EXISTS v_stale_coverage AS
SELECT c.ledger_version AS stale_version,
       c.batch_no, c.node_id, c.coverage_rate, c.uncovered_streak,
       v.current_ledger_version
FROM coverage_snapshot c
JOIN snapshot_versions v ON c.batch_no = v.batch_no
WHERE c.ledger_version < v.current_ledger_version;
"""


def connect(db_path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    return conn


def reset_database(db_path: str) -> None:
    if os.path.exists(db_path):
        os.remove(db_path)
    for suffix in ("-wal", "-shm"):
        extra = db_path + suffix
        if os.path.exists(extra):
            os.remove(extra)


def next_ledger_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT COALESCE(MAX(ledger_version), 0) + 1 AS v FROM runs").fetchone()
    return int(row["v"])


def begin_run(conn: sqlite3.Connection, seed: int, config_hash: str,
              data_dir: str, note: str = "") -> int:
    version = next_ledger_version(conn)
    run_id = f"R{version:04d}-seed{seed}"
    conn.execute(
        "INSERT INTO runs (ledger_version, run_id, seed, config_hash, data_dir, created_note) "
        "VALUES (?, ?, ?, ?, ?, ?)",
        (version, run_id, seed, config_hash, data_dir, note),
    )
    conn.commit()
    return version


def persist_batch(conn: sqlite3.Connection, version: int, batch: dict) -> None:
    """把单个批次结果整体写入账目/条目/异常/曝光集合/快照/归因。"""
    batch_no = batch["batch_no"]
    conn.execute(
        """INSERT INTO batch_ledger (
            ledger_version, batch_no, scenario_id, batch_seq, query_id, environment,
            strategy, status, reject_code, budget_total, display_slots,
            budget_consumed, budget_remaining, exploration_count,
            exploitation_count, item_count, candidate_count, exception_count)
           VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (version, batch_no, batch.get("scenario_id"), batch.get("batch_seq"),
         batch.get("query_id"), batch.get("environment"), batch.get("strategy"),
         batch["status"], batch.get("reject_code"), batch.get("budget_total"),
         batch.get("display_slots"), batch.get("budget_consumed", 0),
         batch.get("budget_remaining"), batch.get("exploration_count", 0),
         batch.get("exploitation_count", 0), batch.get("item_count", 0),
         batch.get("candidate_count", 0), batch.get("exception_count", 0)),
    )

    for item in batch.get("items", []):
        conn.execute(
            """INSERT INTO ledger_entries (
                ledger_version, batch_no, seq, material_id, material_name, node_id,
                is_exploration, slot_kind, environment, amount, initial_score,
                ucb_value, priority, gap_at_pick)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (version, batch_no, item["seq"], item["material_id"],
             item.get("material_name"), item["node_id"],
             1 if item["is_exploration"] else 0, item.get("slot_kind"),
             item.get("environment"), item.get("amount", 0),
             item.get("initial_score"), item.get("ucb_value"),
             item.get("priority"), item.get("gap_at_pick")),
        )

    for exc in batch.get("exceptions", []):
        conn.execute(
            """INSERT INTO exceptions (
                ledger_version, batch_no, seq, material_id, business_code,
                message, raw_text, unmatched_terms)
               VALUES (?,?,?,?,?,?,?,?)""",
            (version, batch_no, exc["seq"], exc.get("material_id"),
             exc["business_code"], exc.get("message"), exc.get("raw_text"),
             json.dumps(exc.get("unmatched_terms", []), ensure_ascii=False)),
        )

    for item in batch.get("items", []):
        conn.execute(
            """INSERT INTO exposure_members (
                ledger_version, scenario_id, node_id, material_id, first_batch_no,
                last_batch_no, times_exposed)
               VALUES (?,?,?,?,?,?,1)
               ON CONFLICT(ledger_version, scenario_id, node_id, material_id) DO UPDATE SET
                 last_batch_no=excluded.last_batch_no,
                 times_exposed=exposure_members.times_exposed + 1""",
            (version, batch.get("scenario_id"), item["node_id"],
             item["material_id"], batch_no, batch_no),
        )

    for row in batch.get("coverage", []):
        conn.execute(
            """INSERT INTO coverage_snapshot (
                ledger_version, batch_no, batch_seq, scenario_id, node_id,
                node_name_zh, node_level, candidate_count, exposed_distinct,
                batch_exposure_count, coverage_rate, uncovered_streak)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
            (version, batch_no, row.get("batch_seq"), batch.get("scenario_id"),
             row["node_id"], row.get("node_name_zh"), row.get("node_level"),
             row.get("candidate_count"), row.get("exposed_distinct"),
             row.get("batch_exposure_count"), row.get("coverage_rate"),
             row.get("uncovered_streak")),
        )

    for row in batch.get("attribution", []):
        conn.execute(
            """INSERT INTO attribution (
                ledger_version, batch_no, scenario_id, node_id, node_name_zh,
                node_level, uncovered_streak, candidate_count, node_max_score, node_mean_score,
                entry_gate, score_band, cause_code, action, suggestion, evidence)
               VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (version, batch_no, row.get("scenario_id"), row["node_id"],
             row.get("node_name_zh"), row.get("node_level"),
             row.get("uncovered_streak"),
             row.get("candidate_count"), row.get("node_max_score"),
             row.get("node_mean_score"), row.get("entry_gate"),
             row.get("score_band"), row["cause_code"], row.get("action"),
             row.get("suggestion"),
             json.dumps(row.get("evidence", {}), ensure_ascii=False)),
        )

    conn.execute(
        """INSERT INTO snapshot_versions (batch_no, current_ledger_version, scenario_id)
           VALUES (?,?,?)
           ON CONFLICT(batch_no) DO UPDATE SET
             current_ledger_version=excluded.current_ledger_version,
             scenario_id=excluded.scenario_id""",
        (batch_no, version, batch.get("scenario_id")),
    )
    conn.commit()


def persist_run(conn: sqlite3.Connection, seed: int, config_hash: str,
                data_dir: str, batches: Sequence[dict], note: str = "") -> int:
    version = begin_run(conn, seed, config_hash, data_dir, note)
    for batch in batches:
        persist_batch(conn, version, batch)
    return version


# ---------------------------------------------------------------------------
# 运营员跨批回看查询
# ---------------------------------------------------------------------------
def fetch_ledger(conn: sqlite3.Connection, version: Optional[int] = None,
                 batch_no: Optional[str] = None) -> List[dict]:
    sql = "SELECT * FROM batch_ledger WHERE 1=1"
    params: list = []
    if version is not None:
        sql += " AND ledger_version=?"
        params.append(version)
    if batch_no is not None:
        sql += " AND batch_no=?"
        params.append(batch_no)
    sql += " ORDER BY ledger_version, batch_seq"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def fetch_entries(conn: sqlite3.Connection, batch_no: str,
                  version: Optional[int] = None) -> List[dict]:
    if version is None:
        row = conn.execute(
            "SELECT current_ledger_version AS v FROM snapshot_versions WHERE batch_no=?",
            (batch_no,)).fetchone()
        version = row["v"] if row else None
    return [dict(r) for r in conn.execute(
        "SELECT * FROM ledger_entries WHERE ledger_version=? AND batch_no=? ORDER BY seq",
        (version, batch_no)).fetchall()]


def coverage_series(conn: sqlite3.Connection, node_id: str,
                    version: Optional[int] = None,
                    scenario_id: Optional[str] = None) -> List[dict]:
    if version is None:
        rows = conn.execute(
            """SELECT c.* FROM v_current_coverage c WHERE c.node_id=?
               ORDER BY c.scenario_id, c.batch_seq""", (node_id,)).fetchall()
    else:
        rows = conn.execute(
            """SELECT * FROM coverage_snapshot WHERE ledger_version=? AND node_id=?
               ORDER BY scenario_id, batch_seq""", (version, node_id)).fetchall()
    if scenario_id is not None:
        rows = [r for r in rows if r["scenario_id"] == scenario_id]
    return [dict(r) for r in rows]


def exposure_history(conn: sqlite3.Connection, node_id: str,
                     version: Optional[int] = None,
                     scenario_id: Optional[str] = None) -> List[dict]:
    if version is None:
        row = conn.execute("SELECT MAX(current_ledger_version) AS v FROM snapshot_versions").fetchone()
        version = row["v"]
    sql = ("""SELECT scenario_id, material_id, first_batch_no, last_batch_no,
                     times_exposed FROM exposure_members
              WHERE ledger_version=? AND node_id=?""")
    params: list = [version, node_id]
    if scenario_id is not None:
        sql += " AND scenario_id=?"
        params.append(scenario_id)
    sql += " ORDER BY scenario_id, times_exposed DESC, material_id"
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


def fetch_exceptions(conn: sqlite3.Connection,
                     version: Optional[int] = None) -> List[dict]:
    sql = "SELECT * FROM exceptions"
    params: list = []
    if version is not None:
        sql += " WHERE ledger_version=?"
        params.append(version)
    sql += " ORDER BY ledger_version, batch_no, seq"
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    for row in rows:
        if row.get("unmatched_terms"):
            try:
                row["unmatched_terms"] = json.loads(row["unmatched_terms"])
            except json.JSONDecodeError:
                pass
    return rows


def stale_snapshots(conn: sqlite3.Connection) -> List[dict]:
    return [dict(r) for r in conn.execute(
        "SELECT * FROM v_stale_coverage ORDER BY stale_version, batch_no, node_id"
    ).fetchall()]


def fetch_attribution(conn: sqlite3.Connection,
                      version: Optional[int] = None) -> List[dict]:
    sql = "SELECT * FROM attribution"
    params: list = []
    if version is not None:
        sql += " WHERE ledger_version=?"
        params.append(version)
    sql += " ORDER BY ledger_version, batch_no, node_id"
    rows = [dict(r) for r in conn.execute(sql, params).fetchall()]
    for row in rows:
        if row.get("evidence"):
            try:
                row["evidence"] = json.loads(row["evidence"])
            except json.JSONDecodeError:
                pass
    return rows


def reconcile_batch(conn: sqlite3.Connection, version: int,
                    batch_no: str) -> dict:
    """用 SQLite 内账目独立对账：条目金额合计 vs 台账消耗。"""
    ledger = conn.execute(
        "SELECT * FROM batch_ledger WHERE ledger_version=? AND batch_no=?",
        (version, batch_no)).fetchone()
    if ledger is None:
        return {"batch_no": batch_no, "found": False}
    entry_sum = conn.execute(
        "SELECT COALESCE(SUM(amount),0) AS s, COUNT(*) AS n, "
        "COALESCE(SUM(CASE WHEN is_exploration=1 THEN 1 ELSE 0 END),0) AS ex "
        "FROM ledger_entries WHERE ledger_version=? AND batch_no=?",
        (version, batch_no)).fetchone()
    return {
        "batch_no": batch_no,
        "found": True,
        "status": ledger["status"],
        "ledger_consumed": ledger["budget_consumed"],
        "entry_amount_sum": float(entry_sum["s"]),
        "entry_count": entry_sum["n"],
        "ledger_item_count": ledger["item_count"],
        "exploration_entries": entry_sum["ex"],
        "ledger_exploration_count": ledger["exploration_count"],
        "remaining": ledger["budget_remaining"],
        "budget_total": ledger["budget_total"],
        "consumed_matches_entries": abs(
            float(entry_sum["s"]) - float(ledger["budget_consumed"])) < 1e-9,
        "count_matches": entry_sum["n"] == ledger["item_count"],
        "explore_count_matches": entry_sum["ex"] == ledger["exploration_count"],
        "remaining_matches": abs(
            float(ledger["budget_remaining"])
            - (float(ledger["budget_total"]) - float(ledger["budget_consumed"]))) < 1e-9,
    }
