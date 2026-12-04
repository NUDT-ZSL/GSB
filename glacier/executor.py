"""按裁决路径执行查询，并按 (obs_time, record_id) 稳定排序。"""

from __future__ import annotations

import sqlite3
import time
from typing import Any

from .config import PROJECTION_COLUMNS, quote_ident
from .predicates import Predicate, where_clause
from .adjudicator import SEQSCAN_ID


def build_execution_sql(predicates: list[Predicate], path_id: str) -> tuple[str, list[Any]]:
    conditions, params = where_clause(predicates)
    if path_id == SEQSCAN_ID:
        # NOT INDEXED 强制顺序扫描，作为独立基准与回退路径。
        table_ref = "obs_record NOT INDEXED"
    else:
        table_ref = f"obs_record INDEXED BY {quote_ident(path_id)}"
    where_sql = f" WHERE {conditions}" if conditions else ""
    columns = ", ".join(PROJECTION_COLUMNS)
    sql = f"SELECT {columns} FROM {table_ref}{where_sql}"
    return sql, params


def stable_ordered(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """显式按观测时段升序、记录主键升序排序；键唯一，排序结果确定且跨路径一致。"""
    return sorted(rows, key=lambda row: (row["obs_time"], int(row["record_id"])))


def ordered_keys(rows: list[dict[str, Any]]) -> list[list[Any]]:
    return [[row["obs_time"], int(row["record_id"])] for row in rows]


def execute_path(
    conn: sqlite3.Connection,
    predicates: list[Predicate],
    path_id: str,
) -> dict[str, Any]:
    sql, params = build_execution_sql(predicates, path_id)
    started = time.perf_counter()
    cursor = conn.execute(sql, params)
    raw_rows = [dict(row) for row in cursor.fetchall()]
    elapsed_ms = round((time.perf_counter() - started) * 1000.0, 3)

    explain_rows = conn.execute("EXPLAIN QUERY PLAN " + sql, params).fetchall()
    explain_plan = [str(row["detail"]) for row in explain_rows]

    ordered_rows = stable_ordered(raw_rows)
    return {
        "path_id": path_id,
        "sql": sql,
        "params": params,
        "rows": ordered_rows,
        "keys": ordered_keys(ordered_rows),
        "explain_plan": explain_plan,
        "elapsed_ms": elapsed_ms,
    }
