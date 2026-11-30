"""SQLite-backed join, aggregation and raw-row comparison."""

from __future__ import annotations

import json
import re
import sqlite3
from dataclasses import dataclass
from typing import Any, Iterable

from .errors import PlanError
from .plan import QueryPlan


_REF_PATTERN = re.compile(r"^(f|d)\.([A-Za-z_][A-Za-z0-9_]*)$")


@dataclass
class QueryOutput:
    summary: list[dict[str, Any]]
    error_detail: list[dict[str, Any]]
    raw_joined: list[dict[str, Any]]


class SqliteJoinRunner:
    """Materializes fact rows in an in-memory SQLite database and runs the plan."""

    def __init__(
        self,
        plan: QueryPlan,
        build_rows: list[dict[str, Any]],
        fact_table_info: dict[str, str],
    ):
        self.plan = plan
        self.build_rows = build_rows
        self.fact_table_info = fact_table_info
        self.build_table_info = plan.build_side.get("_table_info") or _table_info(
            plan.dim_db_path, str(plan.build_side["table"])
        )
        self._join_conditions = self._build_join_conditions()

    def execute(
        self, fact_rows: list[dict[str, Any]], *, include_raw: bool = True
    ) -> QueryOutput:
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        try:
            self._materialize(conn, fact_rows)
            summary = self._run_summary(conn)
            error_detail = self._run_error_detail(conn)
            raw = self._run_raw(conn) if include_raw else []
            return QueryOutput(
                summary=summary, error_detail=error_detail, raw_joined=raw
            )
        finally:
            conn.close()

    def _materialize(
        self, conn: sqlite3.Connection, fact_rows: list[dict[str, Any]]
    ) -> None:
        build_info = self.build_table_info
        _create_table(conn, "dim_build", build_info)
        build_columns = list(build_info)
        if build_columns:
            conn.executemany(
                f"INSERT INTO dim_build ({_columns_sql(build_columns)}) VALUES "
                f"({_placeholders(len(build_columns))})",
                [
                    tuple(row.get(column) for column in build_columns)
                    for row in self.build_rows
                ],
            )
        fact_info = dict(self.fact_table_info)
        fact_info["_partition_id"] = "TEXT"
        _create_table(conn, "fact_scan", fact_info)
        fact_columns = list(fact_info)
        if fact_columns:
            conn.executemany(
                f"INSERT INTO fact_scan ({_columns_sql(fact_columns)}) VALUES "
                f"({_placeholders(len(fact_columns))})",
                [
                    tuple(row.get(column) for column in fact_columns)
                    for row in fact_rows
                ],
            )

    def _build_join_conditions(self) -> str:
        conditions: list[str] = []
        build_columns = set(self.build_table_info)
        fact_columns = set(self.fact_table_info)
        for join in self.plan.joins:
            for key in join["keys"]:
                build_col = str(key["build_key"]["column"])
                probe_col = str(key["probe_key"]["column"])
                if build_col not in build_columns or probe_col not in fact_columns:
                    continue
                conditions.append(
                    f"d.{_q(build_col)} = f.{_q(probe_col)}"
                )
        if not conditions:
            # A plan-level key-column error is already recorded by the
            # opportunity audit.  Keep the rest of the query executable instead
            # of aborting all partitions with an SQLite missing-column error.
            return "1 = 0"
        return " AND ".join(conditions)

    def _run_summary(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        aggregate = self.plan.aggregate
        group_items = _named_refs(aggregate.get("group_by") or [])
        if not group_items:
            raise PlanError("aggregate.group_by 不能为空")
        group_exprs = [f"{ref} AS {_q(alias)}" for ref, alias in group_items]
        measure_exprs: list[str] = []
        for measure in aggregate.get("measures") or []:
            name = str(measure.get("name") or "")
            if not name:
                raise PlanError("aggregate.measures 缺少 name")
            func = str(measure.get("func") or "count").lower()
            column = measure.get("column")
            where = measure.get("where")
            if func == "count" and not column:
                expr = "COUNT(*)"
            elif func in {"count", "sum", "min", "max", "avg"} and column:
                expr = f"{func.upper()}({_check_ref(str(column))})"
            else:
                raise PlanError(f"不支持的聚合函数或缺少列: {func}")
            if where:
                expr = f"{expr} FILTER (WHERE {_predicate_sql(where)})"
            measure_exprs.append(f"{expr} AS {_q(name)}")
        select_list = ", ".join(group_exprs + measure_exprs)
        group_sql = ", ".join(ref for ref, _alias in group_items)
        order_sql = ""
        order_by = aggregate.get("order_by")
        if order_by:
            order_sql = " ORDER BY " + ", ".join(
                _check_ref(str(item)) for item in order_by
            )
        sql = (
            f"SELECT {select_list} FROM fact_scan f "
            f"JOIN dim_build d ON {self._join_conditions} "
            f"GROUP BY {group_sql}{order_sql}"
        )
        rows = conn.execute(sql).fetchall()
        return [dict(row) for row in rows]

    def _run_error_detail(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        detail = self.plan.error_detail
        if not detail:
            return []
        columns = _named_refs(detail.get("columns") or [])
        if not columns:
            raise PlanError("error_detail.columns 不能为空")
        select_list = ", ".join(f"{ref} AS {_q(alias)}" for ref, alias in columns)
        if detail.get("condition"):
            where_sql = " WHERE " + _any_predicate_sql(detail["condition"])
        else:
            where_sql = ""
        order_sql = ""
        if detail.get("order_by"):
            order_sql = " ORDER BY " + ", ".join(
                _check_ref(str(item)) for item in detail["order_by"]
            )
        sql = (
            f"SELECT {select_list} FROM fact_scan f "
            f"JOIN dim_build d ON {self._join_conditions}{where_sql}{order_sql}"
        )
        return [dict(row) for row in conn.execute(sql).fetchall()]

    def _run_raw(self, conn: sqlite3.Connection) -> list[dict[str, Any]]:
        sql = (
            "SELECT f._partition_id AS partition_id, f.txn_id AS txn_id, "
            "f.merchant_id AS merchant_id, f.batch_no AS batch_no, "
            "f.merchant_code AS merchant_code "
            f"FROM fact_scan f JOIN dim_build d ON {self._join_conditions}"
        )
        return [dict(row) for row in conn.execute(sql).fetchall()]


def compare_outputs(
    baseline: QueryOutput, filtered: QueryOutput
) -> tuple[bool, list[dict[str, Any]]]:
    checks: list[dict[str, Any]] = []
    summary_ok = _compare_records(
        baseline.summary,
        filtered.summary,
        check_type="SUMMARY",
        checks=checks,
    )
    detail_ok = _compare_records(
        baseline.error_detail,
        filtered.error_detail,
        check_type="ERROR_DETAIL",
        checks=checks,
    )
    raw_ok = _compare_raw(baseline.raw_joined, filtered.raw_joined, checks)
    status = summary_ok and detail_ok and raw_ok
    if not checks:
        checks.append(
            {
                "check_type": "ALL",
                "status": "PASS" if status else "MISMATCH",
                "partition_id": None,
                "key_value": None,
                "detail_json": json.dumps(
                    {
                        "summary_rows": len(baseline.summary),
                        "error_detail_rows": len(baseline.error_detail),
                        "raw_joined_rows": len(baseline.raw_joined),
                    },
                    ensure_ascii=False,
                    sort_keys=True,
                ),
            }
        )
    return status, checks


def _compare_records(
    expected: list[dict[str, Any]],
    actual: list[dict[str, Any]],
    *,
    check_type: str,
    checks: list[dict[str, Any]],
) -> bool:
    expected_by_key = {_stable_json(row): row for row in expected}
    actual_by_key = {_stable_json(row): row for row in actual}
    if expected_by_key == actual_by_key:
        return True
    for key, row in expected_by_key.items():
        if key not in actual_by_key:
            checks.append(
                {
                    "check_type": check_type,
                    "status": "MISMATCH",
                    "partition_id": None,
                    "key_value": str(row.get("merchant_id")),
                    "detail_json": json.dumps(
                        {
                            "missing": True,
                            "row": row,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
    for key, row in actual_by_key.items():
        if key not in expected_by_key:
            checks.append(
                {
                    "check_type": check_type,
                    "status": "MISMATCH",
                    "partition_id": None,
                    "key_value": str(row.get("merchant_id")),
                    "detail_json": json.dumps(
                        {
                            "unexpected": True,
                            "row": row,
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
    return False


def _compare_raw(
    expected: list[dict[str, Any]],
    actual: list[dict[str, Any]],
    checks: list[dict[str, Any]],
) -> bool:
    expected_by_id = {(row["partition_id"], row["txn_id"]): row for row in expected}
    actual_by_id = {(row["partition_id"], row["txn_id"]): row for row in actual}
    if expected_by_id == actual_by_id:
        return True
    for key, row in expected_by_id.items():
        if key not in actual_by_id:
            checks.append(
                {
                    "check_type": "RAW_ROWS",
                    "status": "MISMATCH",
                    "partition_id": key[0],
                    "key_value": f"txn_id={key[1]}",
                    "detail_json": json.dumps(
                        {
                            "missing_in_filtered": True,
                            "fact_key": {
                                "merchant_id": row.get("merchant_id"),
                                "merchant_code": row.get("merchant_code"),
                                "batch_no": row.get("batch_no"),
                            },
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
    for key, row in actual_by_id.items():
        if key not in expected_by_id:
            checks.append(
                {
                    "check_type": "RAW_ROWS",
                    "status": "MISMATCH",
                    "partition_id": key[0],
                    "key_value": f"txn_id={key[1]}",
                    "detail_json": json.dumps(
                        {
                            "unexpected_in_filtered": True,
                            "fact_key": {
                                "merchant_id": row.get("merchant_id"),
                                "merchant_code": row.get("merchant_code"),
                                "batch_no": row.get("batch_no"),
                            },
                        },
                        ensure_ascii=False,
                        sort_keys=True,
                    ),
                }
            )
    return False


def _stable_json(row: dict[str, Any]) -> str:
    return json.dumps(row, ensure_ascii=False, sort_keys=True, default=str)


def _named_refs(items: Iterable[Any]) -> list[tuple[str, str]]:
    result: list[tuple[str, str]] = []
    used: set[str] = set()
    for index, item in enumerate(items):
        if isinstance(item, dict):
            ref = _check_ref(str(item.get("expr") or item.get("ref") or ""))
            alias = str(item.get("name") or ref.split(".", 1)[1])
        else:
            ref = _check_ref(str(item))
            alias = ref.split(".", 1)[1]
        if alias in used:
            alias = f"{alias}_{index}"
        used.add(alias)
        result.append((ref, alias))
    return result


def _check_ref(ref: str) -> str:
    match = _REF_PATTERN.match(ref)
    if not match:
        raise PlanError(f"计划表达式必须使用 f.列 或 d.列: {ref}")
    alias, column = match.groups()
    return f"{alias}.{_q(column)}"


def _predicate_sql(predicate: Any) -> str:
    if not isinstance(predicate, dict):
        raise PlanError("过滤条件必须是对象")
    column = _check_ref(str(predicate.get("column") or ""))
    op = str(predicate.get("op") or "=").lower()
    value = predicate.get("value")
    if op == "is_null":
        return f"{column} IS NULL"
    if op == "is_not_null":
        return f"{column} IS NOT NULL"
    if op in {"=", "==", "eq"}:
        return f"{column} = {_sql_literal(value)}"
    if op in {"!=", "<>", "ne"}:
        return f"{column} <> {_sql_literal(value)}"
    if op in {">", ">=", "<", "<="}:
        return f"{column} {op} {_sql_literal(value)}"
    if op == "in":
        values = predicate.get("values") or []
        return f"{column} IN ({', '.join(_sql_literal(v) for v in values)})"
    if op == "not_in":
        values = predicate.get("values") or []
        return f"{column} NOT IN ({', '.join(_sql_literal(v) for v in values)})"
    raise PlanError(f"不支持的过滤条件操作: {op}")


def _any_predicate_sql(condition: Any) -> str:
    if isinstance(condition, list):
        return " AND ".join(f"({_predicate_sql(item)})" for item in condition)
    if isinstance(condition, dict) and "any" in condition:
        return " OR ".join(
            f"({_predicate_sql(item)})" for item in condition["any"]
        )
    return _predicate_sql(condition)


def _sql_literal(value: Any) -> str:
    if value is None:
        return "NULL"
    if isinstance(value, bool):
        return "1" if value else "0"
    if isinstance(value, (int, float)):
        return str(value)
    return "'" + str(value).replace("'", "''") + "'"


def _create_table(conn: sqlite3.Connection, name: str, info: dict[str, str]) -> None:
    columns = ", ".join(
        f"{_q(column)} {declared or 'TEXT'}" for column, declared in info.items()
    )
    conn.execute(f"CREATE TABLE {_q(name)} ({columns})")


def _table_info(path, table: str) -> dict[str, str]:
    conn = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    try:
        return {
            str(row[1]): str(row[2] or "TEXT")
            for row in conn.execute(f"PRAGMA table_info({_q(table)})")
        }
    finally:
        conn.close()


def _columns_sql(columns: list[str]) -> str:
    return ", ".join(_q(column) for column in columns)


def _placeholders(count: int) -> str:
    return ", ".join("?" for _ in range(count))


def _q(identifier: str) -> str:
    return '"' + str(identifier).replace('"', '""') + '"'
