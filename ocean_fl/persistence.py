"""阶段 7：SQLite 轮次进度 / 快照 / 参与清单 / 预算账目持久化与续算。

每轮处理完成后在单个事务内写入：
  * rounds            轮次状态与聚合摘要 + 完整快照 JSON
  * station_rounds    逐站点参与/估算/事件/裁决行（含向量 JSON）
  * budget_ledger     逐轮预算账目与对账残差
  * run_state         最近已结算轮次

续算时只读取已 settled 的轮次快照用于重建历史纳入比例并直接复用账目，
绝不重新处理、不重复计入其更新；未完成轮次（无快照）继续计算。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rounds (
    round_idx            INTEGER PRIMARY KEY,
    status               TEXT NOT NULL,
    settled_at           TEXT NOT NULL,
    seed                 INTEGER,
    scenario_hash        TEXT,
    budget_quota_bytes   INTEGER,
    allocated_bytes      INTEGER,
    actual_occupied_bytes INTEGER,
    participant_count    INTEGER,
    included_count       INTEGER,
    not_included_count   INTEGER,
    aggregate_empty      INTEGER NOT NULL DEFAULT 0,
    aggregate_reason     TEXT,
    final_vector_json    TEXT,
    snapshot_json        TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS station_rounds (
    round_idx                 INTEGER NOT NULL,
    station_id                TEXT NOT NULL,
    tier                      TEXT,
    candidate                 INTEGER NOT NULL,
    selected                  INTEGER NOT NULL,
    plan_order                INTEGER,
    assigned_start_s          REAL,
    assigned_end_s            REAL,
    plan_exclusion            TEXT,
    plan_exclusion_detail     TEXT,
    allocated_bytes           INTEGER NOT NULL DEFAULT 0,
    event_start_s             REAL,
    event_complete_s          REAL,
    event_size_bytes          INTEGER,
    lost                      INTEGER,
    payload_valid             INTEGER,
    sample_weight             INTEGER,
    disposition               TEXT,
    attribution               TEXT,
    included                  INTEGER NOT NULL,
    lateness_s                REAL,
    hist_inclusion_ratio      REAL,
    vector_json               TEXT,
    PRIMARY KEY (round_idx, station_id)
) WITHOUT ROWID;

CREATE TABLE IF NOT EXISTS budget_ledger (
    round_idx                INTEGER PRIMARY KEY,
    budget_quota_bytes       INTEGER NOT NULL,
    allocated_bytes          INTEGER NOT NULL,
    actual_occupied_bytes    INTEGER NOT NULL,
    difference_bytes         INTEGER NOT NULL,
    transport_loss_bytes     INTEGER NOT NULL,
    payload_missing_bytes    INTEGER NOT NULL,
    size_delta_bytes         INTEGER NOT NULL,
    unreconciled_bytes       INTEGER NOT NULL,
    conservation_ok          INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS run_state (
    id                    INTEGER PRIMARY KEY CHECK (id = 1),
    last_settled_round    INTEGER NOT NULL,
    total_settled_rounds  INTEGER NOT NULL,
    updated_at            TEXT NOT NULL
);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection, seed: int | None = None,
                scenario_hash: str | None = None, n_rounds: int | None = None) -> None:
    conn.executescript(SCHEMA_SQL)
    if seed is not None:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('seed', ?)", (str(seed),))
    if scenario_hash is not None:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('scenario_hash', ?)", (scenario_hash,))
    if n_rounds is not None:
        conn.execute("INSERT OR REPLACE INTO meta(key, value) VALUES('n_rounds', ?)", (str(n_rounds),))
    conn.commit()


def reset_database(db_path: str | Path) -> None:
    path = Path(db_path)
    if path.exists():
        path.unlink()


def save_round_record(conn: sqlite3.Connection, record: dict[str, Any]) -> None:
    round_idx = int(record["round_idx"])
    ledger = record["ledger"]
    final_agg = record.get("final_aggregate", {})
    snapshot = json.dumps(record, ensure_ascii=False, separators=(",", ":"), sort_keys=True)
    now = utc_now_iso()

    with conn:  # 单轮事务：快照 + 关系行 + 账目同时可见
        conn.execute(
            """
            INSERT INTO rounds(round_idx, status, settled_at, seed, scenario_hash,
                budget_quota_bytes, allocated_bytes, actual_occupied_bytes,
                participant_count, included_count, not_included_count,
                aggregate_empty, aggregate_reason, final_vector_json, snapshot_json)
            VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(round_idx) DO UPDATE SET
                status=excluded.status, settled_at=excluded.settled_at,
                budget_quota_bytes=excluded.budget_quota_bytes,
                allocated_bytes=excluded.allocated_bytes,
                actual_occupied_bytes=excluded.actual_occupied_bytes,
                participant_count=excluded.participant_count,
                included_count=excluded.included_count,
                not_included_count=excluded.not_included_count,
                aggregate_empty=excluded.aggregate_empty,
                aggregate_reason=excluded.aggregate_reason,
                final_vector_json=excluded.final_vector_json,
                snapshot_json=excluded.snapshot_json
            """,
            (
                round_idx, "settled", now,
                record.get("seed"), record.get("scenario_hash"),
                ledger["budget_quota_bytes"], ledger["allocated_bytes"],
                ledger["actual_occupied_bytes"],
                ledger["participant_count"], ledger["included_update_count"],
                ledger["not_included_count"],
                1 if final_agg.get("empty") else 0,
                final_agg.get("empty_reason"),
                json.dumps(final_agg.get("vector"), ensure_ascii=False)
                if final_agg.get("vector") is not None else None,
                snapshot,
            ),
        )

        conn.execute("DELETE FROM station_rounds WHERE round_idx = ?", (round_idx,))
        for row in record.get("rows", []):
            event = row.get("event") or {}
            ruling = row.get("ruling") or {}
            vector = row.get("vector")
            conn.execute(
                """
                INSERT INTO station_rounds(
                    round_idx, station_id, tier, candidate, selected, plan_order,
                    assigned_start_s, assigned_end_s, plan_exclusion,
                    plan_exclusion_detail, allocated_bytes, event_start_s,
                    event_complete_s, event_size_bytes, lost, payload_valid,
                    sample_weight, disposition, attribution, included,
                    lateness_s, hist_inclusion_ratio, vector_json)
                VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                """,
                (
                    round_idx, row["station_id"], row.get("tier"),
                    1 if row.get("candidate") else 0,
                    1 if row.get("selected") else 0,
                    row.get("plan_order"),
                    row.get("assigned_start_s"), row.get("assigned_end_s"),
                    row.get("plan_exclusion"), row.get("plan_exclusion_detail"),
                    int(row.get("allocated_bytes") or 0),
                    event.get("event_start_s"), event.get("event_complete_s"),
                    event.get("size_bytes"),
                    1 if event.get("lost") else 0,
                    1 if event.get("payload_valid") else 0,
                    event.get("sample_weight"),
                    row.get("disposition"), row.get("attribution"),
                    1 if row.get("included") else 0,
                    ruling.get("lateness_s"), ruling.get("hist_inclusion_ratio"),
                    json.dumps(vector, ensure_ascii=False) if vector is not None else None,
                ),
            )

        recon = ledger["budget_reconciliation"]
        conn.execute(
            """
            INSERT INTO budget_ledger(round_idx, budget_quota_bytes, allocated_bytes,
                actual_occupied_bytes, difference_bytes, transport_loss_bytes,
                payload_missing_bytes, size_delta_bytes, unreconciled_bytes,
                conservation_ok)
            VALUES(?,?,?,?,?,?,?,?,?,?)
            ON CONFLICT(round_idx) DO UPDATE SET
                budget_quota_bytes=excluded.budget_quota_bytes,
                allocated_bytes=excluded.allocated_bytes,
                actual_occupied_bytes=excluded.actual_occupied_bytes,
                difference_bytes=excluded.difference_bytes,
                transport_loss_bytes=excluded.transport_loss_bytes,
                payload_missing_bytes=excluded.payload_missing_bytes,
                size_delta_bytes=excluded.size_delta_bytes,
                unreconciled_bytes=excluded.unreconciled_bytes,
                conservation_ok=excluded.conservation_ok
            """,
            (
                round_idx, ledger["budget_quota_bytes"], ledger["allocated_bytes"],
                ledger["actual_occupied_bytes"],
                recon["allocated_minus_actual_bytes"],
                recon["transport_loss_bytes"], recon["payload_missing_bytes"],
                recon["size_realization_delta_bytes"],
                recon["unreconciled_bytes"],
                1 if ledger["conservation_checks"]["conservation_ok"] else 0,
            ),
        )

        settled = load_settled_rounds(conn)
        conn.execute(
            """
            INSERT INTO run_state(id, last_settled_round, total_settled_rounds, updated_at)
            VALUES(1,?,?,?)
            ON CONFLICT(id) DO UPDATE SET
                last_settled_round=excluded.last_settled_round,
                total_settled_rounds=excluded.total_settled_rounds,
                updated_at=excluded.updated_at
            """,
            (max(settled), len(settled), now),
        )


def load_settled_rounds(conn: sqlite3.Connection) -> list[int]:
    rows = conn.execute(
        "SELECT round_idx FROM rounds WHERE status='settled' ORDER BY round_idx"
    ).fetchall()
    return [int(r["round_idx"]) for r in rows]


def load_round_record(conn: sqlite3.Connection, round_idx: int) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT snapshot_json FROM rounds WHERE round_idx=?", (round_idx,)
    ).fetchone()
    return json.loads(row["snapshot_json"]) if row else None


def load_all_records(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rounds = load_settled_rounds(conn)
    records = []
    for round_idx in rounds:
        record = load_round_record(conn, round_idx)
        if record is not None:
            records.append(record)
    return records


def table_counts(conn: sqlite3.Connection) -> dict[str, int]:
    return {
        "rounds": conn.execute("SELECT COUNT(*) c FROM rounds").fetchone()["c"],
        "station_rounds": conn.execute("SELECT COUNT(*) c FROM station_rounds").fetchone()["c"],
        "budget_ledger": conn.execute("SELECT COUNT(*) c FROM budget_ledger").fetchone()["c"],
    }
