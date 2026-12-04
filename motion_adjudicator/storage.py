"""把裁决结果写入本地 SQLite 数据库。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable


def _json_value(value: Any) -> Any:
    if isinstance(value, (dict, list)):
        return json.dumps(value, ensure_ascii=False, sort_keys=True)
    return value


def _insert_rows(
    conn: sqlite3.Connection,
    table: str,
    columns: list[str],
    rows: Iterable[dict[str, Any]],
    json_columns: tuple[str, ...] = (),
) -> int:
    placeholders = ", ".join("?" for _ in columns)
    column_sql = ", ".join(columns)
    sql = f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})"
    count = 0
    for row in rows:
        values = []
        for column in columns:
            value = row.get(column)
            if column in json_columns:
                value = json.dumps(value, ensure_ascii=False, sort_keys=True) if value is not None else None
            else:
                value = _json_value(value)
            values.append(value)
        conn.execute(sql, values)
        count += 1
    return count


def write_adjudication_db(
    result: dict[str, Any],
    db_path: Path | str,
    events: list[dict[str, Any]],
    config: dict[str, Any],
    case_dir: Path | str | None = None,
) -> Path:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    conn = sqlite3.connect(path)
    try:
        conn.execute("PRAGMA journal_mode=DELETE")
        conn.execute("PRAGMA foreign_keys=ON")
        conn.executescript(
            """
            CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE config (key TEXT PRIMARY KEY, value TEXT NOT NULL);
            CREATE TABLE segments (
                segment_id TEXT PRIMARY KEY, name TEXT, device_ids_json TEXT
            );
            CREATE TABLE devices (
                device_id TEXT PRIMARY KEY, segment_id TEXT, role TEXT, branch TEXT,
                description TEXT, device_index INTEGER
            );
            CREATE TABLE send_events (
                event_id TEXT PRIMARY KEY, send_seq INTEGER, device_id TEXT,
                device_seq INTEGER, segment_id TEXT, payload_bytes INTEGER,
                send_time_ms INTEGER, marker_id TEXT, frame_index INTEGER,
                scenario_tag TEXT
            );
            CREATE TABLE send_attempts (
                attempt_id TEXT PRIMARY KEY, event_id TEXT, send_seq INTEGER,
                device_id TEXT, device_seq INTEGER, segment_id TEXT, attempt INTEGER,
                attempt_kind TEXT, send_time_ms INTEGER, rto_snapshot_ms INTEGER,
                deadline_ms INTEGER, payload_bytes INTEGER, trigger_kind TEXT,
                trigger_ref TEXT, planned_data_outcome TEXT,
                planned_data_delay_ms INTEGER, planned_ack_outcome TEXT,
                planned_ack_delay_ms INTEGER, plan_tag TEXT
            );
            CREATE TABLE rto_events (
                rto_event_id TEXT PRIMARY KEY, time_ms INTEGER, scope_type TEXT,
                scope_id TEXT, event_id TEXT, before_rto_ms REAL, after_rto_ms REAL,
                change_delta_ms REAL, trigger_kind TEXT, trigger_ref TEXT,
                sample_attribution TEXT, rtt_sample_ms REAL, smoothed_rtt_ms REAL,
                rtt_variance_ms REAL, detail TEXT
            );
            CREATE TABLE ack_events (
                ack_id TEXT PRIMARY KEY, generated_time_ms INTEGER,
                received_time_ms INTEGER, stream_key TEXT, device_id TEXT,
                segment_id TEXT, ack_seq INTEGER, ack_kind TEXT, dup_reason TEXT,
                acked_event_ids TEXT, acked_device_seqs TEXT,
                missing_seq INTEGER, target_event_id TEXT, duplicate_count_after INTEGER
            );
            CREATE TABLE timeout_events (
                timeout_id TEXT PRIMARY KEY, event_id TEXT, send_seq INTEGER,
                device_id TEXT, device_seq INTEGER, segment_id TEXT,
                timeout_time_ms INTEGER, expired_attempt INTEGER, rto_ms REAL,
                deadline_ms INTEGER, dup_ack_count_at_timeout INTEGER, cause_hint TEXT,
                action TEXT, reason TEXT, failure_reason TEXT, retrans_id TEXT
            );
            CREATE TABLE retransmissions (
                retrans_id TEXT PRIMARY KEY, event_id TEXT, send_seq INTEGER,
                device_id TEXT, device_seq INTEGER, segment_id TEXT,
                retransmit_number INTEGER, retransmit_time_ms INTEGER,
                trigger_basis TEXT, trigger_reason TEXT, duplicate_ack_reason TEXT,
                dup_ack_count_at_trigger INTEGER, threshold INTEGER,
                rto_at_trigger_ms INTEGER, rto_after_backoff_ms INTEGER,
                trigger_ack_id TEXT, trigger_timeout_id TEXT,
                previous_attempt_failure_reason TEXT, failure_reason TEXT
            );
            CREATE TABLE link_events (
                link_event_id TEXT PRIMARY KEY, time_ms INTEGER, event_id TEXT,
                device_id TEXT, device_seq INTEGER, attempt INTEGER, packet_type TEXT,
                direction TEXT, outcome TEXT, delay_ms INTEGER, detail TEXT
            );
            CREATE TABLE receiver_deliveries (
                delivery_id TEXT PRIMARY KEY, event_id TEXT, send_seq INTEGER,
                device_id TEXT, device_seq INTEGER, segment_id TEXT,
                payload_bytes INTEGER, arrival_time_ms INTEGER, delivery_time_ms INTEGER,
                attempt INTEGER, delivery_order_stream INTEGER, buffer_wait_ms INTEGER,
                flush_batch_id TEXT, ledger_writes INTEGER
            );
            CREATE TABLE duplicate_deliveries (
                duplicate_id TEXT PRIMARY KEY, event_id TEXT, send_seq INTEGER,
                device_id TEXT, device_seq INTEGER, segment_id TEXT,
                payload_bytes INTEGER, arrival_time_ms INTEGER, attempt INTEGER,
                duplicate_type TEXT, receiver_next_seq INTEGER,
                window_start_seq INTEGER, window_end_seq INTEGER,
                suppressed_delivery INTEGER, ledger_writes INTEGER, reason TEXT
            );
            CREATE TABLE out_of_window_records (
                out_of_window_id TEXT PRIMARY KEY, event_id TEXT, send_seq INTEGER,
                device_id TEXT, device_seq INTEGER, segment_id TEXT,
                payload_bytes INTEGER, arrival_time_ms INTEGER, attempt INTEGER,
                receiver_next_seq INTEGER, window_start_seq INTEGER, window_end_seq INTEGER,
                window_size INTEGER, action TEXT, reason TEXT
            );
            CREATE TABLE receiver_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT, time_ms INTEGER, event_id TEXT,
                device_id TEXT, device_seq INTEGER, attempt INTEGER, action TEXT,
                payload_json TEXT
            );
            CREATE TABLE segment_outcomes (
                event_id TEXT PRIMARY KEY, send_seq INTEGER, device_id TEXT,
                device_seq INTEGER, segment_id TEXT, scenario_tag TEXT, status TEXT,
                trigger_basis TEXT, trigger_history TEXT, first_send_time_ms INTEGER,
                last_send_time_ms INTEGER, first_delivery_time_ms INTEGER,
                delivery_attempt INTEGER, send_attempt_count INTEGER,
                retransmit_count INTEGER, timeout_count INTEGER,
                fast_retrans_count INTEGER, max_dup_ack_count INTEGER,
                duplicate_arrival_count INTEGER, out_of_window_count INTEGER,
                failure_reason TEXT
            );
            CREATE TABLE sequence_comparison (
                event_id TEXT PRIMARY KEY, send_seq INTEGER, device_id TEXT,
                device_seq INTEGER, segment_id TEXT, original_send_order INTEGER,
                original_device_seq INTEGER, payload_bytes INTEGER,
                original_send_time_ms INTEGER, delivered_to_ledger INTEGER,
                restored_delivery_time_ms INTEGER, restored_order_stream INTEGER,
                duplicate_arrival_count INTEGER, out_of_window_count INTEGER,
                comparison_result TEXT, ledger_duplicate_write INTEGER
            );
            CREATE TABLE throughput_summary (
                id INTEGER PRIMARY KEY AUTOINCREMENT, scope_type TEXT, scope_id TEXT,
                event_count INTEGER, unique_delivered_count INTEGER,
                first_send_bytes INTEGER, retransmit_bytes INTEGER,
                total_sent_bytes INTEGER, lost_attempt_bytes INTEGER,
                delivered_unique_payload_bytes INTEGER, duplicate_arrival_bytes INTEGER,
                out_of_window_bytes INTEGER, extra_retransmit_bytes INTEGER,
                sender_active_span_ms INTEGER, receiver_delivery_span_ms INTEGER,
                observation_span_ms INTEGER, sender_throughput_Bps REAL,
                receiver_delivery_throughput_Bps REAL, end_to_end_goodput_Bps REAL,
                payload_efficiency REAL, first_payload_share_of_wire REAL,
                retransmit_overhead_ratio REAL, retransmit_overhead_percent REAL
            );
            CREATE INDEX idx_send_events_device_seq ON send_events(device_id, device_seq);
            CREATE INDEX idx_attempts_event ON send_attempts(event_id);
            CREATE INDEX idx_rto_event_scope ON rto_events(scope_type, scope_id);
            CREATE INDEX idx_ack_target ON ack_events(target_event_id);
            CREATE INDEX idx_retrans_event ON retransmissions(event_id);
            CREATE INDEX idx_timeout_event ON timeout_events(event_id);
            CREATE INDEX idx_delivery_device_seq ON receiver_deliveries(device_id, device_seq);
            CREATE INDEX idx_duplicate_event ON duplicate_deliveries(event_id);
            CREATE INDEX idx_oow_event ON out_of_window_records(event_id);
            CREATE INDEX idx_comparison_device_seq ON sequence_comparison(device_id, device_seq);
            """
        )

        meta_rows = {
            "schema_version": result["summary"].get("schema_version", "motion-link-adjudicator/1.0"),
            "engine": "motion_adjudicator.engine.AdjudicationEngine",
            "time_unit": config.get("time_unit", "ms"),
            "case_dir": str(case_dir) if case_dir is not None else "",
            "seed": str(config.get("seed", "")),
            "event_count": str(result["summary"].get("event_count", len(events))),
        }
        conn.executemany("INSERT INTO meta(key, value) VALUES (?, ?)", list(meta_rows.items()))

        for key, value in config.items():
            if key in ("segments", "device_roles", "scenario_coverage"):
                value_text = json.dumps(value, ensure_ascii=False, sort_keys=True)
            else:
                value_text = json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)
            conn.execute("INSERT INTO config(key, value) VALUES (?, ?)", (key, value_text))

        for segment in config.get("segments", []):
            conn.execute(
                "INSERT INTO segments(segment_id, name, device_ids_json) VALUES (?, ?, ?)",
                (segment["segment_id"], segment.get("name", ""), json.dumps(segment.get("device_ids", []), ensure_ascii=False)),
            )
        for device in config.get("device_roles", []):
            conn.execute(
                "INSERT INTO devices(device_id, segment_id, role, branch, description, device_index) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    device["device_id"], device["segment_id"], device["role"],
                    device.get("branch", ""), device.get("description", ""),
                    int(device.get("device_index", 0)),
                ),
            )

        _insert_rows(conn, "send_events", [
            "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "payload_bytes", "send_time_ms", "marker_id", "frame_index", "scenario_tag",
        ], events)
        _insert_rows(conn, "send_attempts", [
            "attempt_id", "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "attempt", "attempt_kind", "send_time_ms", "rto_snapshot_ms", "deadline_ms",
            "payload_bytes", "trigger_kind", "trigger_ref", "planned_data_outcome",
            "planned_data_delay_ms", "planned_ack_outcome", "planned_ack_delay_ms", "plan_tag",
        ], result["send_attempts"])
        _insert_rows(conn, "rto_events", [
            "rto_event_id", "time_ms", "scope_type", "scope_id", "event_id",
            "before_rto_ms", "after_rto_ms", "change_delta_ms", "trigger_kind",
            "trigger_ref", "sample_attribution", "rtt_sample_ms", "smoothed_rtt_ms",
            "rtt_variance_ms", "detail",
        ], result["rto_events"])
        _insert_rows(conn, "ack_events", [
            "ack_id", "generated_time_ms", "received_time_ms", "stream_key", "device_id",
            "segment_id", "ack_seq", "ack_kind", "dup_reason", "acked_event_ids",
            "acked_device_seqs", "missing_seq", "target_event_id", "duplicate_count_after",
        ], result["ack_events"], json_columns=("acked_event_ids", "acked_device_seqs"))
        _insert_rows(conn, "timeout_events", [
            "timeout_id", "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "timeout_time_ms", "expired_attempt", "rto_ms", "deadline_ms",
            "dup_ack_count_at_timeout", "cause_hint", "action", "reason",
            "failure_reason", "retrans_id",
        ], result["timeout_events"])
        _insert_rows(conn, "retransmissions", [
            "retrans_id", "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "retransmit_number", "retransmit_time_ms", "trigger_basis", "trigger_reason",
            "duplicate_ack_reason", "dup_ack_count_at_trigger", "threshold",
            "rto_at_trigger_ms", "rto_after_backoff_ms", "trigger_ack_id",
            "trigger_timeout_id", "previous_attempt_failure_reason", "failure_reason",
        ], result["retransmissions"])
        _insert_rows(conn, "link_events", [
            "link_event_id", "time_ms", "event_id", "device_id", "device_seq", "attempt",
            "packet_type", "direction", "outcome", "delay_ms", "detail",
        ], result["link_events"])
        _insert_rows(conn, "receiver_deliveries", [
            "delivery_id", "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "payload_bytes", "arrival_time_ms", "delivery_time_ms", "attempt",
            "delivery_order_stream", "buffer_wait_ms", "flush_batch_id", "ledger_writes",
        ], result["deliveries"])
        _insert_rows(conn, "duplicate_deliveries", [
            "duplicate_id", "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "payload_bytes", "arrival_time_ms", "attempt", "duplicate_type",
            "receiver_next_seq", "window_start_seq", "window_end_seq",
            "suppressed_delivery", "ledger_writes", "reason",
        ], result["duplicates"])
        _insert_rows(conn, "out_of_window_records", [
            "out_of_window_id", "event_id", "send_seq", "device_id", "device_seq",
            "segment_id", "payload_bytes", "arrival_time_ms", "attempt",
            "receiver_next_seq", "window_start_seq", "window_end_seq", "window_size",
            "action", "reason",
        ], result["out_of_window"])

        receiver_rows = []
        for row in result["receiver_events"]:
            receiver_rows.append({
                "time_ms": row.get("time_ms"),
                "event_id": row.get("event_id"),
                "device_id": row.get("device_id"),
                "device_seq": row.get("device_seq"),
                "attempt": row.get("attempt"),
                "action": row.get("action"),
                "payload_json": json.dumps(row, ensure_ascii=False, sort_keys=True),
            })
        _insert_rows(conn, "receiver_events", [
            "time_ms", "event_id", "device_id", "device_seq", "attempt", "action", "payload_json",
        ], receiver_rows)

        _insert_rows(conn, "segment_outcomes", [
            "event_id", "send_seq", "device_id", "device_seq", "segment_id", "scenario_tag",
            "status", "trigger_basis", "trigger_history", "first_send_time_ms",
            "last_send_time_ms", "first_delivery_time_ms", "delivery_attempt",
            "send_attempt_count", "retransmit_count", "timeout_count",
            "fast_retrans_count", "max_dup_ack_count", "duplicate_arrival_count",
            "out_of_window_count", "failure_reason",
        ], result["segment_outcomes"])
        _insert_rows(conn, "sequence_comparison", [
            "event_id", "send_seq", "device_id", "device_seq", "segment_id",
            "original_send_order", "original_device_seq", "payload_bytes",
            "original_send_time_ms", "delivered_to_ledger", "restored_delivery_time_ms",
            "restored_order_stream", "duplicate_arrival_count", "out_of_window_count",
            "comparison_result", "ledger_duplicate_write",
        ], result["sequence_comparison"])

        throughput_rows = [result["throughput"]["overall"], *result["throughput"]["by_device"], *result["throughput"]["by_segment"]]
        _insert_rows(conn, "throughput_summary", [
            "scope_type", "scope_id", "event_count", "unique_delivered_count",
            "first_send_bytes", "retransmit_bytes", "total_sent_bytes", "lost_attempt_bytes",
            "delivered_unique_payload_bytes", "duplicate_arrival_bytes",
            "out_of_window_bytes", "extra_retransmit_bytes", "sender_active_span_ms",
            "receiver_delivery_span_ms", "observation_span_ms", "sender_throughput_Bps",
            "receiver_delivery_throughput_Bps", "end_to_end_goodput_Bps",
            "payload_efficiency", "first_payload_share_of_wire",
            "retransmit_overhead_ratio", "retransmit_overhead_percent",
        ], throughput_rows)
        conn.commit()
        return path
    finally:
        conn.close()


def write_attribution_tables(db_path: Path | str, attribution: dict[str, Any]) -> None:
    path = Path(db_path)
    conn = sqlite3.connect(path)
    try:
        conn.executescript(
            """
            DROP TABLE IF EXISTS attribution_findings;
            DROP TABLE IF EXISTS attribution_summary;
            DROP TABLE IF EXISTS verification_checks;
            DROP TABLE IF EXISTS recommendations;
            CREATE TABLE attribution_findings (
                finding_id TEXT PRIMARY KEY, anomaly_type TEXT, event_id TEXT,
                device_id TEXT, device_seq INTEGER, record_ref TEXT,
                root_cause_code TEXT, root_cause_zh TEXT, evidence TEXT,
                recommendation_code TEXT
            );
            CREATE TABLE attribution_summary (
                cause_code TEXT PRIMARY KEY, cause_zh TEXT, retrans_count INTEGER,
                missing_count INTEGER, duplicate_count INTEGER, out_of_window_count INTEGER,
                affected_events_json TEXT, recommendation TEXT
            );
            CREATE TABLE verification_checks (
                check_name TEXT PRIMARY KEY, passed INTEGER, detail TEXT
            );
            CREATE TABLE recommendations (
                recommendation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                priority TEXT, target TEXT, action TEXT, config_patch_json TEXT, evidence TEXT
            );
            """
        )
        _insert_rows(conn, "attribution_findings", [
            "finding_id", "anomaly_type", "event_id", "device_id", "device_seq",
            "record_ref", "root_cause_code", "root_cause_zh", "evidence",
            "recommendation_code",
        ], attribution["findings"], json_columns=("evidence",))
        for summary in attribution["summary"]:
            conn.execute(
                "INSERT INTO attribution_summary(cause_code, cause_zh, retrans_count, "
                "missing_count, duplicate_count, out_of_window_count, affected_events_json, recommendation) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    summary["cause_code"], summary["cause_zh"], summary["retrans_count"],
                    summary["missing_count"], summary["duplicate_count"],
                    summary["out_of_window_count"],
                    json.dumps(summary["affected_events"], ensure_ascii=False, sort_keys=True),
                    summary["recommendation"],
                ),
            )
        for check in attribution["verification"]:
            conn.execute(
                "INSERT INTO verification_checks(check_name, passed, detail) VALUES (?, ?, ?)",
                (check["name"], 1 if check["passed"] else 0, check["detail"]),
            )
        for recommendation in attribution["recommendations"]:
            conn.execute(
                "INSERT INTO recommendations(priority, target, action, config_patch_json, evidence) "
                "VALUES (?, ?, ?, ?, ?)",
                (
                    recommendation["priority"], recommendation["target"], recommendation["action"],
                    json.dumps(recommendation.get("config_patch", {}), ensure_ascii=False, sort_keys=True),
                    recommendation.get("evidence", ""),
                ),
            )
        conn.commit()
    finally:
        conn.close()
