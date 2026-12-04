"""Compare configured index paths against an independent no-index scan."""

from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import Any

from .costing import best_index_for_template


SELECT_COLUMNS = (
    "event_id",
    "arrival_seq",
    "team",
    "service_type",
    "flight_no",
    "event_time",
)


def _query_sql(hint: str) -> str:
    return (
        f"SELECT {', '.join(SELECT_COLUMNS)} "
        f"FROM events {hint} "
        "WHERE event_time >= ? AND event_time < ? AND team = ?"
    )


def _row_content(values: tuple[Any, ...]) -> dict[str, Any]:
    return dict(zip(SELECT_COLUMNS, values))


def _run_query(conn: sqlite3.Connection, hint: str, template: dict[str, Any],
               period: dict[str, Any]) -> list[tuple[Any, ...]]:
    sql = _query_sql(hint)
    params: list[Any] = [period["start"], period["end"], template["team"]]
    if template["service_type"] is not None:
        sql += " AND service_type = ?"
        params.append(template["service_type"])
    return [tuple(row) for row in conn.execute(sql, tuple(params))]


def _first_difference(reference: list[tuple[Any, ...]],
                      indexed: list[tuple[Any, ...]]) -> dict[str, Any] | None:
    reference_by_key = {row[0]: row for row in reference}
    indexed_by_key = {row[0]: row for row in indexed}
    keys = sorted(set(reference_by_key) | set(indexed_by_key))
    for key in keys:
        left = reference_by_key.get(key)
        right = indexed_by_key.get(key)
        if left != right:
            return {
                "diff_key": key,
                "reference_content": _row_content(left) if left is not None else None,
                "indexed_content": _row_content(right) if right is not None else None,
                "reference_row_count": len(reference),
                "indexed_row_count": len(indexed),
            }
    if len(reference) != len(indexed):
        return {
            "diff_key": None,
            "reference_content": None,
            "indexed_content": None,
            "reference_row_count": len(reference),
            "indexed_row_count": len(indexed),
        }
    return None


def verify_configs(reference_path: Path, indexed_path: Path,
                   stats_document: dict[str, Any],
                   selection_document: dict[str, Any],
                   config: dict[str, Any]) -> dict[str, Any]:
    period_by_id = {
        period["id"]: period for period in config["periods"]
    }
    stats_by_period = {
        item["period_id"]: item for item in stats_document["periods"]
    }
    selection_by_period = {
        item["period_id"]: item for item in selection_document["periods"]
    }
    ref_conn = sqlite3.connect(reference_path)
    idx_conn = sqlite3.connect(indexed_path)
    configs = []
    all_match = True
    first_difference_global: dict[str, Any] | None = None

    try:
        for period in config["periods"]:
            period_id = period["id"]
            selected_ids = selection_by_period[period_id]["final_selected"]
            period_stats = stats_by_period[period_id]
            results = []
            config_first_difference = None

            for template in config["query_templates"]:
                reference_rows = _run_query(
                    ref_conn,
                    "NOT INDEXED",
                    template,
                    period,
                )
                route = best_index_for_template(
                    period_stats,
                    selected_ids,
                    template["id"],
                    config,
                )
                hint = f"INDEXED BY {route['index_id']}" if route else "NOT INDEXED"
                indexed_rows = _run_query(idx_conn, hint, template, period)
                difference = _first_difference(reference_rows, indexed_rows)
                match = difference is None
                if not match:
                    all_match = False
                    if config_first_difference is None:
                        config_first_difference = {
                            "period_id": period_id,
                            "template_id": template["id"],
                            "team": template["team"],
                            "service_type": template["service_type"],
                            "index_path": route["index_id"] if route else None,
                            **difference,
                        }
                    if first_difference_global is None:
                        first_difference_global = config_first_difference

                results.append(
                    {
                        "template_id": template["id"],
                        "team": template["team"],
                        "service_type": template["service_type"],
                        "period_start": period["start"],
                        "period_end": period["end"],
                        "index_path": route["index_id"] if route else None,
                        "path_is_full_scan": route is None,
                        "reference_rows": len(reference_rows),
                        "indexed_rows": len(indexed_rows),
                        "match_ignoring_order": match,
                    }
                )

            configs.append(
                {
                    "period_id": period_id,
                    "config_indexes": selected_ids,
                    "template_count": len(results),
                    "all_match": config_first_difference is None,
                    "first_difference": config_first_difference,
                    "results": results,
                }
            )
    finally:
        ref_conn.close()
        idx_conn.close()

    return {
        "reference_path": f"{reference_path.name}::NOT INDEXED",
        "indexed_path": f"{indexed_path.name}::selected candidate INDEXED BY hint",
        "comparison_rule": (
            "row count and all selected column contents must match after "
            "sorting by event_id; SQL output order is ignored"
        ),
        "configs": configs,
        "all_match": all_match,
        "first_difference": first_difference_global,
    }
