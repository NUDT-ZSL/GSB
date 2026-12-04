"""本地 sqlite3 存储：仅由裁决台写入，查询侧只读打开。"""

import json
import sqlite3

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    period_ms INTEGER NOT NULL,
    window_ms INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS requests_raw (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    interface TEXT NOT NULL,
    bytes_count INTEGER NOT NULL,
    arrival_ms INTEGER NOT NULL,
    process_start_ms INTEGER NOT NULL,
    process_end_ms INTEGER NOT NULL,
    dependencies_json TEXT NOT NULL,
    crafted INTEGER NOT NULL,
    crafted_kind TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS anomalies (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    interface TEXT NOT NULL,
    reason_code TEXT NOT NULL,
    reason TEXT NOT NULL,
    record_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS request_segments (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    interface TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    arrival_ms INTEGER NOT NULL,
    end_to_end_ms INTEGER NOT NULL,
    queue_ms INTEGER NOT NULL,
    exec_ms INTEGER NOT NULL,
    dependency_ms INTEGER NOT NULL,
    is_timeout INTEGER NOT NULL,
    slo_threshold_ms INTEGER NOT NULL,
    overshoot_ms INTEGER NOT NULL,
    crafted INTEGER NOT NULL,
    crafted_kind TEXT NOT NULL,
    resource_split_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS window_tail (
    run_id TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    interface_group TEXT NOT NULL,
    resource_group TEXT NOT NULL,
    tail_selection_json TEXT NOT NULL,
    interface_table_json TEXT NOT NULL,
    resource_table_json TEXT NOT NULL,
    PRIMARY KEY (run_id, window_index)
);
CREATE TABLE IF NOT EXISTS slo_budget (
    run_id TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    interface TEXT NOT NULL,
    quantile_value_ms INTEGER NOT NULL,
    slo_met INTEGER NOT NULL,
    timeout_count INTEGER NOT NULL,
    budget_consumed_ms INTEGER NOT NULL,
    budget_total_ms INTEGER NOT NULL,
    budget_remaining_ms INTEGER NOT NULL,
    burn_rate_ms_per_second REAL NOT NULL,
    budget_alert INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (run_id, window_index, interface)
);
CREATE TABLE IF NOT EXISTS timeout_attributions (
    run_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    interface TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    dominant TEXT NOT NULL,
    needs_review INTEGER NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (run_id, request_id)
);
CREATE TABLE IF NOT EXISTS recommendations (
    run_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    interface TEXT NOT NULL,
    attribution_group TEXT NOT NULL,
    action TEXT NOT NULL,
    evidence_strength TEXT NOT NULL,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (run_id, seq)
);
"""


def connect(path, read_only=False):
    if read_only:
        uri = f"file:{path}?mode=ro"
        return sqlite3.connect(uri, uri=True)
    return sqlite3.connect(path)


def write_run(path, run_id, config, raw_records, anomalies, decomposed, window_reports,
              slo_results, timeout_attributions, recommendations):
    conn = connect(path)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA synchronous=FULL")
        conn.executescript(SCHEMA)
        conn.execute("DELETE FROM runs WHERE run_id=?", (run_id,))
        conn.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
            (run_id, config.seed, config.period_ms, config.window_ms, "deterministic-logical-time"),
        )
        for record in raw_records:
            conn.execute(
                "INSERT INTO requests_raw VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, record.request_id, record.interface, record.bytes_count,
                    record.arrival_ms, record.process_start_ms, record.process_end_ms,
                    json.dumps([dep.to_dict() for dep in record.dependencies],
                               sort_keys=True, ensure_ascii=False, separators=(",", ":")),
                    int(record.crafted), record.crafted_kind,
                ),
            )
        for anomaly in anomalies:
            conn.execute(
                "INSERT INTO anomalies VALUES (?, ?, ?, ?, ?, ?)",
                (
                    run_id, anomaly.request_id, anomaly.interface, anomaly.reason_code,
                    anomaly.reason,
                    json.dumps(anomaly.record, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")),
                ),
            )
        for item in decomposed:
            conn.execute(
                "INSERT INTO request_segments VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, item.request_id, item.interface, item.window_index, item.arrival_ms,
                    item.end_to_end_ms, item.queue_ms, item.exec_ms, item.dependency_ms,
                    int(item.is_timeout), item.slo_threshold_ms, item.overshoot_ms,
                    int(item.crafted), item.crafted_kind,
                    json.dumps(item.resource_split, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")),
                ),
            )
        for report in window_reports:
            conn.execute(
                "INSERT INTO window_tail VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, report["window_index"], report["dominant_interface"],
                    report["dominant_resource"],
                    json.dumps(report["tail_selection"], sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")),
                    json.dumps(report["interface_dimension"], sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")),
                    json.dumps(report["resource_dimension"], sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")),
                ),
            )
        for result in slo_results:
            conn.execute(
                "INSERT INTO slo_budget VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, result["window_index"], result["interface"], result["quantile_value_ms"],
                    int(result["slo_met"]), result["timeout_count"], result["budget_consumed_ms"],
                    result["budget_total_ms"], result["budget_remaining_ms"],
                    result["burn_rate_ms_per_second"], int(result["budget_alert"]),
                    json.dumps(result, sort_keys=True, ensure_ascii=False,
                               separators=(",", ":")),
                ),
            )
        for index, item in enumerate(timeout_attributions):
            conn.execute(
                "INSERT INTO timeout_attributions VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, item["request_id"], item["interface"], item["window_index"],
                    item["dominant"], int(item["needs_review"]),
                    json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
                ),
            )
        for index, item in enumerate(recommendations):
            conn.execute(
                "INSERT INTO recommendations VALUES (?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id, index, item["interface"], item["attribution_group"], item["action"],
                    item["evidence_strength"],
                    json.dumps(item, sort_keys=True, ensure_ascii=False, separators=(",", ":")),
                ),
            )
        conn.commit()
    finally:
        conn.close()


def list_runs(conn):
    rows = conn.execute("SELECT run_id, seed, period_ms, window_ms FROM runs ORDER BY run_id").fetchall()
    return [
        {"run_id": row[0], "seed": row[1], "period_ms": row[2], "window_ms": row[3]}
        for row in rows
    ]


def latest_run_id(conn):
    row = conn.execute("SELECT run_id FROM runs ORDER BY run_id DESC LIMIT 1").fetchone()
    return row[0] if row else None


def fetch_interface_window(conn, run_id, interface, window_index):
    rows = conn.execute(
        "SELECT request_id, end_to_end_ms, queue_ms, exec_ms, dependency_ms, is_timeout, "
        "resource_split_json FROM request_segments WHERE run_id=? AND interface=? AND window_index=? "
        "ORDER BY request_id",
        (run_id, interface, window_index),
    ).fetchall()
    return [
        {
            "request_id": row[0], "end_to_end_ms": row[1], "queue_ms": row[2],
            "exec_ms": row[3], "dependency_ms": row[4], "is_timeout": bool(row[5]),
            "resource_split": json.loads(row[6]),
        }
        for row in rows
    ]


def fetch_budget(conn, run_id, interface):
    rows = conn.execute(
        "SELECT window_index, quantile_value_ms, slo_met, timeout_count, budget_consumed_ms, "
        "budget_total_ms, budget_remaining_ms, burn_rate_ms_per_second, budget_alert, detail_json "
        "FROM slo_budget WHERE run_id=? AND interface=? ORDER BY window_index",
        (run_id, interface),
    ).fetchall()
    return [
        {
            "window_index": row[0], "quantile_value_ms": row[1], "slo_met": bool(row[2]),
            "timeout_count": row[3], "budget_consumed_ms": row[4], "budget_total_ms": row[5],
            "budget_remaining_ms": row[6], "burn_rate_ms_per_second": row[7],
            "budget_alert": bool(row[8]), "detail": json.loads(row[9]),
        }
        for row in rows
    ]


def fetch_attribution_tables(conn, run_id, window_index):
    row = conn.execute(
        "SELECT interface_table_json, resource_table_json FROM window_tail "
        "WHERE run_id=? AND window_index=?",
        (run_id, window_index),
    ).fetchone()
    if row is None:
        return None
    return {"interface_dimension": json.loads(row[0]), "resource_dimension": json.loads(row[1])}


def fetch_interface_diff(conn, run_id, interface, window_a, window_b):
    def aggregate(window_index):
        rows = conn.execute(
            "SELECT queue_ms, exec_ms, dependency_ms, is_timeout FROM request_segments "
            "WHERE run_id=? AND interface=? AND window_index=?",
            (run_id, interface, window_index),
        ).fetchall()
        if not rows:
            return None
        count = len(rows)
        means = {
            "queue_ms": round(sum(row[0] for row in rows) / count, 6),
            "exec_ms": round(sum(row[1] for row in rows) / count, 6),
            "dependency_ms": round(sum(row[2] for row in rows) / count, 6),
        }
        total = sum(means.values()) or 1.0
        return {
            "window_index": window_index,
            "request_count": count,
            "timeout_count": sum(1 for row in rows if row[3]),
            "segment_means_ms": means,
            "segment_shares": {key: round(value / total, 6) for key, value in means.items()},
        }

    first = aggregate(window_a)
    second = aggregate(window_b)
    if first is None or second is None:
        return None
    diff = {
        key: round(second["segment_shares"][key] - first["segment_shares"][key], 6)
        for key in ("queue_ms", "exec_ms", "dependency_ms")
    }
    dominant_first = max(first["segment_shares"], key=first["segment_shares"].get)
    dominant_second = max(second["segment_shares"], key=second["segment_shares"].get)
    return {
        "interface": interface,
        "window_a": first,
        "window_b": second,
        "share_delta": diff,
        "dominant_switched": dominant_first != dominant_second,
        "dominant_from": dominant_first,
        "dominant_to": dominant_second,
    }
