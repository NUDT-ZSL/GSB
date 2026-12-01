"""SQLite 连接与全表流式读取辅助。"""

from __future__ import annotations

import sqlite3
from collections.abc import Iterator
from pathlib import Path

from .config import READING_COLUMNS


def connect(db_path: str | Path, *, read_only: bool = False) -> sqlite3.Connection:
    path = str(db_path)
    if read_only:
        # URI 只读打开，避免分析过程误写数据库
        conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    else:
        conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    return conn


def reading_rows(
    conn: sqlite3.Connection, fetch_batch: int = 4096
) -> Iterator[dict]:
    """以游标分批流式扫描读数表，逐行产出字典（不物化全表）。"""
    columns = ", ".join(READING_COLUMNS)
    cursor = conn.execute(f"SELECT {columns} FROM readings")
    while True:
        batch = cursor.fetchmany(fetch_batch)
        if not batch:
            break
        for row in batch:
            yield {column: row[column] for column in READING_COLUMNS}


def scalar(conn: sqlite3.Connection, sql: str, params: tuple = ()) -> int:
    return int(conn.execute(sql, params).fetchone()[0])


def table_names(conn: sqlite3.Connection) -> list[str]:
    rows = conn.execute(
        "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
    ).fetchall()
    return [row[0] for row in rows]


def check_database_readable(db_path: str | Path) -> dict:
    """确认数据库文件与关键表可读，返回基本计数。"""
    path = Path(db_path)
    if not path.exists():
        raise FileNotFoundError(f"SQLite 数据库不存在: {path}")
    conn = connect(path, read_only=True)
    try:
        tables = table_names(conn)
        if "readings" not in tables or "query_specs" not in tables:
            raise RuntimeError(f"数据库缺少 readings/query_specs 表: {tables}")
        reading_count = scalar(conn, "SELECT COUNT(*) FROM readings")
        query_count = scalar(conn, "SELECT COUNT(*) FROM query_specs")
        partitions = scalar(conn, "SELECT COUNT(*) FROM partition_registry")
        return {
            "db_path": str(path),
            "db_bytes": path.stat().st_size,
            "tables": tables,
            "reading_rows": reading_count,
            "query_rows": query_count,
            "partition_rows": partitions,
            "sqlite_version": sqlite3.sqlite_version,
        }
    finally:
        conn.close()
