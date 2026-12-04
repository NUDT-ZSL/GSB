"""SQLite 账目层：原始记录、分区摘要、查询模板、逐查询裁剪账目与决策流水。

所有阶段产物都落在同一个本地数据库文件中：
- flow_records            生成器写入的跨省流动登记记录表（原始口径）
- province_dict           省份全称/简称/编码字典（分区描述表的省份口径）
- partition_registry      两级分区归属与统计摘要（分区键/行数/人数合计/年龄分布）
- partition_age_summary   分区 × 年龄段的人数与行数明细（手工推算依据）
- query_templates         持久化的查询模板绑定参数
- query_account           逐查询裁剪账目（标识/扫描行数/命中清单/回退次数/核对结论）
- query_partition_decisions 每个分区的命中或裁剪判定依据流水
- query_run_events        归一/裁剪/核对/提交阶段事件台账

账目以 query_id 为主键在单个事务内提交；进程中断时未提交的查询不会留下
completed 账目，续跑时自动重算，已 completed 的查询默认跳过，不重复计费。
"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

SCHEMA_VERSION = "1.0"


def now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE IF NOT EXISTS meta (
            key TEXT PRIMARY KEY,
            value TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS province_dict (
            code TEXT PRIMARY KEY,
            full_name TEXT NOT NULL,
            short_name TEXT NOT NULL,
            weight INTEGER NOT NULL
        );

        CREATE TABLE IF NOT EXISTS flow_records (
            id INTEGER PRIMARY KEY,
            province_code TEXT NOT NULL,
            province_name TEXT NOT NULL,
            stat_month INTEGER NOT NULL,
            age INTEGER NOT NULL,
            age_band TEXT NOT NULL,
            person_count INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_flow_records_part
            ON flow_records(province_code, stat_month);
        CREATE INDEX IF NOT EXISTS idx_flow_records_band
            ON flow_records(age_band);

        CREATE TABLE IF NOT EXISTS partition_registry (
            partition_id TEXT PRIMARY KEY,
            level1_province_code TEXT NOT NULL,
            level1_province_name TEXT NOT NULL,
            level2_stat_month INTEGER NOT NULL,
            partition_path TEXT NOT NULL,
            table_name TEXT NOT NULL UNIQUE,
            row_count INTEGER NOT NULL,
            person_total INTEGER NOT NULL,
            age_dist_json TEXT NOT NULL,
            built_at TEXT NOT NULL,
            UNIQUE (level1_province_code, level2_stat_month)
        );

        CREATE TABLE IF NOT EXISTS partition_age_summary (
            partition_id TEXT NOT NULL,
            age_band TEXT NOT NULL,
            band_order INTEGER NOT NULL,
            person_count INTEGER NOT NULL,
            row_count INTEGER NOT NULL,
            PRIMARY KEY (partition_id, age_band)
        );

        CREATE TABLE IF NOT EXISTS query_templates (
            query_id TEXT PRIMARY KEY,
            seq INTEGER NOT NULL,
            template_name TEXT NOT NULL,
            description TEXT,
            tags_json TEXT NOT NULL,
            raw_params_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS query_account (
            query_id TEXT PRIMARY KEY,
            seq INTEGER NOT NULL,
            template_name TEXT,
            raw_params_json TEXT NOT NULL,
            norm_params_json TEXT NOT NULL,
            norm_steps_json TEXT NOT NULL,
            predicate_expr TEXT NOT NULL,
            predicate_kind TEXT NOT NULL,
            fallback_code TEXT,
            fallback_reason TEXT,
            fallback_count INTEGER NOT NULL DEFAULT 0,
            hit_partitions_json TEXT NOT NULL,
            hit_partition_count INTEGER NOT NULL,
            scanned_rows INTEGER NOT NULL,
            baseline_scanned_rows INTEGER NOT NULL,
            pruned_people_total INTEGER NOT NULL,
            baseline_people_total INTEGER NOT NULL,
            pruned_age_json TEXT NOT NULL,
            baseline_age_json TEXT NOT NULL,
            matched_rows_pruned INTEGER NOT NULL,
            matched_rows_baseline INTEGER NOT NULL,
            check_verdict TEXT NOT NULL,
            mismatch_json TEXT,
            result_released INTEGER NOT NULL,
            run_status TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            finished_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS query_partition_decisions (
            query_id TEXT NOT NULL,
            partition_id TEXT NOT NULL,
            table_name TEXT NOT NULL,
            province_code TEXT NOT NULL,
            stat_month INTEGER NOT NULL,
            hit INTEGER NOT NULL,
            province_ok INTEGER NOT NULL,
            month_ok INTEGER NOT NULL,
            scan_rows INTEGER NOT NULL,
            decision_reason TEXT NOT NULL,
            PRIMARY KEY (query_id, partition_id)
        );
        CREATE INDEX IF NOT EXISTS idx_decisions_query
            ON query_partition_decisions(query_id, hit);

        CREATE TABLE IF NOT EXISTS query_run_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            query_id TEXT NOT NULL,
            phase TEXT NOT NULL,
            detail_json TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_events_query
            ON query_run_events(query_id, id);
        """
    )
    conn.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
        (SCHEMA_VERSION,),
    )
    conn.commit()


def replace_generated_data(
    conn: sqlite3.Connection,
    cfg: Any,
    records: list[dict[str, Any]],
    templates: list[dict[str, Any]],
) -> None:
    """重建生成阶段的原始记录、省份字典与模板表（确定性输入可重复执行）。"""
    with conn:
        conn.execute("DELETE FROM flow_records")
        conn.execute("DELETE FROM province_dict")
        conn.execute("DELETE FROM query_templates")
        conn.executemany(
            "INSERT INTO province_dict(code, full_name, short_name, weight) "
            "VALUES (?, ?, ?, ?)",
            [(p.code, p.name, p.short, p.weight) for p in cfg.provinces],
        )
        conn.executemany(
            "INSERT INTO flow_records "
            "(id, province_code, province_name, stat_month, age, age_band, person_count) "
            "VALUES (:id, :province_code, :province_name, :stat_month, :age, :age_band, :person_count)",
            records,
        )
        conn.executemany(
            "INSERT INTO query_templates "
            "(query_id, seq, template_name, description, tags_json, raw_params_json) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            [
                (
                    t["query_id"],
                    index + 1,
                    t["template_name"],
                    t.get("description", ""),
                    json.dumps(t.get("tags", []), ensure_ascii=False),
                    json.dumps(t["params"], ensure_ascii=False),
                )
                for index, t in enumerate(templates)
            ],
        )
        conn.execute(
            "INSERT OR REPLACE INTO meta(key, value) VALUES('generator_seed', ?)",
            (str(cfg.seed),),
        )


def load_templates(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT query_id, seq, template_name, description, tags_json, raw_params_json "
        "FROM query_templates ORDER BY seq"
    ).fetchall()
    templates: list[dict[str, Any]] = []
    for row in rows:
        templates.append(
            {
                "query_id": row["query_id"],
                "seq": row["seq"],
                "template_name": row["template_name"],
                "description": row["description"],
                "tags": json.loads(row["tags_json"]),
                "params": json.loads(row["raw_params_json"]),
            }
        )
    return templates


def finished_query_ids(conn: sqlite3.Connection) -> set[str]:
    rows = conn.execute(
        "SELECT query_id FROM query_account WHERE run_status = 'completed'"
    ).fetchall()
    return {row["query_id"] for row in rows}


def get_account(conn: sqlite3.Connection, query_id: str) -> sqlite3.Row | None:
    return conn.execute(
        "SELECT * FROM query_account WHERE query_id = ?", (query_id,)
    ).fetchone()


def list_accounts(conn: sqlite3.Connection, query_id: str | None = None) -> list[sqlite3.Row]:
    if query_id:
        rows = conn.execute(
            "SELECT * FROM query_account WHERE query_id = ? ORDER BY seq", (query_id,)
        ).fetchall()
    else:
        rows = conn.execute(
            "SELECT * FROM query_account ORDER BY seq"
        ).fetchall()
    return list(rows)


def list_decisions(conn: sqlite3.Connection, query_id: str) -> list[sqlite3.Row]:
    return list(
        conn.execute(
            "SELECT * FROM query_partition_decisions WHERE query_id = ? ORDER BY partition_id",
            (query_id,),
        ).fetchall()
    )


def add_event(
    conn: sqlite3.Connection, query_id: str, phase: str, detail: dict[str, Any] | None = None
) -> None:
    conn.execute(
        "INSERT INTO query_run_events(query_id, phase, detail_json, created_at) "
        "VALUES (?, ?, ?, ?)",
        (query_id, phase, json.dumps(detail or {}, ensure_ascii=False), now_text()),
    )


def persist_evaluation(conn: sqlite3.Connection, payload: dict[str, Any]) -> None:
    """在单个事务内写入账目、分区判定流水与提交事件。"""
    query_id = payload["query_id"]
    existing = get_account(conn, query_id)
    attempts = (existing["attempts"] if existing is not None else 0) + 1
    created_at = existing["created_at"] if existing is not None else now_text()
    finished_at = now_text()

    with conn:
        conn.execute(
            "DELETE FROM query_partition_decisions WHERE query_id = ?", (query_id,)
        )
        conn.execute(
            """
            INSERT INTO query_account (
                query_id, seq, template_name, raw_params_json, norm_params_json,
                norm_steps_json, predicate_expr, predicate_kind, fallback_code,
                fallback_reason, fallback_count, hit_partitions_json,
                hit_partition_count, scanned_rows, baseline_scanned_rows,
                pruned_people_total, baseline_people_total, pruned_age_json,
                baseline_age_json, matched_rows_pruned, matched_rows_baseline,
                check_verdict, mismatch_json, result_released, run_status,
                attempts, created_at, finished_at
            ) VALUES (
                :query_id, :seq, :template_name, :raw_params_json, :norm_params_json,
                :norm_steps_json, :predicate_expr, :predicate_kind, :fallback_code,
                :fallback_reason, :fallback_count, :hit_partitions_json,
                :hit_partition_count, :scanned_rows, :baseline_scanned_rows,
                :pruned_people_total, :baseline_people_total, :pruned_age_json,
                :baseline_age_json, :matched_rows_pruned, :matched_rows_baseline,
                :check_verdict, :mismatch_json, :result_released, :run_status,
                :attempts, :created_at, :finished_at
            )
            ON CONFLICT(query_id) DO UPDATE SET
                seq=excluded.seq, template_name=excluded.template_name,
                raw_params_json=excluded.raw_params_json,
                norm_params_json=excluded.norm_params_json,
                norm_steps_json=excluded.norm_steps_json,
                predicate_expr=excluded.predicate_expr,
                predicate_kind=excluded.predicate_kind,
                fallback_code=excluded.fallback_code,
                fallback_reason=excluded.fallback_reason,
                fallback_count=excluded.fallback_count,
                hit_partitions_json=excluded.hit_partitions_json,
                hit_partition_count=excluded.hit_partition_count,
                scanned_rows=excluded.scanned_rows,
                baseline_scanned_rows=excluded.baseline_scanned_rows,
                pruned_people_total=excluded.pruned_people_total,
                baseline_people_total=excluded.baseline_people_total,
                pruned_age_json=excluded.pruned_age_json,
                baseline_age_json=excluded.baseline_age_json,
                matched_rows_pruned=excluded.matched_rows_pruned,
                matched_rows_baseline=excluded.matched_rows_baseline,
                check_verdict=excluded.check_verdict,
                mismatch_json=excluded.mismatch_json,
                result_released=excluded.result_released,
                run_status=excluded.run_status,
                attempts=excluded.attempts,
                finished_at=excluded.finished_at
            """,
            {
                "query_id": query_id,
                "seq": payload["seq"],
                "template_name": payload.get("template_name"),
                "raw_params_json": json.dumps(payload["raw_params"], ensure_ascii=False),
                "norm_params_json": json.dumps(payload["norm_snapshot"], ensure_ascii=False),
                "norm_steps_json": json.dumps(payload["norm_steps"], ensure_ascii=False),
                "predicate_expr": payload["predicate_expr"],
                "predicate_kind": payload["predicate_kind"],
                "fallback_code": payload.get("fallback_code"),
                "fallback_reason": "\n".join(payload["fallback_reasons"]) or None,
                "fallback_count": payload.get("fallback_count", 0),
                "hit_partitions_json": json.dumps(payload["hit_partitions"], ensure_ascii=False),
                "hit_partition_count": len(payload["hit_partitions"]),
                "scanned_rows": payload["scanned_rows"],
                "baseline_scanned_rows": payload["baseline_scanned_rows"],
                "pruned_people_total": payload["pruned_people_total"],
                "baseline_people_total": payload["baseline_people_total"],
                "pruned_age_json": json.dumps(payload["pruned_age"], ensure_ascii=False, sort_keys=True),
                "baseline_age_json": json.dumps(payload["baseline_age"], ensure_ascii=False, sort_keys=True),
                "matched_rows_pruned": payload["matched_rows_pruned"],
                "matched_rows_baseline": payload["matched_rows_baseline"],
                "check_verdict": payload["verdict"],
                "mismatch_json": json.dumps(payload.get("mismatches", []), ensure_ascii=False),
                "result_released": 1 if payload["verdict"] == "MATCH" else 0,
                "run_status": payload.get("run_status", "completed"),
                "attempts": attempts,
                "created_at": created_at,
                "finished_at": finished_at,
            },
        )
        conn.executemany(
            """
            INSERT INTO query_partition_decisions
            (query_id, partition_id, table_name, province_code, stat_month,
             hit, province_ok, month_ok, scan_rows, decision_reason)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    query_id,
                    d["partition_id"],
                    d["table_name"],
                    d["province_code"],
                    d["stat_month"],
                    1 if d["hit"] else 0,
                    1 if d["province_ok"] else 0,
                    1 if d["month_ok"] else 0,
                    d["scan_rows"],
                    d["reason"],
                )
                for d in payload["decisions"]
            ],
        )
        add_event(conn, query_id, "account_committed", {
            "verdict": payload["verdict"],
            "scanned_rows": payload["scanned_rows"],
            "hit_partition_count": len(payload["hit_partitions"]),
            "fallback_code": payload.get("fallback_code"),
            "attempts": attempts,
        })
