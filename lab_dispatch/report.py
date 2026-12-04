import sqlite3
from typing import Any, Sequence


def format_table(rows: Sequence[sqlite3.Row | dict[str, Any]], columns: Sequence[str] | None = None, limit: int | None = None) -> str:
    items = list(rows)
    if limit is not None:
        items = items[:limit]
    if not items:
        return "(无记录)"
    if columns is None:
        columns = list(items[0].keys()) if isinstance(items[0], sqlite3.Row) else list(items[0].keys())

    def value(row: sqlite3.Row | dict[str, Any], column: str) -> str:
        if isinstance(row, sqlite3.Row):
            raw = row[column]
        else:
            raw = row.get(column)
        if raw is None:
            return ""
        if isinstance(raw, bool):
            return "1" if raw else "0"
        return str(raw)

    headers = list(columns)
    widths = {column: len(column) for column in headers}
    for row in items:
        for column in headers:
            widths[column] = max(widths[column], len(value(row, column)))
    separator = " | "
    header_line = separator.join(column.ljust(widths[column]) for column in headers)
    border_line = separator.join("-" * widths[column] for column in headers)
    body_lines = [
        separator.join(value(row, column).ljust(widths[column]) for column in headers)
        for row in items
    ]
    return "\n".join([header_line, border_line, *body_lines])


def render_text_report(conn: sqlite3.Connection) -> str:
    lines: list[str] = []
    lines.append("=" * 78)
    lines.append("污水化验室补传调度 · 裁决内核回看报告")
    lines.append("=" * 78)

    meta = {row["key"]: row["value"] for row in conn.execute("SELECT key, value FROM meta")}
    lines.append(f"配置: {meta.get('config_path', '')}")
    lines.append(f"种子: {meta.get('seed', '')}  观察区间: [{meta.get('observation_start', '')}, {meta.get('observation_end', '')})")
    lines.append(f"持久化时间(UTC): {meta.get('persisted_at_utc', '')}")

    rejection_rows = conn.execute(
        "SELECT line_no, reasons_json, raw_row_json FROM task_rejections ORDER BY line_no"
    ).fetchall()
    lines.append("")
    lines.append(f"一、任务清单拒绝条目（{len(rejection_rows)} 条）")
    if rejection_rows:
        for row in rejection_rows:
            lines.append(f"  行 {row['line_no']}: {row['reasons_json']}")
    else:
        lines.append("  无")

    lines.append("")
    lines.append("二、分片汇总（可由裁决表、回执表与时间线复算）")
    summary_rows = conn.execute(
        """
        SELECT shard_key, request_total, success_count, duplicate_blocked_count,
               switch_collision_blocked_count, qualification_rejected_count,
               unowned_duration_seconds, timeline_segment_count
        FROM summary ORDER BY shard_key
        """
    ).fetchall()
    lines.append(
        format_table(
            summary_rows,
            [
                "shard_key", "request_total", "success_count", "duplicate_blocked_count",
                "switch_collision_blocked_count", "qualification_rejected_count",
                "unowned_duration_seconds", "timeline_segment_count",
            ],
        )
    )

    lines.append("")
    lines.append("三、当前主属")
    current_rows = conn.execute(
        """
        SELECT shard_key, state, node_id, lease_generation, lease_id, reason_code, reason_time
        FROM ownership_current ORDER BY shard_key
        """
    ).fetchall()
    lines.append(
        format_table(
            current_rows,
            ["shard_key", "state", "node_id", "lease_generation", "lease_id", "reason_code", "reason_time"],
        )
    )

    lines.append("")
    lines.append("四、主属归属时间线")
    timeline_rows = conn.execute(
        """
        SELECT shard_key, segment_start, segment_end, state, node_id, lease_generation,
               previous_node_id, change_time, trigger_event_id, reason_code
        FROM ownership_timeline
        ORDER BY shard_key, segment_start, timeline_id
        """
    ).fetchall()
    lines.append(
        format_table(
            timeline_rows,
            [
                "shard_key", "segment_start", "segment_end", "state", "node_id",
                "lease_generation", "previous_node_id", "change_time",
                "trigger_event_id", "reason_code",
            ],
        )
    )

    lines.append("")
    lines.append("五、拦截清单")
    interception_rows = conn.execute(
        """
        SELECT request_id, shard_key, request_time, submit_node_id, interception_type,
               reason_code, switch_window_start, switch_window_end, winner_node_id
        FROM interceptions
        ORDER BY request_time, request_id
        """
    ).fetchall()
    lines.append(
        format_table(
            interception_rows,
            [
                "request_id", "shard_key", "request_time", "submit_node_id",
                "interception_type", "reason_code", "switch_window_start",
                "switch_window_end", "winner_node_id",
            ],
        )
    )

    lines.append("")
    lines.append("六、已确认幂等执行集合")
    key_rows = conn.execute(
        """
        SELECT idempotency_key, shard_key, first_request_id, first_node_id, first_time,
               first_receipt_no
        FROM idempotency_keys
        ORDER BY first_time, idempotency_key
        """
    ).fetchall()
    lines.append(
        format_table(
            key_rows,
            ["idempotency_key", "shard_key", "first_request_id", "first_node_id", "first_time", "first_receipt_no"],
        )
    )

    verification_row = conn.execute(
        "SELECT status, independent_mismatch_count, truth_mismatch_count FROM verification_runs "
        "ORDER BY run_id DESC LIMIT 1"
    ).fetchone()
    lines.append("")
    lines.append("七、最近验收")
    if verification_row is None:
        lines.append("尚未执行 verify。")
    else:
        lines.append(
            f"状态={verification_row['status']} 独立核算不一致="
            f"{verification_row['independent_mismatch_count']} 生成器真值不一致="
            f"{verification_row['truth_mismatch_count']}"
        )

    return "\n".join(lines) + "\n"
