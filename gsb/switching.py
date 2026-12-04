"""Non-blocking index build/backfill scheduling between adjacent periods."""

from __future__ import annotations

import math
import sqlite3
from typing import Any

from .config import format_hhmm
from .costing import best_index_for_template, build_cost


def _candidate_map(config: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        candidate["id"]: candidate
        for candidate in config["index_candidates"]
    }


def _template_service(old_stats: dict[str, Any], old_ids: list[str],
                      config: dict[str, Any]) -> dict[str, list[str]]:
    served: list[str] = []
    fallback: list[str] = []
    for template in config["query_templates"]:
        route = best_index_for_template(
            old_stats,
            old_ids,
            template["id"],
            config,
        )
        if route is None:
            fallback.append(template["id"])
        else:
            served.append(template["id"])
    return {
        "served_by_old_config": served,
        "served_by_full_scan": fallback,
    }


def build_switch_plan(conn: sqlite3.Connection,
                      stats_document: dict[str, Any],
                      selection_document: dict[str, Any],
                      config: dict[str, Any]) -> dict[str, Any]:
    stats_by_period = {
        item["period_id"]: item for item in stats_document["periods"]
    }
    selection_by_period = {
        item["period_id"]: item for item in selection_document["periods"]
    }
    candidates = _candidate_map(config)
    periods = config["periods"]
    transitions = []
    previous_ids: list[str] = []
    previous_period: dict[str, Any] | None = None

    for period in periods:
        target_ids = sorted(
            selection_by_period[period["id"]]["final_selected"],
            key=lambda index_id: candidates[index_id]["declared_order"],
        )
        common = sorted(
            set(previous_ids) & set(target_ids),
            key=lambda index_id: candidates[index_id]["declared_order"],
        )
        add_ids = sorted(
            set(target_ids) - set(previous_ids),
            key=lambda index_id: candidates[index_id]["declared_order"],
        )
        drop_ids = sorted(
            set(previous_ids) - set(target_ids),
            key=lambda index_id: candidates[index_id]["declared_order"],
        )
        cutover_time = period["start"]
        backfill_rows = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM events WHERE event_time < ?",
                (cutover_time,),
            ).fetchone()["c"]
        )
        builds = []
        for index_id in add_ids:
            candidate = candidates[index_id]
            cost = build_cost(candidate, backfill_rows, config)
            duration = max(
                1,
                math.ceil(cost / config["cost_model"]["build_cost_units_per_minute"]),
            )
            builds.append(
                {
                    "index_id": index_id,
                    "columns": candidate["columns"],
                    "key_width": candidate["key_width"],
                    "backfill_rows": backfill_rows,
                    "build_cost": round(cost, 8),
                    "build_duration_minutes": duration,
                }
            )
        builds.sort(key=lambda item: (item["build_cost"], candidates[item["index_id"]]["declared_order"]))
        total_duration = sum(item["build_duration_minutes"] for item in builds)
        schedule_start = max(0, cutover_time - total_duration)
        elapsed = 0
        if previous_period is None:
            old_stats = {
                **stats_by_period[period["id"]],
                "query_template_stats": stats_by_period[period["id"]]["query_template_stats"],
            }
        else:
            old_stats = stats_by_period[previous_period["id"]]
        old_service = _template_service(old_stats, previous_ids, config)

        for step_number, build in enumerate(builds, start=1):
            start_time = schedule_start + elapsed
            complete_time = start_time + build["build_duration_minutes"]
            elapsed += build["build_duration_minutes"]
            build.update(
                {
                    "step": step_number,
                    "start_time": start_time,
                    "start_hhmm": format_hhmm(start_time),
                    "complete_time": complete_time,
                    "complete_hhmm": format_hhmm(complete_time),
                    "cutover_time": cutover_time,
                    "cutover_hhmm": format_hhmm(cutover_time),
                    "queries_during_build": {
                        "active_config": previous_ids,
                        "new_index_not_visible_until_cutover": True,
                        **old_service,
                    },
                }
            )

        if previous_period is None:
            from_name = "empty_initial_config"
        else:
            from_name = previous_period["id"]
        transitions.append(
            {
                "from_period": from_name,
                "to_period": period["id"],
                "to_period_name": period["name"],
                "cutover_time": cutover_time,
                "cutover_hhmm": format_hhmm(cutover_time),
                "old_indexes": previous_ids,
                "new_indexes": target_ids,
                "common_indexes": common,
                "build_indexes": add_ids,
                "drop_indexes_after_cutover": drop_ids,
                "backfill_rows_at_cutover": backfill_rows,
                "build_order": [
                    item["index_id"] for item in builds
                ],
                "ordering_rule": (
                    "ascending build+backfill cost, then declared candidate order"
                ),
                "total_build_cost": round(
                    sum(item["build_cost"] for item in builds), 8
                ),
                "schedule_start_time": schedule_start,
                "schedule_start_hhmm": format_hhmm(schedule_start),
                "build_steps": builds,
                "queries_after_cutover": {
                    "active_config": target_ids,
                    "full_scan_fallbacks": [
                        route["template_id"]
                        for route in selection_by_period[period["id"]]["coverage"]["template_routes"]
                        if route["fallback"]
                    ],
                },
                "blocking_queries": False,
            }
        )
        previous_ids = target_ids
        previous_period = period

    return {
        "mode": "online_non_blocking",
        "description": (
            "New indexes are built and backfilled concurrently; queries keep "
            "using the old configuration or the no-index full scan path until "
            "the atomic cutover at the period boundary."
        ),
        "transitions": transitions,
    }
