"""Period statistics derived exclusively from SQLite event rows."""

from __future__ import annotations

import sqlite3
from typing import Any

from .config import format_hhmm
from .db import list_rejections


def _zero_team_map(config: dict[str, Any]) -> dict[str, int]:
    return {team["id"]: 0 for team in config["teams"]}


def _zero_service_map(config: dict[str, Any]) -> dict[str, int]:
    return {service["id"]: 0 for service in config["services"]}


def _round(value: float, digits: int = 8) -> float:
    return round(value, digits)


def build_period_stats(conn: sqlite3.Connection, config: dict[str, Any],
                       period: dict[str, Any]) -> dict[str, Any]:
    period_id = period["id"]
    team_counts = _zero_team_map(config)
    service_counts = _zero_service_map(config)
    team_service_counts: dict[str, dict[str, int]] = {
        team["id"]: _zero_service_map(config) for team in config["teams"]
    }

    for row in conn.execute(
        """
        SELECT team, COUNT(*) AS row_count
        FROM events
        WHERE period_id = ?
        GROUP BY team
        """,
        (period_id,),
    ):
        team_counts[row["team"]] = int(row["row_count"])

    for row in conn.execute(
        """
        SELECT service_type, COUNT(*) AS row_count
        FROM events
        WHERE period_id = ?
        GROUP BY service_type
        """,
        (period_id,),
    ):
        service_counts[row["service_type"]] = int(row["row_count"])

    for row in conn.execute(
        """
        SELECT team, service_type, COUNT(*) AS row_count
        FROM events
        WHERE period_id = ?
        GROUP BY team, service_type
        """,
        (period_id,),
    ):
        team_service_counts[row["team"]][row["service_type"]] = int(row["row_count"])

    total_row = conn.execute(
        """
        SELECT COUNT(*) AS row_count,
               MIN(arrival_seq) AS min_seq,
               MAX(arrival_seq) AS max_seq
        FROM events
        WHERE period_id = ?
        """,
        (period_id,),
    ).fetchone()
    record_count = int(total_row["row_count"])
    min_seq = total_row["min_seq"]
    max_seq = total_row["max_seq"]

    template_by_id = {
        template["id"]: template for template in config["query_templates"]
    }
    team_query_weights = {team["id"]: 0.0 for team in config["teams"]}
    template_stats = []
    for weight_entry in period["query_templates"]:
        template = template_by_id[weight_entry["template_id"]]
        team_query_weights[template["team"]] += weight_entry["weight"]
        if template["service_type"] is None:
            matching_rows = team_counts[template["team"]]
        else:
            matching_rows = team_service_counts[template["team"]][template["service_type"]]
        selectivity = matching_rows / record_count if record_count else 0.0
        template_stats.append(
            {
                "template_id": template["id"],
                "team": template["team"],
                "service_type": template["service_type"],
                "weight": weight_entry["weight"],
                "effective_query_volume": _round(
                    period["load"]["query_volume"] * weight_entry["weight"]
                ),
                "matching_rows": matching_rows,
                "selectivity": _round(selectivity),
            }
        )

    team_shares = {
        team_id: _round(count / record_count if record_count else 0.0)
        for team_id, count in team_counts.items()
    }
    service_shares = {
        service_id: _round(count / record_count if record_count else 0.0)
        for service_id, count in service_counts.items()
    }
    config_team_weights = {team["id"]: team["weight"] for team in config["teams"]}
    team_weight_sum = _round(
        sum(team_query_weights[team_id] * count for team_id, count in team_counts.items())
    )
    config_weight_sum = _round(
        sum(config_team_weights[team_id] * count for team_id, count in team_counts.items())
    )

    return {
        "period_id": period_id,
        "name": period["name"],
        "label": period["label"],
        "boundary": {
            "start": period["start"],
            "end": period["end"],
            "start_hhmm": format_hhmm(period["start"]),
            "end_hhmm": format_hhmm(period["end"]),
        },
        "record_count": record_count,
        "arrival_seq_range": {"min": min_seq, "max": max_seq},
        "team_counts": team_counts,
        "team_shares": team_shares,
        "team_query_weights": {
            team_id: _round(weight)
            for team_id, weight in team_query_weights.items()
        },
        "team_config_weights": config_team_weights,
        "team_weight_sum": team_weight_sum,
        "config_weight_sum": config_weight_sum,
        "service_counts": service_counts,
        "service_selectivity": service_shares,
        "team_service_counts": team_service_counts,
        "query_template_stats": template_stats,
        "load": period["load"],
    }


def build_stats_document(conn: sqlite3.Connection, config: dict[str, Any],
                         periods: list[dict[str, Any]] | None = None,
                         source_db: str = "events.db") -> dict[str, Any]:
    periods = config["periods"] if periods is None else periods
    period_stats = [
        build_period_stats(conn, config, period)
        for period in periods
    ]
    total_accepted = int(
        conn.execute("SELECT COUNT(*) AS c FROM events").fetchone()["c"]
    )
    frontier = conn.execute(
        "SELECT MAX(arrival_seq) AS seq FROM events"
    ).fetchone()["seq"]
    rejections = list_rejections(conn)
    return {
        "source_db": source_db,
        "seed": config["seed"],
        "periods": period_stats,
        "ingest": {
            "accepted_rows": total_accepted,
            "rejected_rows": len(rejections),
            "arrival_seq_frontier": frontier,
            "rejections": rejections,
        },
    }


def verify_stats(conn: sqlite3.Connection, config: dict[str, Any],
                 stats_document: dict[str, Any]) -> dict[str, Any]:
    checks = 0
    failures: list[dict[str, Any]] = []
    max_abs_diff = 0.0

    def check(label: str, expected: Any, actual: Any) -> None:
        nonlocal checks, max_abs_diff
        checks += 1
        if isinstance(expected, (int, float)) and isinstance(actual, (int, float)):
            difference = abs(float(expected) - float(actual))
            max_abs_diff = max(max_abs_diff, difference)
            if difference <= 1e-8:
                return
        elif expected == actual:
            return
        failures.append(
            {
                "check": label,
                "expected": expected,
                "actual": actual,
            }
        )

    for period in stats_document["periods"]:
        period_id = period["period_id"]
        sql_total = int(
            conn.execute(
                "SELECT COUNT(*) AS c FROM events WHERE period_id = ?",
                (period_id,),
            ).fetchone()["c"]
        )
        check(f"{period_id}.record_count", period["record_count"], sql_total)

        for team_id in period["team_counts"]:
            sql_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM events
                    WHERE period_id = ? AND team = ?
                    """,
                    (period_id, team_id),
                ).fetchone()["c"]
            )
            check(f"{period_id}.team_counts.{team_id}", period["team_counts"][team_id], sql_count)
            expected_share = sql_count / sql_total if sql_total else 0.0
            check(f"{period_id}.team_shares.{team_id}", period["team_shares"][team_id],
                  round(expected_share, 8))

        for service_id in period["service_counts"]:
            sql_count = int(
                conn.execute(
                    """
                    SELECT COUNT(*) AS c FROM events
                    WHERE period_id = ? AND service_type = ?
                    """,
                    (period_id, service_id),
                ).fetchone()["c"]
            )
            check(f"{period_id}.service_counts.{service_id}",
                  period["service_counts"][service_id], sql_count)
            expected_share = sql_count / sql_total if sql_total else 0.0
            check(f"{period_id}.service_selectivity.{service_id}",
                  period["service_selectivity"][service_id], round(expected_share, 8))

        for template in period["query_template_stats"]:
            if template["service_type"] is None:
                sql_count = int(
                    conn.execute(
                        """
                        SELECT COUNT(*) AS c FROM events
                        WHERE period_id = ? AND team = ?
                        """,
                        (period_id, template["team"]),
                    ).fetchone()["c"]
                )
            else:
                sql_count = int(
                    conn.execute(
                        """
                        SELECT COUNT(*) AS c FROM events
                        WHERE period_id = ? AND team = ? AND service_type = ?
                        """,
                        (period_id, template["team"], template["service_type"]),
                    ).fetchone()["c"]
                )
            check(f"{period_id}.{template['template_id']}.matching_rows",
                  template["matching_rows"], sql_count)
            expected_selectivity = sql_count / sql_total if sql_total else 0.0
            check(f"{period_id}.{template['template_id']}.selectivity",
                  template["selectivity"], round(expected_selectivity, 8))

    return {
        "passed": not failures,
        "check_count": checks,
        "failure_count": len(failures),
        "max_abs_difference": max_abs_diff,
        "failures": failures,
        "checks": [
            "period totals",
            "team counts and shares",
            "service counts and selectivity",
            "per-template matching rows and selection rates",
        ],
    }
