from __future__ import annotations

import os
import sqlite3
from pathlib import Path
from typing import Any

from .common import OBJECT_TABLES, parse_logic_time, pick, read_json_records
from .common import normalize_key


SUBMISSION_COLUMNS = [
    "submission_id", "batch_no", "batch_seq", "batch_cohort", "event_time", "region_code",
    "practice_type", "level_code", "dimension_code", "answer_count",
    "practice_seconds", "score_value", "bonus_points", "legacy_channel",
    "difficulty_tier", "proficiency_level", "speaking_score", "new_metric",
]

QUEUE_COLUMNS = [
    "queue_id", "submission_id", "batch_no", "enqueued_at", "processed_at",
    "status", "worker_id", "item_count", "wait_seconds", "priority_level",
    "correspondence_ok",
]

DIMENSION_COLUMNS = [
    "dimension_id", "dimension_code", "dimension_name", "eval_category",
    "weight_value", "is_active", "updated_at", "difficulty_tier",
]

FIELD_ALIASES: dict[str, list[str]] = {
    "submission_id": ["提交记录ID", "提交标识", "提交号", "提交ID"],
    "batch_no": ["批号", "提交批号", "批次号"],
    "batch_seq": ["批号序号", "批次序号"],
    "batch_cohort": ["批次代际", "批次队列", "跨代批次分组"],
    "event_time": ["提交时刻", "提交逻辑时刻", "事件时刻", "受理时刻"],
    "region_code": ["区域编码", "地区", "区域"],
    "practice_type": ["练习类型", "题型", "练习类别"],
    "level_code": ["等级编码", "能力等级", "等级"],
    "dimension_code": ["维度编码", "评测维度编码"],
    "answer_count": ["答题数", "作答数", "答案数量"],
    "practice_seconds": ["练习时长秒", "练习时长", "时长秒数"],
    "score_value": ["得分", "分数", "评测分数"],
    "bonus_points": ["加分", "奖励分"],
    "legacy_channel": ["旧渠道", "历史渠道"],
    "difficulty_tier": ["难度档", "难度等级", "难度"],
    "proficiency_level": ["熟练度等级", "熟练度"],
    "speaking_score": ["口语得分", "口语分数"],
    "new_metric": ["新增指标"],
    "queue_id": ["队列条目ID", "队列ID", "队列号"],
    "enqueued_at": ["入队时刻", "入队逻辑时刻"],
    "processed_at": ["处理完成时刻", "完成时刻"],
    "status": ["队列状态", "处理状态"],
    "worker_id": ["处理节点", "工作节点", "Worker"],
    "item_count": ["条目数", "处理条目数"],
    "wait_seconds": ["等待秒数", "等待时长"],
    "priority_level": ["优先级", "优先等级"],
    "correspondence_ok": ["对应关系成立", "业务对应有效", "关联有效"],
    "dimension_id": ["维度ID", "维度标识"],
    "dimension_name": ["维度名称", "评测维度名称"],
    "eval_category": ["评测类别", "维度类别"],
    "weight_value": ["权重", "权重值"],
    "is_active": ["是否启用", "启用状态"],
    "updated_at": ["更新时刻", "更新逻辑时刻"],
}


def _coerce(value: Any, column: str) -> Any:
    if value is None:
        return None
    if column.endswith("_at") or column in {"batch_seq", "answer_count", "practice_seconds", "score_value", "bonus_points", "proficiency_level", "speaking_score", "new_metric", "item_count", "wait_seconds", "is_active", "correspondence_ok"}:
        if isinstance(value, bool):
            return int(value)
        if isinstance(value, (int, float)):
            return int(value) if column != "score_value" and column != "weight_value" else value
        text = str(value).strip()
        if column.endswith("_at"):
            return parse_logic_time(text)
        try:
            return int(float(text))
        except ValueError:
            return text
    if column == "weight_value":
        try:
            return float(value)
        except (TypeError, ValueError):
            return value
    return value


def _row_values(record: dict[str, Any], columns: list[str]) -> tuple[Any, ...]:
    values = []
    for column in columns:
        value = record.get(column)
        if value is None:
            for alias in FIELD_ALIASES.get(column, []):
                value = record.get(alias)
                if value is not None:
                    break
        if value is None:
            normalized_record = {normalize_key(key): item for key, item in record.items()}
            for key in [column, *FIELD_ALIASES.get(column, [])]:
                value = normalized_record.get(normalize_key(key))
                if value is not None:
                    break
        values.append(_coerce(value, column))
    return tuple(values)


def _create_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE submission_record (
            submission_id TEXT,
            batch_no TEXT,
            batch_seq INTEGER,
            batch_cohort TEXT,
            event_time INTEGER,
            region_code TEXT,
            practice_type TEXT,
            level_code TEXT,
            dimension_code TEXT,
            answer_count INTEGER,
            practice_seconds INTEGER,
            score_value INTEGER,
            bonus_points INTEGER,
            legacy_channel TEXT,
            difficulty_tier TEXT,
            proficiency_level INTEGER,
            speaking_score INTEGER,
            new_metric INTEGER
        );

        CREATE TABLE queue_entry (
            queue_id TEXT,
            submission_id TEXT,
            batch_no TEXT,
            enqueued_at INTEGER,
            processed_at INTEGER,
            status TEXT,
            worker_id TEXT,
            item_count INTEGER,
            wait_seconds INTEGER,
            priority_level TEXT,
            correspondence_ok INTEGER
        );

        CREATE TABLE dimension_record (
            dimension_id TEXT,
            dimension_code TEXT,
            dimension_name TEXT,
            eval_category TEXT,
            weight_value REAL,
            is_active INTEGER,
            updated_at INTEGER,
            difficulty_tier TEXT
        );

        CREATE TABLE audio_annotation (
            annotation_id TEXT,
            submission_id TEXT,
            label TEXT,
            created_at INTEGER
        );
        """
    )


def _load_table(conn: sqlite3.Connection, path: Path | None, table: str, columns: list[str]) -> int:
    if path is None or not Path(path).exists():
        return 0
    placeholders = ",".join("?" for _ in columns)
    insert_sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
    count = 0
    batch: list[tuple[Any, ...]] = []
    for record in read_json_records(path):
        batch.append(_row_values(record, columns))
        if len(batch) >= 5000:
            conn.executemany(insert_sql, batch)
            count += len(batch)
            batch.clear()
    if batch:
        conn.executemany(insert_sql, batch)
        count += len(batch)
    return count


def _create_indexes_and_views(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE INDEX idx_queue_submission_batch ON queue_entry(submission_id, batch_no);

        DROP VIEW IF EXISTS submission_fact;
        DROP TABLE IF EXISTS submission_fact;
        CREATE TABLE submission_fact AS
        SELECT
            s.submission_id,
            s.batch_no,
            s.batch_seq,
            s.batch_cohort,
            s.event_time,
            s.region_code,
            s.practice_type,
            s.level_code,
            s.dimension_code,
            s.answer_count,
            s.practice_seconds,
            s.score_value,
            s.bonus_points,
            s.legacy_channel,
            s.difficulty_tier,
            s.proficiency_level,
            s.speaking_score,
            s.new_metric,
            q.queue_id,
            q.worker_id AS queue_worker_id,
            q.item_count AS queue_item_count,
            q.wait_seconds AS queue_wait_seconds,
            q.processed_at AS queue_processed_at,
            q.status AS queue_status
        FROM submission_record AS s
        JOIN queue_entry AS q
          ON q.submission_id = s.submission_id
         AND q.batch_no = s.batch_no
        WHERE q.correspondence_ok = 1
          AND q.status = 'PROCESSED';

        CREATE INDEX idx_fact_region_time ON submission_fact(region_code, event_time);
        CREATE INDEX idx_fact_type_time ON submission_fact(practice_type, event_time);
        CREATE INDEX idx_fact_level_time ON submission_fact(level_code, event_time);
        CREATE INDEX idx_fact_dimension_time ON submission_fact(dimension_code, event_time);
        CREATE INDEX idx_fact_cohort_time ON submission_fact(batch_cohort, event_time);
        CREATE INDEX idx_fact_time ON submission_fact(event_time);
        CREATE INDEX idx_fact_difficulty ON submission_fact(difficulty_tier);

        CREATE INDEX idx_queue_time ON queue_entry(enqueued_at);
        CREATE INDEX idx_queue_status_time ON queue_entry(status, enqueued_at);
        CREATE INDEX idx_queue_worker_time ON queue_entry(worker_id, enqueued_at);
        CREATE INDEX idx_queue_priority ON queue_entry(priority_level);
        """
    )
    conn.execute("ANALYZE")


def build_database(inputs: dict[str, Path], db_path: str | Path) -> tuple[sqlite3.Connection, dict[str, int]]:
    db_file = Path(db_path)
    db_file.parent.mkdir(parents=True, exist_ok=True)
    for suffix in ("", "-wal", "-shm"):
        path = Path(str(db_file) + suffix)
        if path.exists():
            path.unlink()

    conn = sqlite3.connect(str(db_file), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=DELETE")
    conn.execute("PRAGMA synchronous=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")
    main_cache_kb = int(os.environ.get("ORAL_AUDIT_MAIN_CACHE_KB", "65536"))
    conn.execute(f"PRAGMA cache_size=-{main_cache_kb}")
    conn.execute("PRAGMA mmap_size=0")
    try:
        _create_schema(conn)
        conn.execute("BEGIN")
        counts = {
            "submissions": _load_table(conn, inputs.get("submissions"), "submission_record", SUBMISSION_COLUMNS),
            "queues": _load_table(conn, inputs.get("queues"), "queue_entry", QUEUE_COLUMNS),
            "dimensions": _load_table(conn, inputs.get("dimensions"), "dimension_record", DIMENSION_COLUMNS),
        }
        conn.commit()
        _create_indexes_and_views(conn)
    except Exception:
        conn.close()
        raise
    counts["valid_submission_pairs"] = conn.execute("SELECT COUNT(*) FROM submission_fact").fetchone()[0]
    return conn, counts


def constraint_violation_counts(conn: sqlite3.Connection, history: Any) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = {}
    for change_id, (obj, column, storage_key) in history.constraint_storage.items():
        table = OBJECT_TABLES.get(obj, obj)
        safe_column = str(storage_key).replace('"', "")
        count = conn.execute(f'SELECT COUNT(*) FROM "{table}" WHERE "{safe_column}" IS NULL').fetchone()[0]
        result[change_id] = {"violation_count": int(count), "object": obj, "column": column, "storage_key": safe_column}
    return result


def create_audit_tables(conn: sqlite3.Connection) -> None:
    conn.executescript(
        """
        CREATE TABLE decision_record (
            occurrence_id INTEGER PRIMARY KEY,
            query_id TEXT NOT NULL,
            line_number INTEGER,
            bound_generation_seq INTEGER,
            bound_generation_id TEXT,
            status TEXT NOT NULL,
            decision_category TEXT NOT NULL,
            blocking_change_id TEXT,
            basis_change_ids_json TEXT NOT NULL,
            signature TEXT NOT NULL,
            duplicate_conflict INTEGER NOT NULL DEFAULT 0,
            decision_json TEXT NOT NULL
        );

        CREATE INDEX idx_decision_query_id ON decision_record(query_id);
        CREATE INDEX idx_decision_blocking ON decision_record(blocking_change_id);
        CREATE INDEX idx_decision_status ON decision_record(status);

        CREATE TABLE impact_primary (
            change_id TEXT NOT NULL,
            occurrence_id INTEGER NOT NULL,
            query_id TEXT NOT NULL,
            PRIMARY KEY (change_id, occurrence_id)
        );
        CREATE INDEX idx_impact_primary_query ON impact_primary(query_id);

        CREATE TABLE impact_affected (
            change_id TEXT NOT NULL,
            occurrence_id INTEGER NOT NULL,
            query_id TEXT NOT NULL,
            relation TEXT NOT NULL,
            PRIMARY KEY (change_id, occurrence_id, relation)
        );
        CREATE INDEX idx_impact_affected_change ON impact_affected(change_id);
        CREATE INDEX idx_impact_affected_query ON impact_affected(query_id);
        """
    )
