from __future__ import annotations

import hashlib
import math
import sqlite3
from pathlib import Path
from typing import Any, Mapping, Sequence

from .config import QuerySpec
from .util import dumps_json, quote_ident


class PlannerError(Exception):
    def __init__(self, code: str, message: str, **detail: Any) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.detail = detail

    def as_error(self) -> dict[str, Any]:
        error = {"code": self.code, "message": self.message}
        error.update(self.detail)
        return error


class QueryExecutionError(PlannerError):
    pass


def _safe_equal(left: Any, right: Any) -> bool:
    if left is None or right is None:
        return left is None and right is None
    if isinstance(left, (int, float)) and isinstance(right, (int, float)):
        return float(left) == float(right)
    return left == right


def _safe_compare(left: Any, right: Any) -> int | None:
    if left is None or right is None:
        return None
    try:
        if isinstance(left, (int, float)) and isinstance(right, (int, float)):
            left_value: Any = float(left)
            right_value: Any = float(right)
        else:
            left_value = str(left)
            right_value = str(right)
        if left_value < right_value:
            return -1
        if left_value > right_value:
            return 1
        return 0
    except (TypeError, ValueError):
        return None


def _bucket_contains(bucket: Mapping[str, Any], value: Any) -> bool:
    lower = bucket.get("lower")
    upper = bucket.get("upper")
    if value is None:
        return lower is None and upper is None
    lower_cmp = _safe_compare(value, lower)
    upper_cmp = _safe_compare(value, upper)
    return lower_cmp is not None and upper_cmp is not None and lower_cmp >= 0 and upper_cmp <= 0


def _range_fraction(
    bucket: Mapping[str, Any],
    low: Any,
    high: Any,
    *,
    low_inclusive: bool = True,
    high_inclusive: bool = True,
) -> float:
    lower = bucket.get("lower")
    upper = bucket.get("upper")
    if lower is None or upper is None:
        return 0.0

    lower_vs_high = _safe_compare(lower, high) if high is not None else -1
    upper_vs_low = _safe_compare(upper, low) if low is not None else 1
    if lower_vs_high is None or upper_vs_low is None:
        return 0.5

    if high is not None:
        if high_inclusive:
            if lower_vs_high > 0:
                return 0.0
        elif lower_vs_high >= 0:
            return 0.0
    if low is not None:
        if low_inclusive:
            if upper_vs_low < 0:
                return 0.0
        elif upper_vs_low <= 0:
            return 0.0

    lower_vs_low = _safe_compare(lower, low) if low is not None else 1
    upper_vs_high = _safe_compare(upper, high) if high is not None else -1
    if lower_vs_low is None or upper_vs_high is None:
        return 0.5

    fully_inside_low = low is None or lower_vs_low >= 0
    fully_inside_high = high is None or upper_vs_high <= 0
    if fully_inside_low and fully_inside_high:
        return 1.0

    if isinstance(lower, (int, float)) and isinstance(upper, (int, float)):
        width = float(upper) - float(lower)
        if width <= 0:
            return 0.5
        start = float(lower)
        end = float(upper)
        if low is not None:
            low_number = float(low)
            start = low_number if low_inclusive else low_number + math.ulp(max(abs(low_number), 1.0))
        if high is not None:
            high_number = float(high)
            end = high_number if high_inclusive else high_number - math.ulp(max(abs(high_number), 1.0))
        overlap = max(0.0, min(upper, end) - max(lower, start))
        return min(1.0, max(0.0, overlap / width))

    return 0.5


def _ndv_estimate(summary: Mapping[str, Any], column: str) -> int:
    ndv_entry = summary.get("ndv", {}).get(column, {})
    value = ndv_entry.get("estimate", ndv_entry.get("sample_distinct", 0))
    try:
        return max(0, int(round(float(value))))
    except (TypeError, ValueError):
        return 0


def _exact_value_fraction(
    summary: Mapping[str, Any],
    column: str,
    value: Any,
    sample_size: int,
) -> float | None:
    ndv_entry = summary.get("ndv", {}).get(column, {})
    if not ndv_entry.get("exact") or sample_size <= 0:
        return None
    frequencies = ndv_entry.get("value_frequencies")
    if not isinstance(frequencies, list):
        return None
    for frequency in frequencies:
        if _safe_equal(frequency.get("value"), value):
            try:
                return max(0.0, float(frequency.get("count", 0)) / sample_size)
            except (TypeError, ValueError):
                return None
    return 0.0


def estimate_predicate_selectivity(
    summary: Mapping[str, Any],
    predicate: Mapping[str, Any],
) -> dict[str, Any]:
    table_rows = max(1, int(summary.get("table_rows", 0)))
    column = str(predicate["column"])
    op = str(predicate.get("op", "eq")).lower()
    histogram = summary.get("histograms", {}).get(column)
    ndv = _ndv_estimate(summary, column)
    method = "ndv_fallback"
    selectivity = 1.0 / max(ndv, 1)

    if histogram and histogram.get("buckets"):
        sample_size = max(1, int(histogram.get("sample_size", 0)))
        if op in {"eq", "=", "=="}:
            value = predicate.get("value")
            exact_fraction = _exact_value_fraction(summary, column, value, sample_size)
            if exact_fraction is not None:
                selectivity = exact_fraction
                method = "exact_sample_frequency"
            else:
                matching_fraction = 0.0
                for bucket in histogram.get("buckets", []):
                    if _bucket_contains(bucket, value):
                        matching_fraction += float(bucket.get("count", 0)) / sample_size
                selectivity = matching_fraction
                method = "histogram_equality"
        elif op in {"in", "one_of"}:
            values = predicate.get("values", predicate.get("value", []))
            if not isinstance(values, (list, tuple)):
                values = [values]
            exact_fractions = [
                _exact_value_fraction(summary, column, value, sample_size)
                for value in values
            ]
            if all(fraction is not None for fraction in exact_fractions):
                selectivity = sum(float(fraction) for fraction in exact_fractions)
                method = "exact_sample_in_list"
            else:
                matching_fraction = 0.0
                for bucket in histogram.get("buckets", []):
                    if any(_bucket_contains(bucket, value) for value in values):
                        matching_fraction += float(bucket.get("count", 0)) / sample_size
                selectivity = matching_fraction
                method = "histogram_in_list"
        elif op in {"ne", "!=", "<>"}:
            value = predicate.get("value")
            exact_fraction = _exact_value_fraction(summary, column, value, sample_size)
            if exact_fraction is not None:
                matching_fraction = exact_fraction
                method = "exact_sample_not_equal"
            else:
                matching_fraction = 0.0
                for bucket in histogram.get("buckets", []):
                    if _bucket_contains(bucket, value):
                        matching_fraction += float(bucket.get("count", 0)) / sample_size
                method = "histogram_not_equal"
            selectivity = 1.0 - matching_fraction
        elif op in {"between", "range"}:
            low = predicate.get("low")
            high = predicate.get("high")
            high_inclusive = bool(predicate.get("high_inclusive", True))
            matching_fraction = 0.0
            for bucket in histogram.get("buckets", []):
                matching_fraction += (
                    float(bucket.get("count", 0)) / sample_size
                ) * _range_fraction(
                    bucket,
                    low,
                    high,
                    high_inclusive=high_inclusive,
                )
            selectivity = matching_fraction
            method = "histogram_range"
        elif op in {"lt", "<", "le", "<=", "gt", ">", "ge", ">="}:
            value = predicate.get("value")
            if op in {"lt", "<"}:
                low, high = None, value
                high_inclusive = False
            elif op in {"le", "<="}:
                low, high = None, value
                high_inclusive = True
            elif op in {"gt", ">"}:
                low, high = value, None
                high_inclusive = True
            else:
                low, high = value, None
                high_inclusive = True
            matching_fraction = 0.0
            for bucket in histogram.get("buckets", []):
                matching_fraction += (
                    float(bucket.get("count", 0)) / sample_size
                ) * _range_fraction(
                    bucket,
                    low,
                    high,
                    low_inclusive=op not in {"gt", ">"},
                    high_inclusive=high_inclusive,
                )
            selectivity = matching_fraction
            method = "histogram_range"
        elif op in {"is_null", "null"}:
            selectivity = float(histogram.get("null_count", 0)) / sample_size
            method = "histogram_null_fraction"
        elif op == "like":
            value = predicate.get("value", "")
            method = "histogram_prefix_fallback"
            selectivity = min(1.0, 1.0 / max(ndv, 1))
            if isinstance(value, str):
                prefix = value.rstrip("%")
                if prefix:
                    matching_fraction = 0.0
                    for bucket in histogram.get("buckets", []):
                        lower = bucket.get("lower")
                        if isinstance(lower, str) and str(lower).startswith(prefix):
                            matching_fraction += float(bucket.get("count", 0)) / sample_size
                    selectivity = matching_fraction or selectivity

    if method != "histogram_null_fraction" and selectivity <= 0:
        selectivity = 0.5 / max(ndv, 1)
    elif method != "histogram_null_fraction":
        selectivity = max(selectivity, 0.5 / max(table_rows, 2))

    selectivity = min(1.0, max(0.0, selectivity))
    return {
        "column": column,
        "op": op,
        "selectivity": round(selectivity, 8),
        "method": method,
        "ndv": ndv,
    }


def _predicate_rank(predicate: Mapping[str, Any]) -> int:
    op = str(predicate.get("op", "eq")).lower()
    if op in {"eq", "=", "==", "in", "one_of"}:
        return 0
    if op in {"between", "range"}:
        return 1
    return 2


def _pick_predicate(
    predicates: Sequence[Mapping[str, Any]],
    column: str,
) -> Mapping[str, Any] | None:
    candidates = [predicate for predicate in predicates if predicate.get("column") == column]
    if not candidates:
        return None
    return min(candidates, key=_predicate_rank)


def list_indexes(connection: sqlite3.Connection, table_name: str) -> list[dict[str, Any]]:
    quoted_table = quote_ident(table_name)
    rows = connection.execute(f"PRAGMA index_list({quoted_table})").fetchall()
    indexes = []
    for row in rows:
        record = dict(row)
        if record.get("partial"):
            # The planner does not parse partial-index WHERE clauses.
            continue
        index_name = record.get("name")
        if not isinstance(index_name, str):
            continue
        info_rows = connection.execute(
            f"PRAGMA index_info({quote_ident(index_name)})"
        ).fetchall()
        index_columns = [
            str(info["name"])
            for info in info_rows
            if info["name"] is not None
        ]
        if not index_columns:
            continue
        indexes.append(
            {
                "name": index_name,
                "columns": index_columns,
                "unique": bool(record.get("unique", False)),
                "origin": record.get("origin"),
                "partial": bool(record.get("partial", False)),
            }
        )
    return indexes


def build_plan(
    connection: sqlite3.Connection,
    query: QuerySpec,
    summary: Mapping[str, Any] | None,
) -> dict[str, Any]:
    if summary is None:
        raise PlannerError(
            "E_NO_ACTIVE_SUMMARY",
            f"no active summary for table {query.table}",
            table=query.table,
            query=query.id,
        )

    table_rows = max(1, int(summary.get("table_rows", 0)))
    predicates = list(query.predicates)
    predicate_estimates = {
        str(predicate["column"]): estimate_predicate_selectivity(summary, predicate)
        for predicate in predicates
    }

    candidates: list[dict[str, Any]] = [
        {
            "access_path": "table_scan",
            "kind": "table_scan",
            "index_name": None,
            "index_columns": [],
            "usable_predicates": [],
            "residual_predicate_columns": [str(p["column"]) for p in predicates],
            "estimated_rows": table_rows,
            "estimated_cost": round(table_rows * (1.0 + 0.05 * len(predicates)), 3),
            "estimated_result_rows": None,
            "explain": "Sequential scan examines every table row.",
        }
    ]

    for index in list_indexes(connection, query.table):
        usable: list[Mapping[str, Any]] = []
        for column in index["columns"]:
            predicate = _pick_predicate(predicates, column)
            if predicate is None:
                break
            usable.append(predicate)
            if _predicate_rank(predicate) > 0:
                break
        if not usable:
            continue

        selectivity = 1.0
        for predicate in usable:
            estimate = predicate_estimates[str(predicate["column"])]
            selectivity *= float(estimate["selectivity"])
        selectivity = min(1.0, max(0.5 / table_rows, selectivity))
        estimated_rows = max(1, int(round(table_rows * selectivity)))
        residual_columns = [
            str(predicate["column"])
            for predicate in predicates
            if predicate not in usable
        ]
        estimated_cost = (
            1.0
            + estimated_rows * (1.0 + 0.05 * len(residual_columns))
            + math.log2(max(table_rows, 2)) * 0.1
        )
        candidates.append(
            {
                "access_path": f"index_scan:{index['name']}",
                "kind": "index_scan",
                "index_name": index["name"],
                "index_columns": index["columns"],
                "usable_predicates": [str(predicate["column"]) for predicate in usable],
                "residual_predicate_columns": residual_columns,
                "predicate_selectivities": {
                    str(predicate["column"]): predicate_estimates[str(predicate["column"])]
                    for predicate in usable
                },
                "estimated_rows": estimated_rows,
                "estimated_cost": round(estimated_cost, 3),
                "estimated_result_rows": None,
                "explain": (
                    f"Index {index['name']} covers predicate columns "
                    f"{[str(predicate['column']) for predicate in usable]}."
                ),
            }
        )

    result_selectivity = 1.0
    for estimate in predicate_estimates.values():
        result_selectivity *= float(estimate["selectivity"])
    estimated_result_rows = max(
        0,
        int(round(table_rows * max(0.0, min(1.0, result_selectivity)))),
    )
    for candidate in candidates:
        candidate["estimated_result_rows"] = estimated_result_rows
        candidate["result_selectivity"] = round(result_selectivity, 8)

    candidates.sort(
        key=lambda candidate: (
            int(candidate["estimated_rows"]),
            float(candidate["estimated_cost"]),
            str(candidate["access_path"]),
        )
    )
    chosen = dict(candidates[0])
    chosen["selection_reason"] = (
        "Smallest estimated access-row count; cost and access-path name break ties."
    )

    return {
        "query_id": query.id,
        "table": query.table,
        "summary_version": summary.get("version"),
        "summary_status": summary.get("status"),
        "table_rows": table_rows,
        "predicate_estimates": predicate_estimates,
        "estimated_result_rows": estimated_result_rows,
        "selection_rule": "min_estimated_rows_then_cost",
        "chosen": chosen,
        "candidates": candidates,
    }


def execute_query_rows(
    database: str | Path,
    sql: str,
    params: Sequence[Any],
) -> list[tuple[Any, ...]]:
    if not sql.lstrip().lower().startswith(("select", "with")):
        raise QueryExecutionError(
            "E_INVALID_QUERY",
            "query execution is restricted to SELECT or WITH statements",
        )
    connection = sqlite3.connect(str(database), timeout=30.0)
    try:
        connection.execute("PRAGMA query_only = ON")
        cursor = connection.execute(sql, tuple(params))
        return [tuple(row) for row in cursor.fetchall()]
    except sqlite3.Error as exc:
        raise QueryExecutionError(
            "E_QUERY_FAILED",
            f"query execution failed: {exc}",
        ) from exc
    finally:
        connection.close()


def execute_query_with_digest(
    database: str | Path,
    sql: str,
    params: Sequence[Any],
) -> dict[str, Any]:
    rows = execute_query_rows(database, sql, params)
    canonical_rows = [list(row) for row in rows]
    digest = hashlib.sha256(dumps_json(canonical_rows).encode("utf-8")).hexdigest()
    return {
        "row_count": len(rows),
        "digest": digest,
        "rows": canonical_rows,
    }


def native_query_plan(
    database: str | Path,
    sql: str,
    params: Sequence[Any],
) -> list[dict[str, Any]]:
    connection = sqlite3.connect(str(database), timeout=30.0)
    connection.row_factory = sqlite3.Row
    try:
        connection.execute("PRAGMA query_only = ON")
        rows = connection.execute(f"EXPLAIN QUERY PLAN {sql}", tuple(params)).fetchall()
        return [
            {
                "id": row["id"],
                "parent": row["parent"],
                "detail": row["detail"],
            }
            for row in rows
        ]
    except sqlite3.Error as exc:
        raise QueryExecutionError(
            "E_QUERY_PLAN_FAILED",
            f"EXPLAIN QUERY PLAN failed: {exc}",
        ) from exc
    finally:
        connection.close()
