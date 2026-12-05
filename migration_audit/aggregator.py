"""Predicate pushdown and deterministic cell aggregation over JSONL samples."""

from __future__ import annotations

from collections import defaultdict
from typing import Any


def row_matches_filters(row: dict[str, Any], normalized_filters: dict[str, list[str]]) -> bool:
    for field, allowed_codes in normalized_filters.items():
        if not allowed_codes:
            continue
        if row.get(field) not in set(allowed_codes):
            return False
    return True


def _metric_accumulator(query: dict[str, Any]) -> dict[str, int | float]:
    return {metric["name"]: 0 for metric in query.get("metrics", [])}


def _accumulate_metrics(accumulator: dict[str, int | float], row: dict[str, Any],
                        query: dict[str, Any]) -> None:
    for metric in query.get("metrics", []):
        name = metric["name"]
        aggregation = metric.get("agg", "SUM")
        if aggregation == "COUNT_STAR":
            accumulator[name] = int(accumulator[name]) + 1
        elif aggregation == "COUNT_COLUMN":
            column = metric["column"]
            if row.get(column) is not None:
                accumulator[name] = int(accumulator[name]) + 1
        elif aggregation == "SUM":
            column = metric["column"]
            value = row.get(column, 0) or 0
            accumulator[name] = accumulator[name] + value
        else:
            raise ValueError(f"不支持的聚合函数: {aggregation}")


def _group_key_dict(group_by: list[str], key: tuple[Any, ...]) -> dict[str, Any]:
    return {column: value for column, value in zip(group_by, key)}


def aggregate_rows(rows: list[dict[str, Any]], query: dict[str, Any],
                   normalized_filters: dict[str, list[str]]) -> dict[tuple[Any, ...], dict[str, int | float]]:
    group_by = query["group_by"]
    groups: dict[tuple[Any, ...], dict[str, int | float]] = {}
    for row in rows:
        if not row_matches_filters(row, normalized_filters):
            continue
        key = tuple(row.get(column) for column in group_by)
        if key not in groups:
            groups[key] = _metric_accumulator(query)
        _accumulate_metrics(groups[key], row, query)
    return groups


def aggregate_partitions(
    facts_by_partition: dict[str, list[dict[str, Any]]],
    visible_partition_ids: list[str],
    query: dict[str, Any],
    normalized_filters: dict[str, list[str]],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    group_by = query["group_by"]
    partition_aggregates: list[dict[str, Any]] = []
    global_groups: dict[tuple[Any, ...], dict[str, int | float]] = {}

    for partition_id in sorted(visible_partition_ids):
        rows = facts_by_partition.get(partition_id, [])
        groups = aggregate_rows(rows, query, normalized_filters)
        for key in sorted(groups, key=lambda item: tuple("" if value is None else str(value) for value in item)):
            metrics = dict(groups[key])
            partition_aggregates.append(
                {
                    "partition_id": partition_id,
                    "group_key": _group_key_dict(group_by, key),
                    "metrics": metrics,
                }
            )
            if key not in global_groups:
                global_groups[key] = _metric_accumulator(query)
            for metric_name, value in metrics.items():
                global_groups[key][metric_name] = global_groups[key][metric_name] + value

    global_rows: list[dict[str, Any]] = []
    for key in sorted(
        global_groups,
        key=lambda item: tuple("" if value is None else str(value) for value in item),
    ):
        global_rows.append(
            {
                "group_key": _group_key_dict(group_by, key),
                "metrics": dict(global_groups[key]),
            }
        )
    return global_rows, partition_aggregates


def partition_metric_total(partition_aggregates: list[dict[str, Any]],
                           partition_id: str, metric_name: str) -> int | float:
    return sum(
        int(item["metrics"].get(metric_name, 0) or 0)
        for item in partition_aggregates
        if item["partition_id"] == partition_id
    )


def rows_metric_total(rows: list[dict[str, Any]], metric: dict[str, str]) -> int | float:
    total: int | float = 0
    for row in rows:
        if metric.get("agg", "SUM") == "COUNT_STAR":
            total += 1
        else:
            total += row.get(metric["column"], 0) or 0
    return total
