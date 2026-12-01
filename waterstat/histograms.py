"""单列直方图：类别列精确频度、数值列按值/桶频度。"""

from __future__ import annotations

import sqlite3
from typing import Any

import numpy as np

from .config import COLUMN_BATCH, COLUMN_READING, READING_COLUMNS


def categorical_frequencies(conn: sqlite3.Connection, column: str) -> dict[str, int]:
    rows = conn.execute(
        f"SELECT {column} AS value, COUNT(*) AS c "
        f"FROM readings GROUP BY {column} ORDER BY value"
    ).fetchall()
    return {str(row["value"]): int(row["c"]) for row in rows}


def numeric_value_frequencies(conn: sqlite3.Connection, column: str) -> dict[int, int]:
    rows = conn.execute(
        f"SELECT {column} AS value, COUNT(*) AS c "
        f"FROM readings GROUP BY {column} ORDER BY value"
    ).fetchall()
    return {int(row["value"]): int(row["c"]) for row in rows}


def build_histograms(conn: sqlite3.Connection) -> dict[str, Any]:
    """构建全部五列的单列统计。

    - 类别列（household_code/meter_id/inspection_result）：确定性字典序频度；
    - batch_no：按月整数值的精确频度（等价于 12 个边界对齐桶）；
    - reading：10 个等宽桶边界与每桶行数。
    """
    n_rows = int(conn.execute("SELECT COUNT(*) FROM readings").fetchone()[0])
    result: dict[str, Any] = {"n_rows": n_rows, "categorical": {}, "numeric": {}}

    for column in READING_COLUMNS:
        if column == COLUMN_BATCH or column == COLUMN_READING:
            continue
        result["categorical"][column] = categorical_frequencies(conn, column)

    batch_freq = numeric_value_frequencies(conn, COLUMN_BATCH)
    result["numeric"][COLUMN_BATCH] = {
        "kind": "integer_month",
        "value_frequencies": {str(k): v for k, v in sorted(batch_freq.items())},
        "min": min(batch_freq),
        "max": max(batch_freq),
    }

    reading_freq = numeric_value_frequencies(conn, COLUMN_READING)
    values = list(reading_freq.keys())
    # reading 为浮点，按流式查询取全部值做等宽桶（规模可控）
    reading_values: list[float] = []
    for row in conn.execute(f"SELECT {COLUMN_READING} AS v FROM readings"):
        reading_values.append(float(row["v"]))
    lo, hi = min(reading_values), max(reading_values)
    bins = 10
    edges = [lo + (hi - lo) * j / bins for j in range(bins + 1)]
    edges[-1] = hi + 1e-9
    bucket_rows = [0] * bins
    for value in reading_values:
        idx = int(np.digitize(value, edges[1:-1]))
        idx = min(max(idx, 0), bins - 1)
        bucket_rows[idx] += 1
    result["numeric"][COLUMN_READING] = {
        "kind": "continuous_equi_width",
        "edges": [round(e, 4) for e in edges],
        "bucket_rows": bucket_rows,
        "min": round(lo, 2),
        "max": round(hi, 2),
    }
    return result


def categorical_selectivity(histograms: dict[str, Any], column: str, value: str) -> float:
    freq = histograms["categorical"].get(column, {})
    total = histograms["n_rows"]
    return freq.get(str(value), 0) / total if total else 0.0


def batch_range_selectivity(
    histograms: dict[str, Any], lo: int, hi: int
) -> tuple[float, int]:
    """单列 batch 范围选择率（按月精确频度求和），返回 (选择率, 行数)。"""
    batch_info = histograms["numeric"][COLUMN_BATCH]
    freq = {int(k): v for k, v in batch_info["value_frequencies"].items()}
    total = histograms["n_rows"]
    rows = sum(c for b, c in freq.items() if lo <= b <= hi)
    return (rows / total if total else 0.0), rows
