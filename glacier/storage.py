"""SQLite 存储层：业务记录表 + 跨批次诊断表。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .config import DB_FILENAME, IndexDecl, quote_ident

SCHEMA_SQL = """
PRAGMA journal_mode=DELETE;

CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS arrival_batch (
    batch_no INTEGER PRIMARY KEY,
    phase TEXT NOT NULL CHECK (phase IN ('initial', 'late')),
    label TEXT NOT NULL,
    arrival_at TEXT NOT NULL,
    note TEXT NOT NULL DEFAULT '',
    record_count INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS obs_record (
    record_id INTEGER PRIMARY KEY,
    station_code TEXT NOT NULL,
    obs_time TEXT NOT NULL,
    element TEXT NOT NULL,
    reading REAL NOT NULL,
    batch_no INTEGER NOT NULL REFERENCES arrival_batch(batch_no)
);

-- 诊断表 1：每条查询在每个批次快照下的完整裁决（谓词/覆盖/代价/原因/计划），追加写入。
CREATE TABLE IF NOT EXISTS adj_run (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    snapshot_batch_no INTEGER NOT NULL,
    snapshot_phase TEXT NOT NULL,
    stage TEXT NOT NULL,
    chosen_path_id TEXT NOT NULL,
    path_kind TEXT NOT NULL,
    degenerate INTEGER NOT NULL,
    guard_reason TEXT,
    fallback_reason TEXT,
    total_cost INTEGER NOT NULL,
    predicates_json TEXT NOT NULL,
    coverage_json TEXT NOT NULL,
    costs_json TEXT NOT NULL,
    decision_json TEXT NOT NULL,
    explain_plan_json TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_adj_query_batch
    ON adj_run(query_id, snapshot_batch_no, run_id);

-- 诊断表 2：每个快照下选定路径的命中键顺序快照，用于跨批次顺序稳定性核对。
CREATE TABLE IF NOT EXISTS hit_snapshot (
    query_id TEXT NOT NULL,
    snapshot_batch_no INTEGER NOT NULL,
    path_id TEXT NOT NULL,
    row_count INTEGER NOT NULL,
    ordered_keys_json TEXT NOT NULL,
    rows_json TEXT NOT NULL,
    PRIMARY KEY (query_id, snapshot_batch_no)
);

-- 诊断表 3：顺序扫描基准逐条核对结果。
CREATE TABLE IF NOT EXISTS verification_run (
    verify_id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    snapshot_batch_no INTEGER NOT NULL,
    chosen_path_id TEXT NOT NULL,
    matched INTEGER NOT NULL,
    order_key_match INTEGER NOT NULL,
    hit_count_chosen INTEGER NOT NULL,
    hit_count_baseline INTEGER NOT NULL,
    diff_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
CREATE INDEX IF NOT EXISTS idx_ver_query_batch
    ON verification_run(query_id, snapshot_batch_no);

-- 诊断表 4：迟到批次重估 vs 全量重算一致性对照。
CREATE TABLE IF NOT EXISTS reeval_compare (
    compare_id INTEGER PRIMARY KEY AUTOINCREMENT,
    query_id TEXT NOT NULL,
    snapshot_batch_no INTEGER NOT NULL,
    affected INTEGER NOT NULL,
    added_late_records INTEGER NOT NULL,
    before_path_id TEXT,
    after_path_id TEXT,
    path_changed INTEGER NOT NULL,
    consistent INTEGER NOT NULL,
    order_stable INTEGER,
    detail_json TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%SZ', 'now'))
);
"""


def db_path_for(data_dir: str | Path) -> Path:
    return Path(data_dir) / DB_FILENAME


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def remove_database_files(data_dir: str | Path) -> None:
    base = db_path_for(data_dir)
    for suffix in ("", "-wal", "-shm", "-journal"):
        path = Path(str(base) + suffix)
        if path.exists():
            path.unlink()


def set_meta(conn: sqlite3.Connection, key: str, value: str) -> None:
    conn.execute(
        "INSERT INTO meta(key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
        (key, str(value)),
    )


def get_meta(conn: sqlite3.Connection, key: str, default: str | None = None) -> str | None:
    row = conn.execute("SELECT value FROM meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else default


def insert_batches(conn: sqlite3.Connection, batch_docs: Iterable[dict[str, Any]]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO arrival_batch "
        "(batch_no, phase, label, arrival_at, note, record_count) "
        "VALUES (:batch_no, :phase, :label, :arrival_at, :note, :record_count)",
        [
            {
                "batch_no": batch["batch_no"],
                "phase": batch["phase"],
                "label": batch["label"],
                "arrival_at": batch["arrival_at"],
                "note": batch.get("note", ""),
                "record_count": len(batch.get("records", [])),
            }
            for batch in batch_docs
        ],
    )


def insert_records(conn: sqlite3.Connection, record_docs: Iterable[dict[str, Any]]) -> None:
    conn.executemany(
        "INSERT OR REPLACE INTO obs_record "
        "(record_id, station_code, obs_time, element, reading, batch_no) "
        "VALUES (:record_id, :station_code, :obs_time, :element, :reading, :batch_no)",
        [
            {
                "record_id": record["record_id"],
                "station_code": record["station_code"],
                "obs_time": record["obs_time"],
                "element": record["element"],
                "reading": record["reading"],
                "batch_no": record["batch_no"],
            }
            for record in record_docs
        ],
    )


def create_declared_indexes(conn: sqlite3.Connection, decls: list[IndexDecl]) -> list[str]:
    created: list[str] = []
    for decl in decls:
        columns = ", ".join(quote_ident(column) for column in decl.columns)
        conn.execute(
            f"CREATE INDEX IF NOT EXISTS {quote_ident(decl.name)} "
            f"ON obs_record ({columns})"
        )
        created.append(decl.name)
    conn.commit()
    return created


def max_batch_no(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT MAX(batch_no) AS m FROM arrival_batch").fetchone()
    return int(row["m"] or 0)


def late_batch_numbers(conn: sqlite3.Connection) -> list[int]:
    rows = conn.execute(
        "SELECT batch_no FROM arrival_batch WHERE phase='late' ORDER BY batch_no"
    ).fetchall()
    return [int(row["batch_no"]) for row in rows]


def late_record_ids(conn: sqlite3.Connection) -> set[int]:
    rows = conn.execute(
        "SELECT record_id FROM obs_record WHERE batch_no IN "
        "(SELECT batch_no FROM arrival_batch WHERE phase='late')"
    ).fetchall()
    return {int(row["record_id"]) for row in rows}


def count_late_matching(conn: sqlite3.Connection, conditions: str, params: list[Any]) -> int:
    sql = (
        "SELECT COUNT(*) AS n FROM obs_record AS r "
        "JOIN arrival_batch AS b ON r.batch_no = b.batch_no "
        "WHERE b.phase = 'late'"
    )
    if conditions:
        sql += f" AND {conditions}"
    return int(conn.execute(sql, params).fetchone()["n"])


def insert_adjudication(
    conn: sqlite3.Connection,
    *,
    query_id: str,
    snapshot_batch_no: int,
    snapshot_phase: str,
    stage: str,
    decision: dict[str, Any],
    predicates: list[dict[str, Any]],
    coverage: dict[str, Any],
    costs: dict[str, Any],
    explain_plan: list[str] | None,
) -> int:
    cursor = conn.execute(
        "INSERT INTO adj_run "
        "(query_id, snapshot_batch_no, snapshot_phase, stage, chosen_path_id, path_kind, "
        " degenerate, guard_reason, fallback_reason, total_cost, predicates_json, "
        " coverage_json, costs_json, decision_json, explain_plan_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            query_id,
            snapshot_batch_no,
            snapshot_phase,
            stage,
            decision["chosen_path_id"],
            decision["path_kind"],
            1 if decision.get("degenerate_guard") else 0,
            decision.get("degenerate_reason"),
            decision.get("fallback_reason"),
            int(decision["seqscan_total_cost"]) if decision["chosen_path_id"] == "SEQSCAN"
            else int(
                next(
                    cost["total_cost"]
                    for cost in costs["indexes"]
                    if cost["path_id"] == decision["chosen_path_id"]
                )
            ),
            json.dumps(predicates, ensure_ascii=False),
            json.dumps(coverage, ensure_ascii=False),
            json.dumps(costs, ensure_ascii=False),
            json.dumps(decision, ensure_ascii=False),
            json.dumps(explain_plan or [], ensure_ascii=False),
        ),
    )
    return int(cursor.lastrowid)


def upsert_hit_snapshot(
    conn: sqlite3.Connection,
    *,
    query_id: str,
    snapshot_batch_no: int,
    path_id: str,
    rows: list[dict[str, Any]],
    ordered_keys: list[list[Any]],
) -> None:
    conn.execute(
        "INSERT INTO hit_snapshot "
        "(query_id, snapshot_batch_no, path_id, row_count, ordered_keys_json, rows_json) "
        "VALUES (?, ?, ?, ?, ?, ?) "
        "ON CONFLICT(query_id, snapshot_batch_no) DO UPDATE SET "
        "path_id=excluded.path_id, row_count=excluded.row_count, "
        "ordered_keys_json=excluded.ordered_keys_json, rows_json=excluded.rows_json",
        (
            query_id,
            snapshot_batch_no,
            path_id,
            len(rows),
            json.dumps(ordered_keys, ensure_ascii=False),
            json.dumps(rows, ensure_ascii=False, default=str),
        ),
    )


def insert_verification(
    conn: sqlite3.Connection,
    *,
    query_id: str,
    snapshot_batch_no: int,
    chosen_path_id: str,
    comparison: dict[str, Any],
) -> int:
    cursor = conn.execute(
        "INSERT INTO verification_run "
        "(query_id, snapshot_batch_no, chosen_path_id, matched, order_key_match, "
        " hit_count_chosen, hit_count_baseline, diff_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (
            query_id,
            snapshot_batch_no,
            chosen_path_id,
            1 if comparison["matched"] else 0,
            1 if comparison["order_key_match"] else 0,
            comparison["chosen_count"],
            comparison["baseline_count"],
            json.dumps(comparison, ensure_ascii=False),
        ),
    )
    return int(cursor.lastrowid)


def insert_reeval_compare(
    conn: sqlite3.Connection,
    *,
    query_id: str,
    snapshot_batch_no: int,
    affected: bool,
    added_late_records: int,
    before_path_id: str | None,
    after_path_id: str,
    path_changed: bool,
    consistent: bool,
    order_stable: bool | None,
    detail: dict[str, Any],
) -> int:
    cursor = conn.execute(
        "INSERT INTO reeval_compare "
        "(query_id, snapshot_batch_no, affected, added_late_records, before_path_id, "
        " after_path_id, path_changed, consistent, order_stable, detail_json) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            query_id,
            snapshot_batch_no,
            1 if affected else 0,
            added_late_records,
            before_path_id,
            after_path_id,
            1 if path_changed else 0,
            1 if consistent else 0,
            None if order_stable is None else (1 if order_stable else 0),
            json.dumps(detail, ensure_ascii=False),
        ),
    )
    return int(cursor.lastrowid)


def latest_adjudication(
    conn: sqlite3.Connection, query_id: str, snapshot_batch_no: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM adj_run WHERE query_id=? AND snapshot_batch_no=? "
        "ORDER BY run_id DESC LIMIT 1",
        (query_id, snapshot_batch_no),
    ).fetchone()


def get_hit_snapshot(
    conn: sqlite3.Connection, query_id: str, snapshot_batch_no: int
) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM hit_snapshot WHERE query_id=? AND snapshot_batch_no=?",
        (query_id, snapshot_batch_no),
    ).fetchone()


def fetch_history(
    conn: sqlite3.Connection,
    query_id: str | None = None,
    batch_no: int | None = None,
    limit: int = 500,
) -> list[sqlite3.Row]:
    sql = "SELECT run_id, query_id, snapshot_batch_no, snapshot_phase, stage, " \
          "chosen_path_id, path_kind, degenerate, guard_reason, fallback_reason, " \
          "total_cost, created_at FROM adj_run WHERE 1=1"
    params: list[Any] = []
    if query_id:
        sql += " AND query_id=?"
        params.append(query_id)
    if batch_no is not None:
        sql += " AND snapshot_batch_no=?"
        params.append(batch_no)
    sql += " ORDER BY query_id, snapshot_batch_no, run_id LIMIT ?"
    params.append(limit)
    return list(conn.execute(sql, params).fetchall())


def all_verification_rows(conn: sqlite3.Connection, snapshot_batch_no: int) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM verification_run WHERE snapshot_batch_no=? ORDER BY verify_id",
            (snapshot_batch_no,),
        ).fetchall()
    )
