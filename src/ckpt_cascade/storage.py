"""SQLite 持久化：逐级选择率账目、逐批序列、计数证据、调度重试记录与回看查询。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    job_id TEXT NOT NULL,
    seed INTEGER,
    config_sha256 TEXT,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    report_json TEXT
);
CREATE TABLE IF NOT EXISTS schema_field_map (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    train_id TEXT,
    stage TEXT,
    schema_version TEXT NOT NULL,
    canonical_field TEXT NOT NULL,
    source_version TEXT NOT NULL,
    raw_name TEXT NOT NULL,
    raw_dtype TEXT
);
CREATE TABLE IF NOT EXISTS schema_diff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    canonical_field TEXT NOT NULL,
    v1_raw_name TEXT, v1_dtype TEXT, v1_encoding TEXT, v1_null_expr TEXT,
    v2_raw_name TEXT, v2_dtype TEXT, v2_encoding TEXT, v2_null_expr TEXT,
    v3_raw_name TEXT, v3_dtype TEXT, v3_encoding TEXT, v3_null_expr TEXT
);
CREATE TABLE IF NOT EXISTS level_account (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    level_order INTEGER NOT NULL,
    level_id TEXT NOT NULL,
    level_label TEXT,
    estimated_selectivity REAL,
    ref_rows INTEGER,
    matched_rows INTEGER,
    rows_in INTEGER,
    tri_true INTEGER,
    tri_false INTEGER,
    tri_unknown INTEGER,
    survivors INTEGER,
    selectivity_after REAL,
    contraction INTEGER,
    vector_bytes INTEGER,
    bitmap_hex TEXT,
    bf_rows_in INTEGER,
    bf_survivors INTEGER,
    bf_removed INTEGER,
    removed_row_ids_json TEXT
);
CREATE TABLE IF NOT EXISTS batch_sequence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    sweep_batch_size INTEGER NOT NULL,
    batch_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    seq_in_block INTEGER NOT NULL,
    row_start INTEGER NOT NULL,
    row_end INTEGER NOT NULL,
    n_rows INTEGER NOT NULL,
    status TEXT NOT NULL,
    selected_count INTEGER NOT NULL,
    selection_sequence TEXT,
    bitmap_hex TEXT,
    selected_row_ids_json TEXT,
    per_level_json TEXT,
    UNIQUE(run_id, sweep_batch_size, batch_id)
);
CREATE TABLE IF NOT EXISTS count_evidence (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    anomaly_count INTEGER NOT NULL,
    expected_count INTEGER,
    reference_count INTEGER,
    vector_count INTEGER,
    oracle_match INTEGER,
    reference_match INTEGER,
    evidence_json TEXT,
    UNIQUE(run_id, train_id, stage)
);
CREATE TABLE IF NOT EXISTS row_path (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    block_id TEXT NOT NULL,
    train_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    row_id INTEGER NOT NULL,
    source_code INTEGER,
    is_backfill INTEGER,
    source_conflict INTEGER,
    expected_abnormal INTEGER,
    selected INTEGER NOT NULL,
    anomaly_kind TEXT,
    fail_level_id TEXT,
    path_json TEXT,
    UNIQUE(run_id, block_id, row_id)
);
CREATE TABLE IF NOT EXISTS comparison_diff (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    scope TEXT NOT NULL,
    train_id TEXT,
    stage TEXT,
    batch_id TEXT,
    level_id TEXT,
    detail_json TEXT
);
CREATE TABLE IF NOT EXISTS schedule_plan (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    partition_count INTEGER NOT NULL,
    plan_seq INTEGER NOT NULL,
    plan_json TEXT NOT NULL,
    UNIQUE(run_id, partition_count, plan_seq)
);
CREATE TABLE IF NOT EXISTS task_attempt (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    partition_count INTEGER NOT NULL,
    task_id TEXT NOT NULL,
    stage TEXT NOT NULL,
    partition INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    status TEXT NOT NULL,
    reason TEXT,
    seq INTEGER,
    covered_block_ids_json TEXT,
    range_label TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS retry_round (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    partition_count INTEGER NOT NULL,
    round INTEGER NOT NULL,
    retry_attempt INTEGER NOT NULL,
    task_ids_json TEXT,
    partitions_json TEXT,
    range_labels_json TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS shard_result (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    job_id TEXT NOT NULL,
    partition_count INTEGER NOT NULL,
    stage TEXT NOT NULL,
    partition INTEGER NOT NULL,
    block_ids_json TEXT,
    summary_json TEXT,
    status TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    UNIQUE(job_id, partition_count, stage, partition)
);
CREATE INDEX IF NOT EXISTS idx_level_lookup ON level_account(job_id, train_id, stage);
CREATE INDEX IF NOT EXISTS idx_batch_lookup ON batch_sequence(job_id, train_id, stage, sweep_batch_size);
CREATE INDEX IF NOT EXISTS idx_count_lookup ON count_evidence(job_id, train_id, stage);
CREATE INDEX IF NOT EXISTS idx_rowpath_lookup ON row_path(job_id, train_id, stage, selected);
CREATE INDEX IF NOT EXISTS idx_attempt_lookup ON task_attempt(job_id, partition_count, task_id);
CREATE INDEX IF NOT EXISTS idx_retry_lookup ON retry_round(job_id, partition_count);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def ensure_db_dir_writable(db_path: str | Path) -> Path:
    """确认 SQLite 数据库文件目录存在且可写，并实际打开连接验证。"""
    path = Path(db_path)
    directory = path.parent if str(path.parent) else Path(".")
    directory.mkdir(parents=True, exist_ok=True)
    probe = directory / ".gsb_write_probe"
    try:
        probe.write_text("ok", encoding="utf-8")
        probe.unlink()
    except OSError as exc:
        raise PermissionError(f"SQLite 数据库目录不可写: {directory}: {exc}") from exc
    connection = sqlite3.connect(path)
    try:
        connection.execute("SELECT 1").fetchone()
    finally:
        connection.close()
    return path


class Storage:
    def __init__(self, db_path: str | Path, *, create: bool = True):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.db_path))
        self.conn.row_factory = sqlite3.Row
        if create:
            self.conn.executescript(SCHEMA_SQL)
            self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, *exc: Any) -> None:
        self.close()

    def commit(self) -> None:
        self.conn.commit()

    def start_run(self, run_id: str, job_id: str, seed: int, config_sha: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO runs(run_id, job_id, seed, config_sha256, started_at, status) "
            "VALUES (?, ?, ?, ?, ?, 'running')",
            (run_id, job_id, seed, config_sha, utc_now()),
        )
        self.conn.commit()

    def finish_run(self, run_id: str, status: str, report: dict[str, Any]) -> None:
        self.conn.execute(
            "UPDATE runs SET finished_at=?, status=?, report_json=? WHERE run_id=?",
            (utc_now(), status, json.dumps(report, ensure_ascii=False), run_id),
        )
        self.conn.commit()

    def insert_schema_maps(self, run_id: str, job_id: str, provenance: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT INTO schema_field_map(run_id, job_id, block_id, train_id, stage, schema_version, "
            "canonical_field, source_version, raw_name, raw_dtype) VALUES (?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, job_id, row["block_id"], row["train_id"], row["stage"],
                    row["schema_version"], row["canonical_field"], row["source_version"],
                    row["raw_name"], row.get("raw_dtype"),
                )
                for row in provenance
            ],
        )
        self.conn.commit()

    def insert_schema_diff(self, run_id: str, diffs: list[dict[str, Any]]) -> None:
        for row in diffs:
            self.conn.execute(
                "INSERT INTO schema_diff(run_id, canonical_field, v1_raw_name, v1_dtype, v1_encoding, "
                "v1_null_expr, v2_raw_name, v2_dtype, v2_encoding, v2_null_expr, v3_raw_name, v3_dtype, "
                "v3_encoding, v3_null_expr) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    run_id, row["canonical_field"],
                    row.get("v1_raw_name"), row.get("v1_dtype"), row.get("v1_encoding"), row.get("v1_null_expr"),
                    row.get("v2_raw_name"), row.get("v2_dtype"), row.get("v2_encoding"), row.get("v2_null_expr"),
                    row.get("v3_raw_name"), row.get("v3_dtype"), row.get("v3_encoding"), row.get("v3_null_expr"),
                ),
            )
        self.conn.commit()

    def insert_level_accounts(self, run_id: str, job_id: str, accounts: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT INTO level_account(run_id, job_id, block_id, train_id, stage, level_order, level_id, "
            "level_label, estimated_selectivity, ref_rows, matched_rows, rows_in, tri_true, tri_false, "
            "tri_unknown, survivors, selectivity_after, contraction, vector_bytes, bitmap_hex, "
            "bf_rows_in, bf_survivors, bf_removed, removed_row_ids_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, job_id, account["block_id"], account["train_id"], account["stage"],
                    level["order"], level["level_id"], level["label"],
                    level.get("estimated_selectivity"), level.get("ref_rows"), level.get("matched_rows"),
                    level["rows_in"], level["tri_true"], level["tri_false"], level["tri_unknown"],
                    level["survivors_count"], level["selectivity_after"], level["contraction"],
                    level["vector_bytes"], level["bitmap_hex"],
                    level["bf_rows_in"], level["bf_survivors"], level["bf_removed"],
                    json.dumps(level["removed_row_ids"]),
                )
                for account in accounts
                for level in account["levels"]
            ],
        )
        self.conn.commit()

    def insert_batches(self, run_id: str, job_id: str, batches: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO batch_sequence(run_id, job_id, sweep_batch_size, batch_id, block_id, "
            "train_id, stage, seq_in_block, row_start, row_end, n_rows, status, selected_count, "
            "selection_sequence, bitmap_hex, selected_row_ids_json, per_level_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, job_id, batch["sweep_batch_size"], batch["batch_id"], batch["block_id"],
                    batch["train_id"], batch["stage"], batch["seq_in_block"],
                    batch["row_start"], batch["row_end"], batch["n_rows"], batch["status"],
                    batch["selected_count"], batch["selection_sequence"], batch["bitmap_hex"],
                    json.dumps(batch["selected_row_ids"]),
                    json.dumps(batch["per_level"], ensure_ascii=False),
                )
                for batch in batches
            ],
        )
        self.conn.commit()

    def insert_count_evidence(self, run_id: str, job_id: str, rows: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO count_evidence(run_id, job_id, train_id, stage, anomaly_count, "
            "expected_count, reference_count, vector_count, oracle_match, reference_match, evidence_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, job_id, row["train_id"], row["stage"], row["anomaly_count"],
                    row.get("expected_count"), row.get("reference_count"), row.get("vector_count"),
                    int(row.get("oracle_match", False)), int(row.get("reference_match", False)),
                    json.dumps(row["evidence"], ensure_ascii=False),
                )
                for row in rows
            ],
        )
        self.conn.commit()

    def insert_row_paths(self, run_id: str, job_id: str, paths: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT OR REPLACE INTO row_path(run_id, job_id, block_id, train_id, stage, row_id, source_code, "
            "is_backfill, source_conflict, expected_abnormal, selected, anomaly_kind, fail_level_id, path_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, job_id, path["block_id"], path["train_id"], path["stage"], path["row_id"],
                    path.get("source_code"), int(path.get("is_backfill", False)),
                    int(path.get("source_conflict", False)), path.get("expected_abnormal"),
                    int(path["selected"]), path.get("anomaly_kind"), path.get("fail_level_id"),
                    json.dumps(path.get("path", []), ensure_ascii=False),
                )
                for path in paths
            ],
        )
        self.conn.commit()

    def insert_comparison(self, run_id: str, job_id: str, diffs: list[dict[str, Any]]) -> None:
        self.conn.executemany(
            "INSERT INTO comparison_diff(run_id, job_id, scope, train_id, stage, batch_id, level_id, detail_json) "
            "VALUES (?,?,?,?,?,?,?,?)",
            [
                (
                    run_id, job_id, diff["scope"], diff.get("train_id"), diff.get("stage"),
                    diff.get("batch_id"), diff.get("level_id"), json.dumps(diff, ensure_ascii=False),
                )
                for diff in diffs
            ],
        )
        self.conn.commit()

    def record_plan(self, *, run_id: str, job_id: str, partition_count: int,
                    plan_seq: int, plan_dict: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO schedule_plan(run_id, job_id, partition_count, plan_seq, plan_json) "
            "VALUES (?,?,?,?,?)",
            (run_id, job_id, partition_count, plan_seq, json.dumps(plan_dict, ensure_ascii=False)),
        )
        self.conn.commit()

    def record_attempt(self, **kwargs: Any) -> None:
        self.conn.execute(
            "INSERT INTO task_attempt(run_id, job_id, partition_count, task_id, stage, partition, attempt, "
            "status, reason, seq, covered_block_ids_json, range_label, created_at) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (
                kwargs["run_id"], kwargs["job_id"], kwargs["partition_count"], kwargs["task_id"],
                kwargs["stage"], kwargs["partition"], kwargs["attempt"], kwargs["status"],
                kwargs.get("reason"), kwargs.get("seq"),
                json.dumps(kwargs.get("covered_block_ids", []), ensure_ascii=False),
                kwargs.get("range_label"), utc_now(),
            ),
        )
        self.conn.commit()

    def record_retry_round(self, **kwargs: Any) -> None:
        self.conn.execute(
            "INSERT INTO retry_round(run_id, job_id, partition_count, round, retry_attempt, task_ids_json, "
            "partitions_json, range_labels_json, created_at) VALUES (?,?,?,?,?,?,?,?,?)",
            (
                kwargs["run_id"], kwargs["job_id"], kwargs["partition_count"], kwargs["round"],
                kwargs["retry_attempt"], json.dumps(kwargs["task_ids"], ensure_ascii=False),
                json.dumps(kwargs["partitions"]),
                json.dumps(kwargs["range_labels"], ensure_ascii=False), utc_now(),
            ),
        )
        self.conn.commit()

    def upsert_shard_result(self, **kwargs: Any) -> None:
        self.conn.execute(
            "INSERT INTO shard_result(run_id, job_id, partition_count, stage, partition, block_ids_json, "
            "summary_json, status, updated_at) VALUES (?,?,?,?,?,?,?,?,?) "
            "ON CONFLICT(job_id, partition_count, stage, partition) DO UPDATE SET "
            "run_id=excluded.run_id, block_ids_json=excluded.block_ids_json, "
            "summary_json=excluded.summary_json, status=excluded.status, updated_at=excluded.updated_at",
            (
                kwargs["run_id"], kwargs["job_id"], kwargs["partition_count"], kwargs["stage"],
                kwargs["partition"], json.dumps(kwargs.get("block_ids", []), ensure_ascii=False),
                json.dumps(kwargs.get("summary", {}), ensure_ascii=False), "success", utc_now(),
            ),
        )
        self.conn.commit()

    def load_successful_tasks(self, job_id: str, partition_count: int) -> set[str]:
        rows = self.conn.execute(
            "SELECT DISTINCT task_id FROM task_attempt WHERE job_id=? AND partition_count=? AND status='success'",
            (job_id, partition_count),
        ).fetchall()
        return {row["task_id"] for row in rows}

    def latest_run_id(self, job_id: str) -> str | None:
        row = self.conn.execute(
            "SELECT run_id FROM runs WHERE job_id=? ORDER BY rowid DESC LIMIT 1", (job_id,)
        ).fetchone()
        return row["run_id"] if row else None

    def query_counts(self, job_id: str, run_id: str | None = None, train_id: str | None = None,
                     stage: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        sql = "SELECT * FROM count_evidence WHERE run_id=?"
        params: list[Any] = [run_id]
        if train_id:
            sql += " AND train_id=?"
            params.append(train_id)
        if stage:
            sql += " AND stage=?"
            params.append(stage)
        sql += " ORDER BY train_id, stage"
        rows = self.conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["evidence"] = json.loads(item.pop("evidence_json") or "{}")
            result.append(item)
        return result

    def query_levels(self, job_id: str, train_id: str, stage: str,
                     run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        rows = self.conn.execute(
            "SELECT * FROM level_account WHERE run_id=? AND train_id=? AND stage=? "
            "ORDER BY block_id, level_order",
            (run_id, train_id, stage),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["removed_row_ids"] = json.loads(item.pop("removed_row_ids_json") or "[]")
            result.append(item)
        return result

    def query_batches(self, job_id: str, train_id: str | None = None, stage: str | None = None,
                      batch_size: int | None = None, run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        sql = "SELECT * FROM batch_sequence WHERE run_id=?"
        params: list[Any] = [run_id]
        if train_id:
            sql += " AND train_id=?"
            params.append(train_id)
        if stage:
            sql += " AND stage=?"
            params.append(stage)
        if batch_size is not None:
            sql += " AND sweep_batch_size=?"
            params.append(batch_size)
        sql += " ORDER BY sweep_batch_size, id"
        rows = self.conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["selected_row_ids"] = json.loads(item.pop("selected_row_ids_json") or "[]")
            item["per_level"] = json.loads(item.pop("per_level_json") or "[]")
            result.append(item)
        return result

    def query_retries(self, job_id: str, partition_count: int | None = None,
                      run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        sql = "SELECT * FROM retry_round WHERE run_id=?"
        params: list[Any] = [run_id]
        if partition_count is not None:
            sql += " AND partition_count=?"
            params.append(partition_count)
        sql += " ORDER BY partition_count, round"
        rows = self.conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["task_ids"] = json.loads(item.pop("task_ids_json") or "[]")
            item["partitions"] = json.loads(item.pop("partitions_json") or "[]")
            item["range_labels"] = json.loads(item.pop("range_labels_json") or "[]")
            result.append(item)
        return result

    def query_attempts(self, job_id: str, partition_count: int | None = None,
                       run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        sql = "SELECT * FROM task_attempt WHERE run_id=?"
        params: list[Any] = [run_id]
        if partition_count is not None:
            sql += " AND partition_count=?"
            params.append(partition_count)
        sql += " ORDER BY partition_count, seq, id"
        rows = self.conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["covered_block_ids"] = json.loads(item.pop("covered_block_ids_json") or "[]")
            result.append(item)
        return result

    def query_diffs(self, job_id: str, run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        rows = self.conn.execute(
            "SELECT * FROM comparison_diff WHERE run_id=? ORDER BY id", (run_id,)
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["detail"] = json.loads(item.pop("detail_json") or "{}")
            result.append(item)
        return result

    def query_row_paths(self, job_id: str, train_id: str, stage: str,
                        selected_only: bool = False, run_id: str | None = None) -> list[dict[str, Any]]:
        run_id = run_id or self.latest_run_id(job_id)
        if not run_id:
            return []
        sql = "SELECT * FROM row_path WHERE run_id=? AND train_id=? AND stage=?"
        params: list[Any] = [run_id, train_id, stage]
        if selected_only:
            sql += " AND selected=1"
        sql += " ORDER BY block_id, row_id"
        rows = self.conn.execute(sql, params).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["path"] = json.loads(item.pop("path_json") or "[]")
            result.append(item)
        return result
