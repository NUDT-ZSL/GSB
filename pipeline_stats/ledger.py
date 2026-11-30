from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .util import dumps_json, quote_ident, utc_now


SUMMARY_TABLE = "stats_summary_versions"
LEDGER_TABLE = "stats_refresh_ledger"


def connect_database(database: str | Path, *, create: bool = False) -> sqlite3.Connection:
    path = Path(database)
    if not create and not path.exists():
        raise FileNotFoundError(str(path))
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path), timeout=30.0)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_store(connection: sqlite3.Connection) -> None:
    connection.executescript(
        f"""
        CREATE TABLE IF NOT EXISTS {SUMMARY_TABLE} (
            summary_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            table_name TEXT NOT NULL,
            version INTEGER NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('active', 'superseded', 'rejected')),
            table_rows INTEGER NOT NULL,
            changed_rows INTEGER,
            change_rate REAL,
            sample_rows INTEGER NOT NULL,
            sample_limit INTEGER NOT NULL,
            bucket_count INTEGER NOT NULL,
            low_cardinality_threshold INTEGER NOT NULL,
            trigger_reason TEXT NOT NULL,
            decision TEXT NOT NULL,
            stale_degree REAL,
            stale_threshold REAL,
            collected_columns_json TEXT NOT NULL,
            histograms_json TEXT NOT NULL,
            ndv_json TEXT NOT NULL,
            metadata_json TEXT NOT NULL,
            created_at TEXT NOT NULL,
            UNIQUE (table_name, version)
        );

        CREATE UNIQUE INDEX IF NOT EXISTS ux_{SUMMARY_TABLE}_active
            ON {SUMMARY_TABLE} (table_name)
            WHERE status = 'active';

        CREATE INDEX IF NOT EXISTS ix_{SUMMARY_TABLE}_table_version
            ON {SUMMARY_TABLE} (table_name, version);

        CREATE TABLE IF NOT EXISTS {LEDGER_TABLE} (
            ledger_id INTEGER PRIMARY KEY AUTOINCREMENT,
            run_id TEXT NOT NULL,
            table_name TEXT,
            version INTEGER,
            event TEXT NOT NULL,
            trigger_reason TEXT,
            decision TEXT,
            business_code TEXT,
            collected_columns_json TEXT,
            sample_rows INTEGER,
            stale_degree REAL,
            detail_json TEXT NOT NULL,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS ix_{LEDGER_TABLE}_table_version
            ON {LEDGER_TABLE} (table_name, version, ledger_id);
        """
    )
    connection.commit()


def next_version(connection: sqlite3.Connection, table_name: str) -> int:
    row = connection.execute(
        f"SELECT COALESCE(MAX(version), 0) AS max_version FROM {SUMMARY_TABLE} WHERE table_name = ?",
        (table_name,),
    ).fetchone()
    return int(row["max_version"]) + 1


def _summary_values(summary: dict[str, Any]) -> tuple[Any, ...]:
    return (
        summary["run_id"],
        summary["table_name"],
        int(summary["version"]),
        summary["status"],
        int(summary["table_rows"]),
        summary.get("changed_rows"),
        summary.get("change_rate"),
        int(summary.get("sample_rows", 0)),
        int(summary.get("sample_limit", 0)),
        int(summary.get("bucket_count", 0)),
        int(summary.get("low_cardinality_threshold", 0)),
        summary.get("trigger_reason", "UNKNOWN"),
        summary.get("decision", "UNKNOWN"),
        summary.get("stale_degree"),
        summary.get("stale_threshold"),
        dumps_json(summary.get("collected_columns", [])),
        dumps_json(summary.get("histograms", {})),
        dumps_json(summary.get("ndv", {})),
        dumps_json(summary.get("metadata", {})),
        summary.get("created_at") or utc_now(),
    )


def insert_summary(connection: sqlite3.Connection, summary: dict[str, Any]) -> int:
    status = summary.get("status", "active")
    if status not in {"active", "superseded", "rejected"}:
        raise ValueError(f"invalid summary status: {status}")

    values = _summary_values(summary)
    with connection:
        if status == "active":
            connection.execute(
                f"""
                UPDATE {SUMMARY_TABLE}
                SET status = 'superseded'
                WHERE table_name = ? AND status = 'active'
                """,
                (summary["table_name"],),
            )
        cursor = connection.execute(
            f"""
            INSERT INTO {SUMMARY_TABLE} (
                run_id, table_name, version, status, table_rows, changed_rows,
                change_rate, sample_rows, sample_limit, bucket_count,
                low_cardinality_threshold, trigger_reason, decision,
                stale_degree, stale_threshold, collected_columns_json,
                histograms_json, ndv_json, metadata_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            values,
        )
    return int(cursor.lastrowid)


def _decode_json(value: Any, fallback: Any) -> Any:
    if value is None:
        return fallback
    try:
        return json.loads(value)
    except (TypeError, json.JSONDecodeError):
        return fallback


def summary_from_row(row: sqlite3.Row) -> dict[str, Any]:
    summary = dict(row)
    summary["collected_columns"] = _decode_json(summary.pop("collected_columns_json", None), [])
    summary["histograms"] = _decode_json(summary.pop("histograms_json", None), {})
    summary["ndv"] = _decode_json(summary.pop("ndv_json", None), {})
    summary["metadata"] = _decode_json(summary.pop("metadata_json", None), {})
    return summary


def fetch_active_summary(connection: sqlite3.Connection, table_name: str) -> dict[str, Any] | None:
    row = connection.execute(
        f"""
        SELECT * FROM {SUMMARY_TABLE}
        WHERE table_name = ? AND status = 'active'
        ORDER BY version DESC
        LIMIT 1
        """,
        (table_name,),
    ).fetchone()
    return summary_from_row(row) if row else None


def fetch_summary(
    connection: sqlite3.Connection,
    table_name: str,
    version: int,
) -> dict[str, Any] | None:
    row = connection.execute(
        f"""
        SELECT * FROM {SUMMARY_TABLE}
        WHERE table_name = ? AND version = ?
        """,
        (table_name, version),
    ).fetchone()
    return summary_from_row(row) if row else None


def append_ledger(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    event: str,
    table_name: str | None = None,
    version: int | None = None,
    trigger_reason: str | None = None,
    decision: str | None = None,
    business_code: str | None = None,
    collected_columns: list[str] | tuple[str, ...] | None = None,
    sample_rows: int | None = None,
    stale_degree: float | None = None,
    detail: dict[str, Any] | None = None,
) -> int:
    created_at = utc_now()
    with connection:
        cursor = connection.execute(
            f"""
            INSERT INTO {LEDGER_TABLE} (
                run_id, table_name, version, event, trigger_reason, decision,
                business_code, collected_columns_json, sample_rows, stale_degree,
                detail_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                table_name,
                version,
                event,
                trigger_reason,
                decision,
                business_code,
                dumps_json(list(collected_columns)) if collected_columns is not None else None,
                sample_rows,
                stale_degree,
                dumps_json(detail or {}),
                created_at,
            ),
        )
    return int(cursor.lastrowid)


def ledger_from_row(row: sqlite3.Row) -> dict[str, Any]:
    record = dict(row)
    record["collected_columns"] = _decode_json(record.pop("collected_columns_json", None), [])
    record["detail"] = _decode_json(record.pop("detail_json", None), {})
    return record


def query_ledger(
    connection: sqlite3.Connection,
    *,
    table_name: str | None = None,
    version: int | None = None,
    limit: int = 1000,
) -> list[dict[str, Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    if table_name is not None:
        conditions.append("table_name = ?")
        params.append(table_name)
    if version is not None:
        conditions.append("version = ?")
        params.append(version)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    params.append(max(1, int(limit)))
    rows = connection.execute(
        f"""
        SELECT * FROM {LEDGER_TABLE}
        {where}
        ORDER BY ledger_id
        LIMIT ?
        """,
        params,
    ).fetchall()
    return [ledger_from_row(row) for row in rows]


def query_summary_versions(
    connection: sqlite3.Connection,
    *,
    table_name: str | None = None,
    version: int | None = None,
    include_payload: bool = False,
) -> list[dict[str, Any]]:
    conditions: list[str] = []
    params: list[Any] = []
    if table_name is not None:
        conditions.append("table_name = ?")
        params.append(table_name)
    if version is not None:
        conditions.append("version = ?")
        params.append(version)
    where = f"WHERE {' AND '.join(conditions)}" if conditions else ""
    rows = connection.execute(
        f"""
        SELECT * FROM {SUMMARY_TABLE}
        {where}
        ORDER BY table_name, version
        """,
        params,
    ).fetchall()
    summaries = [summary_from_row(row) for row in rows]
    if include_payload:
        return summaries
    metadata_keys = (
        "summary_id",
        "run_id",
        "table_name",
        "version",
        "status",
        "table_rows",
        "changed_rows",
        "change_rate",
        "sample_rows",
        "sample_limit",
        "bucket_count",
        "low_cardinality_threshold",
        "trigger_reason",
        "decision",
        "stale_degree",
        "stale_threshold",
        "collected_columns",
        "metadata",
        "created_at",
    )
    return [
        {key: summary.get(key) for key in metadata_keys if key in summary}
        for summary in summaries
    ]


def table_exists(connection: sqlite3.Connection, table_name: str) -> bool:
    row = connection.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?",
        (table_name,),
    ).fetchone()
    return row is not None


def table_columns(connection: sqlite3.Connection, table_name: str) -> list[str]:
    if not table_exists(connection, table_name):
        return []
    rows = connection.execute(
        f"PRAGMA table_info({quote_ident(table_name)})"
    ).fetchall()
    return [str(row["name"]) for row in rows]
