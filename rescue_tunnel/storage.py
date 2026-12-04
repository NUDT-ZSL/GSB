"""SQLite 持久化、账目查询与逐请求勾稽。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .engine import RunOutput
from .model import EngineeringData, RequestResult


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;

CREATE TABLE meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE teams (
    code TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    priority INTEGER NOT NULL
);

CREATE TABLE terminals (
    terminal_id TEXT PRIMARY KEY,
    team TEXT NOT NULL,
    ipv6_original TEXT NOT NULL,
    ipv6_expanded TEXT NOT NULL,
    normalized TEXT NOT NULL,
    prefix_length INTEGER NOT NULL,
    valid INTEGER NOT NULL,
    excluded INTEGER NOT NULL
);

CREATE TABLE load_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    terminal_id TEXT NOT NULL,
    field_path TEXT NOT NULL,
    message TEXT NOT NULL,
    request_id TEXT,
    source TEXT NOT NULL
);

CREATE TABLE policies (
    policy_id TEXT PRIMARY KEY,
    team TEXT NOT NULL,
    team_priority INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    prefix_original TEXT NOT NULL,
    prefix_normalized TEXT NOT NULL,
    prefix_length INTEGER NOT NULL,
    ingress_gateway_id TEXT,
    path_relays_json TEXT NOT NULL,
    encapsulation TEXT NOT NULL,
    overhead_bytes INTEGER NOT NULL,
    mtu_bytes INTEGER NOT NULL,
    max_payload_bytes INTEGER NOT NULL,
    max_fragments INTEGER NOT NULL,
    max_retries INTEGER NOT NULL,
    retry_backoff_us INTEGER NOT NULL,
    encap_us_per_fragment INTEGER NOT NULL,
    request_timeout_us INTEGER NOT NULL,
    effective_from_us INTEGER NOT NULL,
    effective_to_us INTEGER NOT NULL,
    route_state TEXT NOT NULL
);

CREATE TABLE link_events (
    event_id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL,
    event_type TEXT NOT NULL,
    at_us INTEGER NOT NULL,
    duration_us INTEGER,
    latency_multiplier INTEGER NOT NULL,
    reason TEXT NOT NULL,
    valid INTEGER NOT NULL
);

CREATE TABLE link_intervals (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    link_id TEXT NOT NULL,
    interval_type TEXT NOT NULL,
    start_us INTEGER NOT NULL,
    end_us INTEGER NOT NULL,
    latency_multiplier INTEGER NOT NULL,
    reason TEXT NOT NULL
);

CREATE TABLE conflicts (
    conflict_id TEXT PRIMARY KEY,
    relay_id TEXT NOT NULL,
    overlap_from_us INTEGER NOT NULL,
    overlap_to_us INTEGER NOT NULL,
    source_a_json TEXT NOT NULL,
    source_b_json TEXT NOT NULL
);

CREATE TABLE requests (
    request_id TEXT PRIMARY KEY,
    terminal_id TEXT NOT NULL,
    terminal_team TEXT NOT NULL,
    material_type TEXT NOT NULL,
    destination_original TEXT NOT NULL,
    destination_normalized TEXT NOT NULL,
    payload_bytes INTEGER NOT NULL,
    requested_at_us INTEGER NOT NULL,
    status TEXT NOT NULL,
    diagnosis TEXT,
    diagnosis_detail TEXT NOT NULL,
    timed_out INTEGER NOT NULL,
    matched_policy_id TEXT,
    matched_prefix_original TEXT,
    matched_prefix_normalized TEXT,
    prefix_length INTEGER,
    same_length_candidates_json TEXT NOT NULL,
    all_candidates_json TEXT NOT NULL,
    winner_rationale TEXT NOT NULL,
    next_hop TEXT,
    route_nodes_json TEXT NOT NULL,
    route_hops_json TEXT NOT NULL,
    encapsulation TEXT,
    overhead_bytes INTEGER,
    mtu_bytes INTEGER,
    max_payload_bytes INTEGER,
    needs_split INTEGER NOT NULL,
    fragment_count INTEGER NOT NULL,
    fragment_payloads_json TEXT NOT NULL,
    max_fragments INTEGER,
    retransmissions INTEGER NOT NULL,
    retry_limit INTEGER,
    success_fragments INTEGER NOT NULL,
    transferred_bytes INTEGER NOT NULL,
    queue_us INTEGER NOT NULL,
    encapsulation_us INTEGER NOT NULL,
    hop_transmission_us INTEGER NOT NULL,
    retrans_wait_us INTEGER NOT NULL,
    total_us INTEGER NOT NULL,
    component_sum_us INTEGER NOT NULL,
    reconcile_ok INTEGER NOT NULL,
    last_failure_hop_json TEXT,
    conflict_sources_json TEXT NOT NULL,
    suggestion_json TEXT,
    load_error_excluded INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE match_candidates (
    request_id TEXT NOT NULL,
    policy_id TEXT NOT NULL,
    team TEXT NOT NULL,
    priority INTEGER NOT NULL,
    sequence INTEGER NOT NULL,
    prefix_original TEXT NOT NULL,
    prefix_normalized TEXT NOT NULL,
    prefix_length INTEGER NOT NULL,
    encapsulation TEXT NOT NULL,
    ingress_gateway_id TEXT,
    rank INTEGER NOT NULL,
    same_length INTEGER NOT NULL,
    is_winner INTEGER NOT NULL,
    PRIMARY KEY (request_id, policy_id)
);

CREATE TABLE request_hops (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_id TEXT NOT NULL,
    fragment_index INTEGER NOT NULL,
    hop_index INTEGER NOT NULL,
    attempt INTEGER NOT NULL,
    link_id TEXT NOT NULL,
    from_node TEXT NOT NULL,
    to_node TEXT NOT NULL,
    latency_us INTEGER NOT NULL,
    outage_wait_us INTEGER NOT NULL,
    degraded INTEGER NOT NULL,
    latency_multiplier INTEGER NOT NULL,
    event_id TEXT,
    status TEXT NOT NULL
);

CREATE TABLE request_fragments (
    request_id TEXT NOT NULL,
    fragment_index INTEGER NOT NULL,
    payload_bytes INTEGER NOT NULL,
    status TEXT NOT NULL,
    start_us INTEGER,
    end_us INTEGER,
    PRIMARY KEY (request_id, fragment_index)
);

CREATE TABLE request_conflicts (
    request_id TEXT NOT NULL,
    conflict_id TEXT NOT NULL,
    relay_id TEXT NOT NULL,
    source_a_json TEXT NOT NULL,
    source_b_json TEXT NOT NULL,
    PRIMARY KEY (request_id, conflict_id)
);

CREATE TABLE accounting_summary (
    terminal_id TEXT NOT NULL,
    material_type TEXT NOT NULL,
    request_count INTEGER NOT NULL,
    success_requests INTEGER NOT NULL,
    failure_count INTEGER NOT NULL,
    success_fragments INTEGER NOT NULL,
    transferred_bytes INTEGER NOT NULL,
    retransmissions INTEGER NOT NULL,
    total_delay_us INTEGER NOT NULL,
    avg_delay_us INTEGER NOT NULL,
    failure_rate_numerator INTEGER NOT NULL,
    failure_rate_denominator INTEGER NOT NULL,
    PRIMARY KEY (terminal_id, material_type)
);

CREATE INDEX idx_requests_terminal_material_time
ON requests(terminal_id, material_type, requested_at_us);

CREATE INDEX idx_requests_diagnosis ON requests(diagnosis);
CREATE INDEX idx_hops_request ON request_hops(request_id);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _is_reconciled(result: RequestResult) -> bool:
    return (
        result.total_us
        == result.queue_us
        + result.encapsulation_us
        + result.hop_transmission_us
        + result.retrans_wait_us
        == result.component_sum_us
    )


def initialize_database(
    db_path: str | Path,
    data: EngineeringData,
    run_output: RunOutput,
) -> Path:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(SCHEMA_SQL)
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            ("schema_version", "rescue-tunnel-db-v1"),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            ("seed", str(data.seed)),
        )
        connection.execute(
            "INSERT INTO meta(key, value) VALUES (?, ?)",
            ("source_path", data.source_path),
        )
        for team in data.teams.values():
            connection.execute(
                "INSERT INTO teams(code, name, priority) VALUES (?, ?, ?)",
                (team.code, team.name, team.priority),
            )
        for terminal in data.terminals.values():
            connection.execute(
                """
                INSERT INTO terminals(
                    terminal_id, team, ipv6_original, ipv6_expanded,
                    normalized, prefix_length, valid, excluded
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    terminal.terminal_id,
                    terminal.team,
                    terminal.original_address,
                    terminal.normalized.address_expanded,
                    terminal.normalized.normalized,
                    terminal.normalized.prefix_length,
                    int(terminal.valid),
                    int(terminal.terminal_id in data.excluded_terminals),
                ),
            )
        for error in data.load_errors:
            connection.execute(
                """
                INSERT INTO load_errors(
                    code, terminal_id, field_path, message, request_id, source
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    error.code,
                    error.terminal_id,
                    error.field_path,
                    error.message,
                    error.request_id,
                    error.source,
                ),
            )
        for policy in data.policies.values():
            connection.execute(
                """
                INSERT INTO policies(
                    policy_id, team, team_priority, sequence, prefix_original,
                    prefix_normalized, prefix_length, ingress_gateway_id,
                    path_relays_json, encapsulation, overhead_bytes, mtu_bytes,
                    max_payload_bytes, max_fragments, max_retries,
                    retry_backoff_us, encap_us_per_fragment, request_timeout_us,
                    effective_from_us, effective_to_us, route_state
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    policy.policy_id,
                    policy.team,
                    policy.team_priority,
                    policy.sequence,
                    policy.prefix.original,
                    policy.prefix.normalized,
                    policy.prefix.prefix_length,
                    policy.ingress_gateway_id,
                    _json(policy.path_relays),
                    policy.encapsulation,
                    policy.overhead_bytes,
                    policy.mtu_bytes,
                    policy.max_payload_bytes,
                    policy.max_fragments,
                    policy.max_retries,
                    policy.retry_backoff_us,
                    policy.encap_us_per_fragment,
                    policy.request_timeout_us,
                    policy.effective_from_us,
                    policy.effective_to_us,
                    policy.route_state,
                ),
            )
        for event in data.events:
            connection.execute(
                """
                INSERT INTO link_events(
                    event_id, link_id, event_type, at_us, duration_us,
                    latency_multiplier, reason, valid
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.event_id,
                    event.link_id,
                    event.event_type,
                    event.at_us,
                    event.duration_us,
                    event.latency_multiplier,
                    event.reason,
                    int(event.valid),
                ),
            )
        for interval in data.intervals:
            connection.execute(
                """
                INSERT INTO link_intervals(
                    event_id, link_id, interval_type, start_us, end_us,
                    latency_multiplier, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    interval.event_id,
                    interval.link_id,
                    interval.interval_type,
                    interval.start_us,
                    interval.end_us,
                    interval.latency_multiplier,
                    interval.reason,
                ),
            )
        for conflict in run_output.conflicts:
            connection.execute(
                """
                INSERT INTO conflicts(
                    conflict_id, relay_id, overlap_from_us, overlap_to_us,
                    source_a_json, source_b_json
                ) VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    conflict["conflict_id"],
                    conflict["relay_id"],
                    conflict["overlap_from_us"],
                    conflict["overlap_to_us"],
                    _json(conflict["source_a"]),
                    _json(conflict["source_b"]),
                ),
            )

        for result in run_output.results:
            connection.execute(
                """
                INSERT INTO requests(
                    request_id, terminal_id, terminal_team, material_type,
                    destination_original, destination_normalized, payload_bytes,
                    requested_at_us, status, diagnosis, diagnosis_detail, timed_out,
                    matched_policy_id, matched_prefix_original,
                    matched_prefix_normalized, prefix_length,
                    same_length_candidates_json, all_candidates_json,
                    winner_rationale, next_hop, route_nodes_json, route_hops_json,
                    encapsulation, overhead_bytes, mtu_bytes, max_payload_bytes,
                    needs_split, fragment_count, fragment_payloads_json,
                    max_fragments, retransmissions, retry_limit,
                    success_fragments, transferred_bytes,
                    queue_us, encapsulation_us, hop_transmission_us,
                    retrans_wait_us, total_us, component_sum_us, reconcile_ok,
                    last_failure_hop_json, conflict_sources_json, suggestion_json
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?
                )
                """,
                (
                    result.request_id,
                    result.terminal_id,
                    result.terminal_team,
                    result.material_type,
                    result.destination_original,
                    result.destination_normalized,
                    result.payload_bytes,
                    result.requested_at_us,
                    result.status,
                    result.diagnosis,
                    result.diagnosis_detail,
                    int(result.timed_out),
                    result.matched_policy_id,
                    result.matched_prefix_original,
                    result.matched_prefix_normalized,
                    result.prefix_length,
                    _json(result.same_length_candidates),
                    _json(result.all_candidates),
                    result.winner_rationale,
                    result.next_hop,
                    _json(result.route_nodes),
                    _json(result.route_hops),
                    result.encapsulation,
                    result.overhead_bytes,
                    result.mtu_bytes,
                    result.max_payload_bytes,
                    int(result.needs_split),
                    result.fragment_count,
                    _json(result.fragment_payloads),
                    result.max_fragments,
                    result.retransmissions,
                    result.retry_limit,
                    result.success_fragments,
                    result.transferred_bytes,
                    result.queue_us,
                    result.encapsulation_us,
                    result.hop_transmission_us,
                    result.retrans_wait_us,
                    result.total_us,
                    result.component_sum_us,
                    int(_is_reconciled(result)),
                    (
                        _json(result.last_failure_hop)
                        if result.last_failure_hop is not None
                        else None
                    ),
                    _json(result.conflict_sources),
                    (
                        _json(result.suggestion)
                        if result.suggestion is not None
                        else None
                    ),
                ),
            )
            same_length_ids = {
                candidate["policy_id"]
                for candidate in result.same_length_candidates
            }
            for rank, candidate in enumerate(result.all_candidates, start=1):
                connection.execute(
                    """
                    INSERT INTO match_candidates(
                        request_id, policy_id, team, priority, sequence,
                        prefix_original, prefix_normalized, prefix_length,
                        encapsulation, ingress_gateway_id, rank,
                        same_length, is_winner
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.request_id,
                        candidate["policy_id"],
                        candidate["team"],
                        candidate["priority"],
                        candidate["sequence"],
                        candidate["prefix_original"],
                        candidate["prefix_normalized"],
                        candidate["prefix_length"],
                        candidate["encapsulation"],
                        candidate["ingress_gateway_id"],
                        rank,
                        int(candidate["policy_id"] in same_length_ids),
                        int(candidate["policy_id"] == result.matched_policy_id),
                    ),
                )
            for hop in result.per_hop:
                connection.execute(
                    """
                    INSERT INTO request_hops(
                        request_id, fragment_index, hop_index, attempt, link_id,
                        from_node, to_node, latency_us, outage_wait_us,
                        degraded, latency_multiplier, event_id, status
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result.request_id,
                        hop["fragment_index"],
                        hop["hop_index"],
                        hop["attempt"],
                        hop["link_id"],
                        hop["from_node"],
                        hop["to_node"],
                        hop["latency_us"],
                        hop["outage_wait_us"],
                        int(bool(hop.get("degraded"))),
                        hop.get("latency_multiplier", 1),
                        hop.get("event_id"),
                        hop["status"],
                    ),
                )
            if result.fragment_details:
                for fragment in result.fragment_details:
                    connection.execute(
                        """
                        INSERT INTO request_fragments(
                            request_id, fragment_index, payload_bytes,
                            status, start_us, end_us
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            result.request_id,
                            fragment["fragment_index"],
                            fragment["payload_bytes"],
                            fragment["status"],
                            fragment["start_us"],
                            fragment["end_us"],
                        ),
                    )
            else:
                for index, payload in enumerate(result.fragment_payloads):
                    connection.execute(
                        """
                        INSERT INTO request_fragments(
                            request_id, fragment_index, payload_bytes,
                            status, start_us, end_us
                        ) VALUES (?, ?, ?, ?, ?, ?)
                        """,
                        (
                            result.request_id,
                            index,
                            payload,
                            "planned_not_sent",
                            None,
                            None,
                        ),
                    )
            for source_group in result.conflict_sources:
                connection.execute(
                    """
                    INSERT INTO request_conflicts(
                        request_id, conflict_id, relay_id,
                        source_a_json, source_b_json
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (
                        result.request_id,
                        source_group["conflict_id"],
                        source_group["relay_id"],
                        _json(source_group["source_a"]),
                        _json(source_group["source_b"]),
                    ),
                )
        _insert_accounting_summary(connection, run_output.results)
        connection.commit()
    finally:
        connection.close()
    return db_path


def _aggregate_rows(rows: Iterable[dict[str, Any]]) -> dict[str, Any]:
    rows = list(rows)
    request_count = len(rows)
    success_requests = sum(1 for row in rows if row["status"] == "success")
    failure_count = request_count - success_requests
    total_delay_us = sum(int(row["total_us"]) for row in rows)
    return {
        "request_count": request_count,
        "success_requests": success_requests,
        "failure_count": failure_count,
        "success_fragments": sum(int(row["success_fragments"]) for row in rows),
        "transferred_bytes": sum(int(row["transferred_bytes"]) for row in rows),
        "retransmissions": sum(int(row["retransmissions"]) for row in rows),
        "total_delay_us": total_delay_us,
        "avg_delay_us": total_delay_us // request_count if request_count else 0,
        "failure_rate_numerator": failure_count,
        "failure_rate_denominator": request_count,
    }


def _insert_accounting_summary(
    connection: sqlite3.Connection, results: Iterable[RequestResult]
) -> None:
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for result in results:
        row = result.to_dict()
        grouped.setdefault((result.terminal_id, result.material_type), []).append(row)
    for (terminal_id, material_type), rows in sorted(grouped.items()):
        summary = _aggregate_rows(rows)
        connection.execute(
            """
            INSERT INTO accounting_summary(
                terminal_id, material_type, request_count, success_requests,
                failure_count, success_fragments, transferred_bytes,
                retransmissions, total_delay_us, avg_delay_us,
                failure_rate_numerator, failure_rate_denominator
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                terminal_id,
                material_type,
                summary["request_count"],
                summary["success_requests"],
                summary["failure_count"],
                summary["success_fragments"],
                summary["transferred_bytes"],
                summary["retransmissions"],
                summary["total_delay_us"],
                summary["avg_delay_us"],
                summary["failure_rate_numerator"],
                summary["failure_rate_denominator"],
            ),
        )


def query_accounting(
    connection: sqlite3.Connection,
    terminal_id: str | None = None,
    material_type: str | None = None,
    from_us: int | None = None,
    to_us: int | None = None,
) -> dict[str, Any]:
    conditions: list[str] = []
    parameters: list[Any] = []
    if terminal_id:
        conditions.append("terminal_id = ?")
        parameters.append(terminal_id)
    if material_type:
        conditions.append("material_type = ?")
        parameters.append(material_type)
    if from_us is not None:
        conditions.append("requested_at_us >= ?")
        parameters.append(from_us)
    if to_us is not None:
        conditions.append("requested_at_us <= ?")
        parameters.append(to_us)
    where = " AND ".join(conditions) if conditions else "1=1"
    rows = connection.execute(
        f"""
        SELECT terminal_id, material_type, status, success_fragments,
               transferred_bytes, retransmissions, total_us
        FROM requests
        WHERE {where}
        """,
        parameters,
    ).fetchall()
    grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in rows:
        record = {
            "status": row[2],
            "success_fragments": row[3],
            "transferred_bytes": row[4],
            "retransmissions": row[5],
            "total_us": row[6],
        }
        grouped.setdefault((row[0], row[1]), []).append(record)
    groups: list[dict[str, Any]] = []
    for (group_terminal, group_material), group_rows in sorted(grouped.items()):
        summary = _aggregate_rows(group_rows)
        numerator = summary["failure_rate_numerator"]
        denominator = summary["failure_rate_denominator"]
        groups.append(
            {
                "terminal_id": group_terminal,
                "material_type": group_material,
                **summary,
                "failure_rate": (
                    round(numerator / denominator, 6)
                    if denominator
                    else 0.0
                ),
                "failure_rate_ratio": f"{numerator}/{denominator}",
            }
        )
    return {
        "filters": {
            "terminal_id": terminal_id,
            "material_type": material_type,
            "from_us": from_us,
            "to_us": to_us,
        },
        "groups": groups,
    }


def audit_accounting(connection: sqlite3.Connection) -> dict[str, Any]:
    """由逐请求、逐跳、逐分片明细重算账目并报告偏差请求。"""

    previous_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    bad_request_ids: set[str] = set()
    details: list[dict[str, Any]] = []
    request_rows = connection.execute("SELECT * FROM requests").fetchall()

    for row in request_rows:
        request_id = row["request_id"]
        issues: list[str] = []
        component_sum = (
            row["queue_us"]
            + row["encapsulation_us"]
            + row["hop_transmission_us"]
            + row["retrans_wait_us"]
        )
        if row["total_us"] != component_sum or row["component_sum_us"] != component_sum:
            issues.append(
                f"总时延 {row['total_us']} 与四类分量之和 {component_sum} 不一致"
            )
        hop_sum = connection.execute(
            """
            SELECT COALESCE(SUM(latency_us), 0) AS latency_sum,
                   COALESCE(SUM(outage_wait_us), 0) AS wait_sum,
                   SUM(CASE WHEN status = 'outage' THEN 1 ELSE 0 END) AS outage_count
            FROM request_hops WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if row["hop_transmission_us"] != hop_sum["latency_sum"]:
            issues.append(
                f"逐跳传输 {row['hop_transmission_us']} 与逐跳明细 "
                f"{hop_sum['latency_sum']} 不一致"
            )
        if row["retrans_wait_us"] != hop_sum["wait_sum"]:
            issues.append(
                f"重传等待 {row['retrans_wait_us']} 与逐跳等待明细 "
                f"{hop_sum['wait_sum']} 不一致"
            )
        if row["retransmissions"] != (hop_sum["outage_count"] or 0):
            issues.append(
                f"重传次数 {row['retransmissions']} 与瞬断重传明细 "
                f"{hop_sum['outage_count'] or 0} 不一致"
            )
        fragment_sum = connection.execute(
            """
            SELECT SUM(CASE WHEN status = 'success' THEN 1 ELSE 0 END) AS success_count,
                   COALESCE(SUM(CASE WHEN status = 'success' THEN payload_bytes ELSE 0 END), 0)
                       AS success_bytes
            FROM request_fragments WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if row["success_fragments"] != (fragment_sum["success_count"] or 0):
            issues.append(
                f"成功分片数 {row['success_fragments']} 与分片明细 "
                f"{fragment_sum['success_count'] or 0} 不一致"
            )
        if row["transferred_bytes"] != fragment_sum["success_bytes"]:
            issues.append(
                f"传输字节 {row['transferred_bytes']} 与成功分片明细 "
                f"{fragment_sum['success_bytes']} 不一致"
            )
        if row["reconcile_ok"] != int(not issues):
            issues.append("请求记录的勾稽标志与明细重算结果不一致")
        if issues:
            bad_request_ids.add(request_id)
            details.append({"request_id": request_id, "issues": issues})

    summary_rows = connection.execute("SELECT * FROM accounting_summary").fetchall()
    independently_grouped: dict[tuple[str, str], list[dict[str, Any]]] = {}
    for row in request_rows:
        independently_grouped.setdefault(
            (row["terminal_id"], row["material_type"]), []
        ).append(
            {
                "status": row["status"],
                "success_fragments": row["success_fragments"],
                "transferred_bytes": row["transferred_bytes"],
                "retransmissions": row["retransmissions"],
                "total_us": row["total_us"],
            }
        )
    summary_index = {
        (row["terminal_id"], row["material_type"]): row
        for row in summary_rows
    }
    for key, group_rows in sorted(independently_grouped.items()):
        expected = _aggregate_rows(group_rows)
        stored = summary_index.get(key)
        if stored is None:
            bad_request_ids |= {
                row["request_id"]
                for row in request_rows
                if (row["terminal_id"], row["material_type"]) == key
            }
            details.append(
                {
                    "terminal_id": key[0],
                    "material_type": key[1],
                    "issues": ["账目汇总缺失"],
                }
            )
            continue
        field_pairs = [
            ("request_count", "request_count"),
            ("success_requests", "success_requests"),
            ("failure_count", "failure_count"),
            ("success_fragments", "success_fragments"),
            ("transferred_bytes", "transferred_bytes"),
            ("retransmissions", "retransmissions"),
            ("total_delay_us", "total_delay_us"),
            ("avg_delay_us", "avg_delay_us"),
        ]
        mismatches = [
            f"{name}: 汇总={stored[stored_name]} 重算={expected[name]}"
            for name, stored_name in field_pairs
            if stored[stored_name] != expected[name]
        ]
        if mismatches:
            bad_request_ids |= {
                row["request_id"]
                for row in request_rows
                if (row["terminal_id"], row["material_type"]) == key
            }
            details.append(
                {
                    "terminal_id": key[0],
                    "material_type": key[1],
                    "issues": mismatches,
                }
            )
    for key in summary_index:
        if key not in independently_grouped:
            details.append(
                {
                    "terminal_id": key[0],
                    "material_type": key[1],
                    "issues": ["汇总存在但逐请求明细缺失"],
                }
            )
    connection.row_factory = previous_factory
    return {
        "status": "ok" if not bad_request_ids and not details else "mismatch",
        "bad_request_ids": sorted(bad_request_ids),
        "details": details,
    }


def fetch_terminals(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    previous_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        """
        SELECT t.terminal_id, t.team, t.normalized, t.excluded,
               COUNT(r.request_id) AS request_count,
               SUM(CASE WHEN r.status != 'success' THEN 1 ELSE 0 END) AS failure_count
        FROM terminals t
        LEFT JOIN requests r ON r.terminal_id = t.terminal_id
        GROUP BY t.terminal_id
        ORDER BY t.terminal_id
        """
    ).fetchall()
    result = [
        {
            "terminal_id": row["terminal_id"],
            "team": row["team"],
            "normalized": row["normalized"],
            "excluded": bool(row["excluded"]),
            "request_count": row["request_count"],
            "failure_count": row["failure_count"] or 0,
        }
        for row in rows
    ]
    connection.row_factory = previous_factory
    return result


def fetch_requests(
    connection: sqlite3.Connection,
    terminal_id: str,
    diagnosis: str | None = None,
    timed_out: bool | None = None,
) -> list[dict[str, Any]]:
    conditions = ["terminal_id = ?"]
    parameters: list[Any] = [terminal_id]
    if diagnosis:
        conditions.append("diagnosis = ?")
        parameters.append(diagnosis)
    if timed_out is not None:
        conditions.append("timed_out = ?")
        parameters.append(int(timed_out))
    previous_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    rows = connection.execute(
        f"""
        SELECT request_id, material_type, requested_at_us, status, diagnosis,
               timed_out, retransmissions, total_us, payload_bytes
        FROM requests
        WHERE {' AND '.join(conditions)}
        ORDER BY requested_at_us, request_id
        """,
        parameters,
    ).fetchall()
    result = [dict(row) for row in rows]
    connection.row_factory = previous_factory
    return result


def fetch_request_detail(
    connection: sqlite3.Connection, request_id: str
) -> dict[str, Any] | None:
    previous_factory = connection.row_factory
    connection.row_factory = sqlite3.Row
    request = connection.execute(
        "SELECT * FROM requests WHERE request_id = ?",
        (request_id,),
    ).fetchone()
    if request is None:
        connection.row_factory = previous_factory
        return None
    candidates = connection.execute(
        """
        SELECT * FROM match_candidates
        WHERE request_id = ?
        ORDER BY rank
        """,
        (request_id,),
    ).fetchall()
    hops = connection.execute(
        """
        SELECT * FROM request_hops
        WHERE request_id = ?
        ORDER BY id
        """,
        (request_id,),
    ).fetchall()
    fragments = connection.execute(
        """
        SELECT * FROM request_fragments
        WHERE request_id = ?
        ORDER BY fragment_index
        """,
        (request_id,),
    ).fetchall()
    request_conflicts = connection.execute(
        """
        SELECT * FROM request_conflicts
        WHERE request_id = ?
        ORDER BY relay_id, conflict_id
        """,
        (request_id,),
    ).fetchall()
    detail = dict(request)
    list_keys = {
        "same_length_candidates_json",
        "all_candidates_json",
        "route_nodes_json",
        "route_hops_json",
        "fragment_payloads_json",
        "conflict_sources_json",
    }
    optional_keys = {
        "last_failure_hop_json",
        "suggestion_json",
    }
    for key in (
        "same_length_candidates_json",
        "all_candidates_json",
        "route_nodes_json",
        "route_hops_json",
        "fragment_payloads_json",
        "last_failure_hop_json",
        "conflict_sources_json",
        "suggestion_json",
    ):
        value = detail.get(key)
        if key in list_keys:
            detail[key] = json.loads(value) if value else []
        elif key in optional_keys:
            detail[key] = json.loads(value) if value else None
    detail["candidates"] = [dict(row) for row in candidates]
    detail["hops"] = [dict(row) for row in hops]
    detail["fragments"] = [dict(row) for row in fragments]
    detail["request_conflicts"] = [dict(row) for row in request_conflicts]
    connection.row_factory = previous_factory
    return detail


def query_accounting_by_filters(
    db_path: str | Path,
    terminal_id: str | None = None,
    material_type: str | None = None,
    from_us: int | None = None,
    to_us: int | None = None,
) -> tuple[dict[str, Any], dict[str, Any]]:
    connection = sqlite3.connect(db_path)
    try:
        accounting = query_accounting(
            connection, terminal_id, material_type, from_us, to_us
        )
        audit = audit_accounting(connection)
        return accounting, audit
    finally:
        connection.close()
