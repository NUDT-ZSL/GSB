"""基于记录分布的访问路径代价估算。

所有计数都来自当前 SQLite 数据状态的真实分布统计（COUNT / AVG / MIN / MAX），
权重为模块级常量并随结果持久化，因此每份代价构成都可按 JSON 中的输入逐项复算。

代价单位（cost units）：
    total_cost = key_comparisons * W_KEY_CMP
               + index_page_reads * W_INDEX_PAGE
               + table_page_reads * page_weight
其中顺序扫描的表页是顺序 I/O（W_SEQ_TABLE_PAGE），索引回表是随机 I/O
（W_RANDOM_TABLE_PAGE）。``key_comparisons`` 包含树下降、索引键谓词比较、
回表后表上谓词比较与稳定排序比较；排序对所有路径命中集合相同，是公共项。
"""

from __future__ import annotations

import math
import sqlite3
from dataclasses import dataclass
from typing import Any

from .predicates import Predicate

PAGE_SIZE_FALLBACK = 4096
W_KEY_CMP = 1
W_INDEX_PAGE = 2
W_RANDOM_TABLE_PAGE = 12
W_SEQ_TABLE_PAGE = 3


@dataclass(frozen=True)
class DistributionStats:
    total_rows: int
    min_obs_time: str | None
    max_obs_time: str | None
    page_size: int
    avg_row_bytes: int
    rows_per_table_page: int
    table_pages: int
    avg_length: dict[str, float]


def collect_stats(conn: sqlite3.Connection) -> DistributionStats:
    row = conn.execute(
        "SELECT COUNT(*) AS n, MIN(obs_time) AS mn, MAX(obs_time) AS mx, "
        "AVG(LENGTH(station_code)) AS len_station, "
        "AVG(LENGTH(obs_time)) AS len_time, "
        "AVG(LENGTH(element)) AS len_element, "
        "AVG(LENGTH(CAST(reading AS TEXT))) AS len_reading, "
        "AVG(LENGTH(CAST(batch_no AS TEXT))) AS len_batch "
        "FROM obs_record"
    ).fetchone()
    page_size = int(conn.execute("PRAGMA page_size").fetchone()[0] or PAGE_SIZE_FALLBACK)
    avg_length = {
        "station_code": float(row["len_station"] or 12.0),
        "obs_time": float(row["len_time"] or 16.0),
        "element": float(row["len_element"] or 8.0),
        "reading": float(row["len_reading"] or 5.0),
        "batch_no": float(row["len_batch"] or 1.0),
        "record_id": 8.0,
    }
    # 记录宽度：主键 rowid(8) + 各列文本/数值的平均存储长度 + 单元格开销估算。
    avg_row_bytes = int(
        8
        + avg_length["station_code"]
        + avg_length["obs_time"]
        + avg_length["element"]
        + 8  # REAL reading 固定 8 字节
        + avg_length["batch_no"]
        + 6  # 行头/varint/指针等开销
    )
    rows_per_table_page = max(1, int((page_size - 128) // max(1, avg_row_bytes)))
    table_pages = max(1, math.ceil(int(row["n"]) / rows_per_table_page))
    return DistributionStats(
        total_rows=int(row["n"]),
        min_obs_time=row["mn"],
        max_obs_time=row["mx"],
        page_size=page_size,
        avg_row_bytes=avg_row_bytes,
        rows_per_table_page=rows_per_table_page,
        table_pages=table_pages,
        avg_length=avg_length,
    )


def _count_where(conn: sqlite3.Connection, predicates: list[Predicate]) -> int:
    active = [predicate for predicate in predicates if predicate.active]
    if not active:
        return int(conn.execute("SELECT COUNT(*) FROM obs_record").fetchone()[0])
    conditions = " AND ".join(predicate.sql for predicate in active)
    params = [param for predicate in active for param in predicate.params]
    return int(
        conn.execute(f"SELECT COUNT(*) AS n FROM obs_record WHERE {conditions}", params).fetchone()["n"]
    )


def count_matching_columns(
    conn: sqlite3.Connection, predicates: list[Predicate], columns: list[str]
) -> int:
    wanted = set(columns)
    subset = [
        predicate
        for predicate in predicates
        if predicate.active and predicate.column in wanted
    ]
    return _count_where(conn, subset)


def hit_count(conn: sqlite3.Connection, predicates: list[Predicate]) -> int:
    return _count_where(conn, predicates)


def sort_comparisons(hit_rows: int) -> int:
    if hit_rows <= 1:
        return 0
    return hit_rows * max(1, math.ceil(math.log2(hit_rows)))


def _weights() -> dict[str, int]:
    return {
        "key_cmp": W_KEY_CMP,
        "index_page": W_INDEX_PAGE,
        "random_table_page": W_RANDOM_TABLE_PAGE,
        "seq_table_page": W_SEQ_TABLE_PAGE,
    }


def seqscan_cost(predicates: list[Predicate], stats: DistributionStats, hit_rows: int) -> dict[str, Any]:
    """顺序扫描基准代价：逐行评估全部谓词 + 全表顺序页读取 + 公共排序。"""
    predicate_weight = sum(
        predicate.cmp_weight for predicate in predicates if predicate.active
    )
    predicate_comparisons = stats.total_rows * predicate_weight
    sort_cmp = sort_comparisons(hit_rows)
    key_comparisons = predicate_comparisons + sort_cmp
    table_page_reads = stats.table_pages
    page_units = table_page_reads * W_SEQ_TABLE_PAGE
    total_cost = key_comparisons * W_KEY_CMP + page_units
    return {
        "path_id": "SEQSCAN",
        "path_kind": "seqscan",
        "eligible": True,
        "seek_prefix_length": 0,
        "leading_column": None,
        "inputs": {
            "total_rows_N": stats.total_rows,
            "predicate_weight_sum": predicate_weight,
            "table_pages": stats.table_pages,
            "rows_per_table_page": stats.rows_per_table_page,
            "avg_row_bytes": stats.avg_row_bytes,
            "hit_rows_H": hit_rows,
        },
        "components": {
            "predicate_comparisons": predicate_comparisons,
            "sort_comparisons": sort_cmp,
            "key_comparisons": key_comparisons,
            "index_page_reads": 0,
            "table_page_reads": table_page_reads,
        },
        "page_weight_used": W_SEQ_TABLE_PAGE,
        "weights": _weights(),
        "total_cost": int(total_cost),
        "formula": (
            "total_cost = key_comparisons*1 + index_page_reads*2 "
            "+ table_page_reads*3(顺序扫描页权重)"
        ),
    }


def index_path_cost(
    decl_name: str,
    index_columns: list[str],
    coverage: dict[str, Any],
    predicates: list[Predicate],
    stats: DistributionStats,
    hit_rows: int,
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    """单条候选复合索引路径的代价构成。"""
    active = [predicate for predicate in predicates if predicate.active]
    by_column = {predicate.column: predicate for predicate in active}
    index_column_set = set(index_columns)

    # E：索引 seek 前缀跨度内的索引条目数（用分布 COUNT 精确估计）。
    seek_columns = coverage["seek_columns"]
    seek_predicates = [by_column[column] for column in seek_columns if column in by_column]
    scanned_entries_e = (
        _count_where(conn, seek_predicates) if seek_predicates else stats.total_rows
    )

    # 索引侧可评估的谓词（列在索引中，含 seek 与残余过滤）。
    index_predicates = [p for p in active if p.column in index_column_set]
    index_predicate_weight = sum(p.cmp_weight for p in index_predicates)
    index_predicate_comparisons = scanned_entries_e * index_predicate_weight

    # 索引页与 B-tree 高度估算。
    entry_bytes = 8 + 6 + sum(stats.avg_length.get(column, 8.0) for column in index_columns)
    entries_per_page = max(8, int(stats.page_size // max(1, entry_bytes)))
    index_height = max(1, math.ceil(math.log(max(2, stats.total_rows), entries_per_page)))
    index_page_reads = math.ceil(scanned_entries_e / entries_per_page) + index_height
    descent_comparisons = index_height

    # 回表行数 L 与表上谓词比较。
    table_only_predicates = [p for p in active if p.column not in index_column_set]
    index_side_survivors = count_matching_columns(conn, predicates, list(index_column_set))
    if table_only_predicates:
        # 索引只覆盖部分过滤列：每个索引侧幸存行都要回表评估缺失谓词。
        lookup_rows_l = index_side_survivors
        table_predicate_comparisons = lookup_rows_l * sum(
            p.cmp_weight for p in table_only_predicates
        )
    elif coverage["covering_for_projection"]:
        lookup_rows_l = 0
        table_predicate_comparisons = 0
    else:
        # 过滤谓词都在索引上，仅最终命中行需要回表取投影列。
        lookup_rows_l = hit_rows
        table_predicate_comparisons = 0

    if lookup_rows_l > 0:
        # 随机回表的不同表页期望数：P*(1-(1-1/P)^L) ≈ P*(1-exp(-L/P))。
        table_page_reads = math.ceil(
            stats.table_pages * (1.0 - math.exp(-lookup_rows_l / stats.table_pages))
        )
        table_page_units = table_page_reads * W_RANDOM_TABLE_PAGE
    else:
        table_page_reads = 0
        table_page_units = 0

    sort_cmp = sort_comparisons(hit_rows)
    key_comparisons = (
        descent_comparisons
        + index_predicate_comparisons
        + table_predicate_comparisons
        + sort_cmp
    )
    index_page_units = index_page_reads * W_INDEX_PAGE
    total_cost = (
        key_comparisons * W_KEY_CMP + index_page_units + table_page_units
    )

    return {
        "path_id": decl_name,
        "path_kind": "composite_index",
        "eligible": bool(coverage["eligible_for_seek"]),
        "seek_prefix_length": coverage["seek_prefix_length"],
        "leading_column": index_columns[0],
        "inputs": {
            "total_rows_N": stats.total_rows,
            "index_columns": list(index_columns),
            "seek_columns": list(seek_columns),
            "scanned_index_entries_E": scanned_entries_e,
            "index_predicate_weight": index_predicate_weight,
            "index_entry_bytes_est": round(entry_bytes, 1),
            "entries_per_index_page": entries_per_page,
            "index_height": index_height,
            "index_side_survivors": index_side_survivors,
            "lookup_rows_L": lookup_rows_l,
            "table_only_predicate_weight": sum(
                p.cmp_weight for p in table_only_predicates
            ),
            "hit_rows_H": hit_rows,
            "table_pages_P": stats.table_pages,
        },
        "components": {
            "descent_comparisons": descent_comparisons,
            "index_predicate_comparisons": index_predicate_comparisons,
            "table_predicate_comparisons": table_predicate_comparisons,
            "sort_comparisons": sort_cmp,
            "key_comparisons": int(key_comparisons),
            "index_page_reads": int(index_page_reads),
            "table_page_reads": int(table_page_reads),
        },
        "page_weight_used": W_RANDOM_TABLE_PAGE if lookup_rows_l > 0 else 0,
        "weights": _weights(),
        "total_cost": int(total_cost),
        "formula": (
            "total_cost = key_comparisons*1 + index_page_reads*2 "
            "+ table_page_reads*12(随机回表页权重，覆盖索引为 0)"
        ),
    }
