import sqlite3
from typing import Any


class ReconciliationError(RuntimeError):
    def __init__(self, mismatches: list[dict[str, Any]]):
        self.mismatches = mismatches
        details = "; ".join(
            f"{item.get('shard_key')}:{item.get('metric')} stored={item.get('stored')} recomputed={item.get('recomputed')}"
            for item in mismatches
        )
        super().__init__(f"汇总复算不一致: {details}")


SUMMARY_METRICS = [
    "request_total",
    "success_count",
    "duplicate_blocked_count",
    "switch_collision_blocked_count",
    "qualification_rejected_count",
    "ownership_rejected_count",
    "accepted_count",
    "pending_count",
    "failed_count",
    "unowned_duration_seconds",
    "observed_duration_seconds",
    "timeline_segment_count",
]


def recompute_summary_from_db(conn: sqlite3.Connection) -> dict[str, dict[str, int]]:
    decision_stats: dict[str, dict[str, int]] = {}
    for row in conn.execute(
        """
        SELECT shard_key,
               COUNT(*) AS request_total,
               SUM(CASE WHEN decision = 'ADMITTED' THEN 1 ELSE 0 END) AS accepted_count,
               SUM(CASE WHEN decision = 'DUPLICATE_BLOCKED' THEN 1 ELSE 0 END) AS duplicate_blocked_count,
               SUM(CASE WHEN decision = 'SWITCH_LOSER_BLOCKED' THEN 1 ELSE 0 END) AS switch_collision_blocked_count,
               SUM(CASE WHEN decision = 'OWNERSHIP_REJECTED' THEN 1 ELSE 0 END) AS ownership_rejected_count,
               SUM(CASE WHEN decision = 'ADMITTED' AND exec_status = 'pending' THEN 1 ELSE 0 END) AS pending_count,
               SUM(CASE WHEN decision = 'ADMITTED' AND exec_status = 'failed' THEN 1 ELSE 0 END) AS failed_count
        FROM request_decisions
        GROUP BY shard_key
        """
    ):
        stats = dict(row)
        stats["qualification_rejected_count"] = (
            stats["ownership_rejected_count"] + stats["switch_collision_blocked_count"]
        )
        decision_stats[row["shard_key"]] = stats

    execution_stats: dict[str, int] = {}
    for row in conn.execute(
        "SELECT shard_key, COUNT(*) AS success_count FROM confirmed_executions GROUP BY shard_key"
    ):
        execution_stats[row["shard_key"]] = int(row["success_count"])

    timeline_stats: dict[str, dict[str, int]] = {}
    for row in conn.execute(
        """
        SELECT shard_key,
               COUNT(*) AS timeline_segment_count,
               COALESCE(SUM(CASE WHEN state = 'unowned'
                                 THEN segment_end - segment_start ELSE 0 END), 0) AS unowned_duration_seconds,
               COALESCE(SUM(segment_end - segment_start), 0) AS observed_duration_seconds
        FROM ownership_timeline
        WHERE segment_end IS NOT NULL
        GROUP BY shard_key
        """
    ):
        timeline_stats[row["shard_key"]] = {
            "timeline_segment_count": int(row["timeline_segment_count"]),
            "unowned_duration_seconds": int(row["unowned_duration_seconds"]),
            "observed_duration_seconds": int(row["observed_duration_seconds"]),
        }

    shard_keys = sorted(
        set(decision_stats) | set(execution_stats) | set(timeline_stats)
    )
    expected: dict[str, dict[str, int]] = {}
    for shard_key in shard_keys:
        stats = decision_stats.get(shard_key, {})
        timeline = timeline_stats.get(shard_key, {})
        expected[shard_key] = {
            "request_total": int(stats.get("request_total", 0)),
            "success_count": int(execution_stats.get(shard_key, 0)),
            "duplicate_blocked_count": int(stats.get("duplicate_blocked_count", 0)),
            "switch_collision_blocked_count": int(stats.get("switch_collision_blocked_count", 0)),
            "qualification_rejected_count": int(stats.get("qualification_rejected_count", 0)),
            "ownership_rejected_count": int(stats.get("ownership_rejected_count", 0)),
            "accepted_count": int(stats.get("accepted_count", 0)),
            "pending_count": int(stats.get("pending_count", 0)),
            "failed_count": int(stats.get("failed_count", 0)),
            "unowned_duration_seconds": int(timeline.get("unowned_duration_seconds", 0)),
            "observed_duration_seconds": int(timeline.get("observed_duration_seconds", 0)),
            "timeline_segment_count": int(timeline.get("timeline_segment_count", 0)),
        }

    expected["__ALL__"] = {
        metric: sum(row[metric] for shard, row in expected.items() if shard != "__ALL__")
        for metric in SUMMARY_METRICS
    }
    return expected


def collect_reconciliation_mismatches(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    expected = recompute_summary_from_db(conn)
    stored_rows = conn.execute("SELECT * FROM summary").fetchall()
    stored = {row["shard_key"]: dict(row) for row in stored_rows}
    mismatches: list[dict[str, Any]] = []

    for shard_key, expected_metrics in expected.items():
        stored_row = stored.get(shard_key)
        if stored_row is None:
            mismatches.append(
                {
                    "shard_key": shard_key,
                    "metric": "summary_row",
                    "stored": None,
                    "recomputed": "missing",
                    "detail": "summary 表缺少分片汇总行",
                }
            )
            continue
        for metric in SUMMARY_METRICS:
            actual = int(stored_row[metric])
            wanted = int(expected_metrics[metric])
            if actual != wanted:
                mismatches.append(
                    {
                        "shard_key": shard_key,
                        "metric": metric,
                        "stored": actual,
                        "recomputed": wanted,
                        "detail": "summary 与裁决/回执/时间线复算结果不一致",
                    }
                )

    for shard_key in stored:
        if shard_key not in expected:
            mismatches.append(
                {
                    "shard_key": shard_key,
                    "metric": "summary_row",
                    "stored": "present",
                    "recomputed": "absent",
                    "detail": "summary 存在无法由基础记录复算的分片",
                }
            )

    blocked_join = conn.execute(
        """
        SELECT d.request_id, d.decision, i.request_id AS interception_id
        FROM request_decisions d
        LEFT JOIN interceptions i ON i.request_id = d.request_id
        WHERE d.decision IN ('DUPLICATE_BLOCKED', 'SWITCH_LOSER_BLOCKED', 'OWNERSHIP_REJECTED')
        AND i.request_id IS NULL
        """
    ).fetchall()
    for row in blocked_join:
        mismatches.append(
            {
                "shard_key": None,
                "metric": "interception_record",
                "stored": None,
                "recomputed": row["request_id"],
                "detail": f"裁决 {row['decision']} 缺少拦截清单记录",
            }
        )

    duplicate_first = conn.execute(
        """
        SELECT d.request_id, d.idempotency_key, d.first_receipt_no,
               k.first_receipt_no AS key_receipt_no
        FROM request_decisions d
        JOIN idempotency_keys k ON k.idempotency_key = d.idempotency_key
        WHERE d.decision = 'DUPLICATE_BLOCKED'
          AND d.first_receipt_no != k.first_receipt_no
        """
    ).fetchall()
    for row in duplicate_first:
        mismatches.append(
            {
                "shard_key": None,
                "metric": "duplicate_first_receipt",
                "stored": row["first_receipt_no"],
                "recomputed": row["key_receipt_no"],
                "detail": f"重复请求 {row['request_id']} 的首次执行回执与幂等集合不一致",
            }
        )

    timeline_rows = conn.execute(
        """
        SELECT shard_key, segment_start, segment_end, trigger_event_id
        FROM ownership_timeline
        ORDER BY shard_key, segment_start, timeline_id
        """
    ).fetchall()
    by_shard: dict[str, list[sqlite3.Row]] = {}
    for row in timeline_rows:
        by_shard.setdefault(row["shard_key"], []).append(row)
    for shard_key, rows in by_shard.items():
        for row in rows:
            if row["segment_end"] is None or not row["trigger_event_id"]:
                mismatches.append(
                    {
                        "shard_key": shard_key,
                        "metric": "timeline_completeness",
                        "stored": row["segment_end"],
                        "recomputed": "closed_with_trigger",
                        "detail": "时间线段缺少结束时刻或触发事件",
                    }
                )
        for previous, current in zip(rows, rows[1:]):
            if previous["segment_end"] != current["segment_start"]:
                mismatches.append(
                    {
                        "shard_key": shard_key,
                        "metric": "timeline_continuity",
                        "stored": previous["segment_end"],
                        "recomputed": current["segment_start"],
                        "detail": "归属时间线相邻片段不连续",
                    }
                )

    return mismatches


def assert_reconciled(conn: sqlite3.Connection) -> None:
    mismatches = collect_reconciliation_mismatches(conn)
    if mismatches:
        raise ReconciliationError(mismatches)
