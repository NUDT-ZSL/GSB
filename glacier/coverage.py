"""候选复合索引的逐列前缀覆盖判定。

判定规则（保守、可解释，结果全部进入诊断 JSON）：
1. 从索引首列开始向左→右扫描；首列没有任何有效谓词时，该索引不能用于 seek
   （``leading_uncovered``），只能退化为全索引扫描。
2. 等值谓词可以继续扩展 seek 前缀；前缀匹配（``LIKE 'P%'``）/闭区间是范围边界：
   - 若前缀在当前数据分布中只命中一个 distinct 站点编码（分布计数），则折叠为等值，
     seek 前缀可继续向右扩展；
   - 否则该列成为 seek 前缀的范围终止列，其后的索引列即使有谓词也只能作为
     ``residual_index_filter``（在索引项上直接过滤，不扩展 seek 边界）。
3. 无 谓词的索引列会终止 seek 前缀；其后列同样按残余过滤处理。
4. 查询谓词列不在索引中时标记为 ``table_filter_columns``（命中后必须回表取值/过滤）；
   投影列中不在索引里的列标记为 ``missing_output_columns``（每条最终命中需要回表取数）；
   若投影列全部在索引中（record_id 作为 rowid 隐式包含），则为覆盖索引，回表页数为 0。
"""

from __future__ import annotations

import sqlite3
from typing import Any

from .config import PROJECTION_COLUMNS, IndexDecl
from .predicates import Predicate, predicates_by_column


def count_distinct_prefix_values(conn: sqlite3.Connection, prefix: str) -> int:
    row = conn.execute(
        "SELECT COUNT(DISTINCT station_code) AS n FROM obs_record "
        "WHERE station_code LIKE ?",
        (prefix + "%",),
    ).fetchone()
    return int(row["n"])


def _classify_column(
    position: int,
    predicate: Predicate,
    seek_open: bool,
    conn: sqlite3.Connection,
) -> tuple[str, bool, bool, dict[str, Any]]:
    """返回 (角色, 是否计入 seek 前缀, 是否关闭 seek 前缀, 附加明细)。"""
    if predicate.kind == "equality":
        if position == 1:
            return "leading_equality_seek", True, False, {}
        if seek_open:
            return "equality_seek", True, False, {}
        return "residual_index_filter", False, False, {}

    if predicate.kind == "prefix":
        distinct = count_distinct_prefix_values(conn, predicate.value or "")
        extra = {"prefix_distinct_values": distinct}
        if distinct == 1:
            role = (
                "leading_prefix_collapsed_equality"
                if position == 1
                else "prefix_collapsed_equality_seek"
            )
            extra["collapse_note"] = "前缀在当前分布中只命中一个站点编码，按等值 seek 处理"
            return role, True, False, extra
        if position == 1:
            extra["range_note"] = "首列前缀范围即 seek 边界，跨多个站点编码，后续列不能扩展 seek"
            return "leading_prefix_range", True, True, extra
        if seek_open:
            return "range_terminator_prefix", True, True, extra
        return "residual_index_filter", False, False, extra

    if predicate.kind == "closed_range":
        if position == 1:
            return "leading_range_terminator", True, True, {}
        if seek_open:
            return "range_terminator", True, True, {}
        return "residual_index_filter", False, False, {}

    raise ValueError(f"未知谓词类型：{predicate.kind!r}")


def analyze_index(
    decl: IndexDecl,
    predicates: list[Predicate],
    conn: sqlite3.Connection,
) -> dict[str, Any]:
    by_column = predicates_by_column(predicates)
    column_reports: list[dict[str, Any]] = []
    seek_columns: list[str] = []
    seek_open = True

    for position, column in enumerate(decl.columns, start=1):
        predicate = by_column.get(column)
        report: dict[str, Any] = {
            "position": position,
            "column": column,
            "predicate": predicate.to_dict() if predicate is not None else None,
        }
        if predicate is None:
            if position == 1:
                report.update(
                    seek_role="leading_uncovered",
                    seek_covered=False,
                    evaluated_on_index=False,
                    note="索引首列没有被任何有效谓词覆盖：无法形成 seek 前缀，该索引只能全索引扫描。",
                )
            else:
                report.update(
                    seek_role="unpredicated_column",
                    seek_covered=False,
                    evaluated_on_index=False,
                    note="该索引列没有查询谓词；seek 前缀在此终止，其后谓词只能做索引残余过滤。",
                )
            seek_open = False
        else:
            role, seek_covered, closes_seek, extra = _classify_column(
                position, predicate, seek_open, conn
            )
            report.update(
                seek_role=role,
                seek_covered=seek_covered,
                evaluated_on_index=True,
                note=predicate.description,
                **extra,
            )
            if seek_covered:
                seek_columns.append(column)
            if closes_seek:
                seek_open = False
        column_reports.append(report)

    leading_report = column_reports[0]
    leading_covered = bool(leading_report["seek_covered"])
    eligible = bool(seek_columns) and leading_covered

    active_columns = {predicate.column for predicate in predicates if predicate.active}
    index_column_set = set(decl.columns)
    missing_output_columns = [
        column
        for column in PROJECTION_COLUMNS
        if column != "record_id" and column not in index_column_set
    ]
    table_filter_columns = [column for column in active_columns if column not in index_column_set]
    residual_columns = [
        report["column"]
        for report in column_reports
        if report["seek_role"] == "residual_index_filter"
    ]

    return {
        "index_name": decl.name,
        "columns": list(decl.columns),
        "note": decl.note,
        "eligible_for_seek": eligible,
        "leading_column": decl.columns[0],
        "leading_covered": leading_covered,
        "seek_columns": seek_columns,
        "seek_prefix_length": len(seek_columns),
        "residual_index_columns": residual_columns,
        "index_predicate_columns": sorted(active_columns & index_column_set),
        "table_filter_columns": table_filter_columns,
        "missing_output_columns": missing_output_columns,
        "covering_for_projection": not missing_output_columns,
        "verdict_reason": (
            None
            if eligible
            else "leading_column_not_covered_by_predicate：首列前缀未被谓词覆盖，索引不可用于 seek"
        ),
        "column_reports": column_reports,
    }


def analyze_all_indexes(
    decls: list[IndexDecl],
    predicates: list[Predicate],
    conn: sqlite3.Connection,
) -> list[dict[str, Any]]:
    return [analyze_index(decl, predicates, conn) for decl in decls]
