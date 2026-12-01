"""列间相关系数矩阵。

方法选择（见 config.COLUMN_* 角色）：
- 两列均为数值列（batch_no 整数有序、reading 连续）：Pearson 相关系数（NumPy）。
- 两列均为类别编码列（household_code / meter_id / inspection_result）：Cramér's V，
   contingency 单元通过 SQL GROUP BY 流式拉取并增量累计卡方，不物化完整列联表，
  以限制高基数成对列（如 household_code × meter_id）的 Python 内存占用。
- 数值 × 类别混合对：
    * batch_no 本身是离散批次编码（12 个月），直接按其取值做 Cramér's V；
    * reading 为连续值，先做确定性等宽分箱再算 Cramér's V，并附相关比 eta 参考。
"""

from __future__ import annotations

import math
import sqlite3
from typing import Any

import numpy as np

from .config import (
    CATEGORICAL_COLUMNS,
    CorrelationConfig,
    NUMERIC_COLUMNS,
    READING_COLUMNS,
)
from .db import reading_rows


def pearson(x: np.ndarray, y: np.ndarray) -> float:
    """Pearson 相关系数；任一方差为 0 时返回 0。"""
    x = np.asarray(x, dtype=float)
    y = np.asarray(y, dtype=float)
    if x.size < 2:
        return 0.0
    xc = x - x.mean()
    yc = y - y.mean()
    denom = float(np.sqrt((xc * xc).sum() * (yc * yc).sum()))
    if denom == 0.0:
        return 0.0
    return float((xc * yc).sum() / denom)


def correlation_ratio_eta(categorical: list[Any], numeric: list[float]) -> float:
    """相关比 η（类别对数值的关联强度，[0,1]）。"""
    values = np.asarray(numeric, dtype=float)
    groups: dict[Any, list[float]] = {}
    for cat, val in zip(categorical, values):
        groups.setdefault(cat, []).append(float(val))
    if len(groups) < 2 or values.size < 2:
        return 0.0
    grand_mean = float(values.mean())
    ss_between = 0.0
    ss_total = float(((values - grand_mean) ** 2).sum())
    if ss_total == 0.0:
        return 0.0
    for vals in groups.values():
        arr = np.asarray(vals, dtype=float)
        ss_between += arr.size * (float(arr.mean()) - grand_mean) ** 2
    return float(math.sqrt(max(0.0, ss_between / ss_total)))


def _cramers_v_from_chi2(chi2: float, n: int, n_rows_levels: int, n_cols_levels: int) -> float:
    denom = n * max(1, min(n_rows_levels, n_cols_levels) - 1)
    if denom <= 0:
        return 0.0
    value = math.sqrt(max(0.0, chi2 / denom))
    return min(1.0, max(0.0, value))


def cramers_v_sql(
    conn: sqlite3.Connection,
    col_a: str,
    col_b: str,
    fetch_batch: int = 4096,
) -> dict[str, Any]:
    """对两列做 Cramér's V。

    两遍扫描：先取两列边际频度，再流式拉取成对 GROUP BY 单元，
    用边际期望增量累计卡方，Python 侧只保留边际字典与一个拉取批次。
    """
    marg_a = {
        row[0]: int(row[1])
        for row in conn.execute(
            f"SELECT {col_a}, COUNT(*) FROM readings GROUP BY {col_a}"
        ).fetchall()
    }
    marg_b = {
        row[0]: int(row[1])
        for row in conn.execute(
            f"SELECT {col_b}, COUNT(*) FROM readings GROUP BY {col_b}"
        ).fetchall()
    }
    n = sum(marg_a.values())
    chi2 = 0.0
    cell_count = 0
    cursor = conn.execute(
        f"SELECT {col_a} AS a, {col_b} AS b, COUNT(*) AS c "
        f"FROM readings GROUP BY {col_a}, {col_b}"
    )
    while True:
        batch = cursor.fetchmany(fetch_batch)
        if not batch:
            break
        for row in batch:
            observed = int(row["c"])
            expected = marg_a[row["a"]] * marg_b[row["b"]] / n
            if expected > 0.0:
                chi2 += (observed - expected) ** 2 / expected
            cell_count += 1
    value = _cramers_v_from_chi2(chi2, n, len(marg_a), len(marg_b))
    return {
        "value": value,
        "chi_square": chi2,
        "n": n,
        "distinct_a": len(marg_a),
        "distinct_b": len(marg_b),
        "contingency_cells": cell_count,
        "memory_note": "streaming GROUP BY cells; marginals only in Python memory",
    }


def _bin_equi_width(values: np.ndarray, bins: int) -> tuple[np.ndarray, list[float]]:
    lo = float(values.min())
    hi = float(values.max())
    if lo == hi:
        edges = [lo, hi + 1.0]
    else:
        edges = [lo + (hi - lo) * j / bins for j in range(bins + 1)]
        edges[-1] = hi + 1e-9
    indices = np.digitize(values, edges[1:-1])
    return indices, edges


def cramers_v_binned_reading(
    conn: sqlite3.Connection,
    categorical_col: str,
    numeric_col: str = "reading",
    bins: int = 10,
) -> dict[str, Any]:
    """连续数值列等宽分箱后与类别列计算 Cramér's V（数据规模小，直接流式收集）。"""
    cats: list[Any] = []
    nums: list[float] = []
    for row in reading_rows(conn, fetch_batch=4096):
        cats.append(row[categorical_col])
        nums.append(float(row[numeric_col]))
    num_arr = np.asarray(nums, dtype=float)
    bin_index, edges = _bin_equi_width(num_arr, bins)
    cat_levels = sorted(set(cats), key=lambda x: str(x))
    cat_rank = {c: i for i, c in enumerate(cat_levels)}
    bin_levels = sorted(set(int(b) for b in bin_index))
    marg_cat: dict[int, int] = {}
    marg_bin: dict[int, int] = {}
    cells: dict[tuple[int, int], int] = {}
    for cat, bi in zip(cats, bin_index):
        ci = cat_rank[cat]
        bi = int(bi)
        marg_cat[ci] = marg_cat.get(ci, 0) + 1
        marg_bin[bi] = marg_bin.get(bi, 0) + 1
        key = (ci, bi)
        cells[key] = cells.get(key, 0) + 1
    n = len(cats)
    chi2 = 0.0
    for (ci, bi), observed in cells.items():
        expected = marg_cat[ci] * marg_bin[bi] / n
        chi2 += (observed - expected) ** 2 / expected
    value = _cramers_v_from_chi2(chi2, n, len(marg_cat), len(marg_bin))
    eta = correlation_ratio_eta(cats, nums)
    return {
        "value": value,
        "eta": eta,
        "chi_square": chi2,
        "n": n,
        "distinct_categorical": len(marg_cat),
        "binned_levels": len(marg_bin),
        "bin_edges": [round(e, 4) for e in edges],
        "contingency_cells": len(cells),
    }


def _pair_measure(
    conn: sqlite3.Connection, col_a: str, col_b: str, cfg: CorrelationConfig
) -> dict[str, Any]:
    a_numeric = col_a in NUMERIC_COLUMNS
    b_numeric = col_b in NUMERIC_COLUMNS
    if a_numeric and b_numeric:
        rows = list(reading_rows(conn))
        x = np.asarray([r[col_a] for r in rows], dtype=float)
        y = np.asarray([r[col_b] for r in rows], dtype=float)
        return {
            "method": "pearson",
            "coefficient": pearson(x, y),
            "detail": {"n": int(x.size)},
        }
    if not a_numeric and not b_numeric:
        result = cramers_v_sql(conn, col_a, col_b, cfg.fetch_batch)
        return {
            "method": "cramers_v",
            "coefficient": result["value"],
            "detail": {k: v for k, v in result.items() if k != "value"},
        }
    # 混合类型：明确找出类别列与数值列
    if a_numeric and not b_numeric:
        cat_col, num_col = col_b, col_a
    else:  # not a_numeric and b_numeric
        cat_col, num_col = col_a, col_b
    if num_col == "batch_no":
        # 批次是离散有序编码，直接作为类别水平计算 Cramér's V
        result = cramers_v_sql(conn, cat_col, num_col, cfg.fetch_batch)
        return {
            "method": "cramers_v (batch as ordered code)",
            "coefficient": result["value"],
            "detail": {k: v for k, v in result.items() if k != "value"},
        }
    result = cramers_v_binned_reading(
        conn, cat_col, num_col, bins=cfg.reading_bins
    )
    return {
        "method": "cramers_v_binned + eta",
        "coefficient": result["value"],
        "eta": result["eta"],
        "detail": result,
    }


def compute_correlation(
    conn: sqlite3.Connection, cfg: CorrelationConfig | None = None
) -> dict[str, Any]:
    """计算完整相关矩阵、按绝对值排序的列对清单与强相关标记。"""
    cfg = cfg or CorrelationConfig()
    columns = list(READING_COLUMNS)
    size = len(columns)
    matrix: list[list[float]] = [[0.0] * size for _ in range(size)]
    methods: list[list[str]] = [[""] * size for _ in range(size)]
    pair_records: list[dict[str, Any]] = []

    for i, col_a in enumerate(columns):
        matrix[i][i] = 1.0
        methods[i][i] = "self"
        for j in range(i + 1, size):
            col_b = columns[j]
            measure = _pair_measure(conn, col_a, col_b, cfg)
            coef = float(measure["coefficient"])
            matrix[i][j] = round(coef, 6)
            matrix[j][i] = round(coef, 6)
            methods[i][j] = measure["method"]
            methods[j][i] = measure["method"]
            pair_records.append(
                {
                    "pair_id": f"{col_a}__{col_b}",
                    "column_a": col_a,
                    "column_b": col_b,
                    "kind_a": "numeric" if col_a in NUMERIC_COLUMNS else "categorical",
                    "kind_b": "numeric" if col_b in NUMERIC_COLUMNS else "categorical",
                    "method": measure["method"],
                    "coefficient": round(coef, 6),
                    "abs_coefficient": round(abs(coef), 6),
                    "strong": abs(coef) >= cfg.strong_threshold,
                    "threshold": cfg.strong_threshold,
                    "extra": {
                        k: v
                        for k, v in measure.items()
                        if k not in ("method", "coefficient")
                    },
                }
            )

    pair_records.sort(key=lambda p: (-p["abs_coefficient"], p["pair_id"]))
    strong_pairs = [
        {"pair_id": p["pair_id"], "column_a": p["column_a"], "column_b": p["column_b"],
         "coefficient": p["coefficient"], "method": p["method"]}
        for p in pair_records
        if p["strong"]
    ]
    return {
        "columns": columns,
        "column_kinds": {
            col: ("numeric" if col in NUMERIC_COLUMNS else "categorical")
            for col in columns
        },
        "strong_threshold": cfg.strong_threshold,
        "matrix": matrix,
        "matrix_methods": methods,
        "pairs_ranked": pair_records,
        "strong_pairs": strong_pairs,
        "method_policy": (
            "numeric-numeric -> Pearson; categorical-categorical -> Cramér's V "
            "(streaming contingency, bounded memory); mixed -> Cramér's V on discrete "
            "batch codes or equi-width binned reading, with correlation ratio eta"
        ),
    }


def strong_pair_ids(correlation: dict[str, Any]) -> list[str]:
    return [pair["pair_id"] for pair in correlation["strong_pairs"]]
