"""SQLite persistence and cycle-level trace queries."""

from __future__ import annotations
import json
import sqlite3
from pathlib import Path
from typing import Any


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False)


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS run_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS threshold_versions (
    version TEXT PRIMARY KEY,
    effective_cycle_index INTEGER NOT NULL,
    config_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS cycle_alignment (
    link_id TEXT NOT NULL,
    cycle_index INTEGER NOT NULL,
    cycle_id TEXT NOT NULL,
    logical_time TEXT,
    pair_state TEXT NOT NULL,
    missing_direction TEXT,
    included_in_window_stats INTEGER NOT NULL,
    uplink_record_id TEXT,
    downlink_record_id TEXT,
    uplink_json TEXT,
    downlink_json TEXT,
    duplicate_resolution_json TEXT,
    PRIMARY KEY (link_id, cycle_index)
);

CREATE TABLE IF NOT EXISTS segments (
    segment_id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL,
    segment_index INTEGER NOT NULL,
    start_cycle_index INTEGER NOT NULL,
    end_cycle_index INTEGER NOT NULL,
    segment_key TEXT NOT NULL,
    label TEXT NOT NULL,
    segment_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS windows (
    window_id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL,
    window_index INTEGER NOT NULL,
    start_cycle_index INTEGER NOT NULL,
    end_cycle_index INTEGER NOT NULL,
    start_logical_time TEXT,
    end_logical_time TEXT,
    grade TEXT NOT NULL,
    degradation_direction TEXT NOT NULL,
    severity_rank INTEGER NOT NULL,
    cross_segment_window INTEGER NOT NULL,
    cross_config_change INTEGER NOT NULL,
    uplink_mean_latency_ms REAL,
    uplink_loss_rate REAL,
    uplink_mean_jitter_ms REAL,
    downlink_mean_latency_ms REAL,
    downlink_loss_rate REAL,
    downlink_mean_jitter_ms REAL,
    window_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS window_partitions (
    partition_id TEXT PRIMARY KEY,
    window_id TEXT NOT NULL,
    link_id TEXT NOT NULL,
    partition_index INTEGER NOT NULL,
    start_cycle_index INTEGER NOT NULL,
    end_cycle_index INTEGER NOT NULL,
    config_version TEXT NOT NULL,
    segment_id TEXT,
    grade TEXT NOT NULL,
    direction TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    evaluation_json TEXT,
    partition_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS degradation_intervals (
    interval_id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL,
    attribution_type TEXT NOT NULL,
    attribution_label TEXT NOT NULL,
    degradation_direction TEXT NOT NULL,
    confidence TEXT NOT NULL,
    start_window_id TEXT NOT NULL,
    end_window_id TEXT NOT NULL,
    window_count INTEGER NOT NULL,
    start_cycle_index INTEGER NOT NULL,
    end_cycle_index INTEGER NOT NULL,
    start_logical_time TEXT,
    end_logical_time TEXT,
    duration_cycles INTEGER NOT NULL,
    duration_minutes REAL NOT NULL,
    worst_grade TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    attribution_basis_json TEXT NOT NULL,
    interval_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS maintenance_actions (
    action_id TEXT PRIMARY KEY,
    link_id TEXT NOT NULL,
    rank INTEGER NOT NULL,
    priority TEXT NOT NULL,
    priority_score REAL NOT NULL,
    title TEXT NOT NULL,
    summary TEXT NOT NULL,
    merged_interval_ids_json TEXT NOT NULL,
    action_items_json TEXT NOT NULL,
    ranking_basis_json TEXT NOT NULL,
    action_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS rejection_records (
    rejection_id INTEGER PRIMARY KEY AUTOINCREMENT,
    stage TEXT,
    record_id TEXT,
    line_number INTEGER,
    business_key TEXT,
    link_id TEXT,
    cycle_id TEXT,
    reason_code TEXT,
    reason TEXT
);

CREATE INDEX IF NOT EXISTS idx_windows_link_cycle
    ON windows(link_id, start_cycle_index, end_cycle_index);
CREATE INDEX IF NOT EXISTS idx_intervals_link_cycle
    ON degradation_intervals(link_id, start_cycle_index, end_cycle_index);
CREATE INDEX IF NOT EXISTS idx_partitions_window ON window_partitions(window_id);
CREATE INDEX IF NOT EXISTS idx_rejections_record ON rejection_records(record_id);
"""


def write_database(db_path: str | Path, result: dict[str, Any]) -> Path:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()

    connection = sqlite3.connect(path)
    try:
        connection.executescript(SCHEMA_SQL)
        config = result.get("config", {})
        connection.executemany(
            "INSERT INTO run_meta(key, value) VALUES (?, ?)",
            [
                ("schema_version", str(config.get("schema_version", "1.0"))),
                ("seed", str(config.get("seed", ""))),
                ("input_dir", str(result.get("input_dir", ""))),
                ("output_dir", str(result.get("output_dir", ""))),
                ("window_cycles", str(config.get("window", {}).get("window_cycles", ""))),
                ("step_cycles", str(config.get("window", {}).get("step_cycles", ""))),
                ("result_summary", _dumps(result.get("summary", {}))),
            ],
        )

        for version in config.get("threshold_versions", []):
            connection.execute(
                "INSERT INTO threshold_versions(version, effective_cycle_index, config_json) VALUES (?, ?, ?)",
                (version["version"], int(version["effective_cycle_index"]), _dumps(version)),
            )

        for cycle in result["alignment"]["cycles"]:
            uplink = cycle.get("uplink")
            downlink = cycle.get("downlink")
            connection.execute(
                """
                INSERT INTO cycle_alignment(
                    link_id, cycle_index, cycle_id, logical_time, pair_state,
                    missing_direction, included_in_window_stats, uplink_record_id,
                    downlink_record_id, uplink_json, downlink_json, duplicate_resolution_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cycle["link_id"],
                    int(cycle["cycle_index"]),
                    cycle["cycle_id"],
                    cycle.get("logical_time"),
                    cycle["pair_state"],
                    cycle.get("missing_direction"),
                    1 if cycle.get("included_in_window_stats") else 0,
                    uplink.get("record_id") if uplink else None,
                    downlink.get("record_id") if downlink else None,
                    _dumps(uplink) if uplink else None,
                    _dumps(downlink) if downlink else None,
                    _dumps(cycle.get("duplicate_resolution", {})),
                ),
            )

        for segments in result["segments"].values():
            for segment in segments:
                connection.execute(
                    """
                    INSERT INTO segments(
                        segment_id, link_id, segment_index, start_cycle_index,
                        end_cycle_index, segment_key, label, segment_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        segment["segment_id"],
                        segment["link_id"],
                        int(segment["segment_index"]),
                        int(segment["start_cycle_index"]),
                        int(segment["end_cycle_index"]),
                        segment["segment_key"],
                        segment["label"],
                        _dumps(segment),
                    ),
                )

        for window in result["windows"]:
            ul = window["window_metrics"]["uplink"] or {}
            dl = window["window_metrics"]["downlink"] or {}
            connection.execute(
                """
                INSERT INTO windows(
                    window_id, link_id, window_index, start_cycle_index, end_cycle_index,
                    start_logical_time, end_logical_time, grade, degradation_direction,
                    severity_rank, cross_segment_window, cross_config_change,
                    uplink_mean_latency_ms, uplink_loss_rate, uplink_mean_jitter_ms,
                    downlink_mean_latency_ms, downlink_loss_rate, downlink_mean_jitter_ms,
                    window_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    window["window_id"],
                    window["link_id"],
                    int(window["window_index"]),
                    int(window["start_cycle_index"]),
                    int(window["end_cycle_index"]),
                    window.get("start_logical_time"),
                    window.get("end_logical_time"),
                    window["grade"],
                    window["degradation_direction"],
                    int(window["severity_rank"]),
                    1 if window["cross_segment_window"] else 0,
                    1 if window["cross_config_change"] else 0,
                    ul.get("mean_latency_ms"),
                    ul.get("loss_rate"),
                    ul.get("mean_jitter_ms"),
                    dl.get("mean_latency_ms"),
                    dl.get("loss_rate"),
                    dl.get("mean_jitter_ms"),
                    _dumps(window),
                ),
            )
            for partition in window["partitions"]:
                connection.execute(
                    """
                    INSERT INTO window_partitions(
                        partition_id, window_id, link_id, partition_index,
                        start_cycle_index, end_cycle_index, config_version, segment_id,
                        grade, direction, metrics_json, evaluation_json, partition_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        partition["partition_id"],
                        window["window_id"],
                        window["link_id"],
                        int(partition["partition_index"]),
                        int(partition["start_cycle_index"]),
                        int(partition["end_cycle_index"]),
                        partition["config_version"],
                        partition.get("segment", {}).get("segment_id") if partition.get("segment") else None,
                        partition["grade"],
                        partition["direction"],
                        _dumps(partition["metrics"]),
                        _dumps(
                            {
                                "uplink": partition.get("uplink_evaluation"),
                                "downlink": partition.get("downlink_evaluation"),
                            }
                        ),
                        _dumps(partition),
                    ),
                )

        for interval in result["intervals"]:
            connection.execute(
                """
                INSERT INTO degradation_intervals(
                    interval_id, link_id, attribution_type, attribution_label,
                    degradation_direction, confidence, start_window_id, end_window_id,
                    window_count, start_cycle_index, end_cycle_index,
                    start_logical_time, end_logical_time, duration_cycles,
                    duration_minutes, worst_grade, evidence_json,
                    attribution_basis_json, interval_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    interval["interval_id"],
                    interval["link_id"],
                    interval["attribution_type"],
                    interval["attribution_label"],
                    interval["degradation_direction"],
                    interval["confidence"],
                    interval["start_window_id"],
                    interval["end_window_id"],
                    int(interval["window_count"]),
                    int(interval["start_cycle_index"]),
                    int(interval["end_cycle_index"]),
                    interval.get("start_logical_time"),
                    interval.get("end_logical_time"),
                    int(interval["duration_cycles"]),
                    float(interval["duration_minutes"]),
                    interval["worst_grade"],
                    _dumps(interval["evidence"]),
                    _dumps(interval["attribution_basis"]),
                    _dumps(interval),
                ),
            )

        for action in result["maintenance"]["actions"]:
            connection.execute(
                """
                INSERT INTO maintenance_actions(
                    action_id, link_id, rank, priority, priority_score, title, summary,
                    merged_interval_ids_json, action_items_json, ranking_basis_json, action_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    action["action_id"],
                    action["link_id"],
                    int(action["rank"]),
                    action["priority"],
                    float(action["priority_score"]),
                    action["title"],
                    action["summary"],
                    _dumps(action["merged_interval_ids"]),
                    _dumps(action["action_items"]),
                    _dumps(action["ranking_basis"]),
                    _dumps(action),
                ),
            )

        for rejection in result["validation"]["rejections"]:
            connection.execute(
                """
                INSERT INTO rejection_records(
                    stage, record_id, line_number, business_key, link_id, cycle_id,
                    reason_code, reason
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    rejection.get("stage"),
                    rejection.get("record_id"),
                    rejection.get("line_number"),
                    rejection.get("business_key"),
                    rejection.get("link_id"),
                    rejection.get("cycle_id"),
                    rejection.get("reason_code"),
                    rejection.get("reason"),
                ),
            )

        connection.commit()
    finally:
        connection.close()
    return path


def _load_json(value: str | None, default: Any = None) -> Any:
    if value is None:
        return default
    return json.loads(value)


def query_cycle(
    db_path: str | Path,
    link_id: str,
    cycle_id: str | None = None,
    cycle_index: int | None = None,
) -> dict[str, Any]:
    """Trace all windows, intervals and maintenance evidence for one cycle."""
    path = Path(db_path)
    if not path.exists():
        return {"found": False, "link_id": link_id, "message": f"数据库不存在: {path}"}

    if cycle_index is None and cycle_id is not None:
        digits = "".join(chardigit for chardigit in str(cycle_id) if chardigit.isdigit())
        cycle_index = int(digits) if digits else None

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        cycle_row = None
        if cycle_index is not None:
            cycle_row = connection.execute(
                "SELECT * FROM cycle_alignment WHERE link_id=? AND cycle_index=?",
                (link_id, int(cycle_index)),
            ).fetchone()
        if cycle_row is None and cycle_id is not None:
            cycle_row = connection.execute(
                "SELECT * FROM cycle_alignment WHERE link_id=? AND cycle_id=?",
                (link_id, cycle_id),
            ).fetchone()
        if cycle_row is None:
            return {
                "found": False,
                "link_id": link_id,
                "cycle_id": cycle_id,
                "cycle_index": cycle_index,
                "message": "未找到该链路与探测周期的对齐记录",
            }

        resolved_cycle_index = int(cycle_row["cycle_index"])
        window_rows = connection.execute(
            """
            SELECT window_json FROM windows
            WHERE link_id=? AND start_cycle_index <= ? AND end_cycle_index >= ?
            ORDER BY window_index
            """,
            (link_id, resolved_cycle_index, resolved_cycle_index),
        ).fetchall()
        windows = [_load_json(row["window_json"]) for row in window_rows]

        interval_rows = connection.execute(
            """
            SELECT interval_json FROM degradation_intervals
            WHERE link_id=? AND start_cycle_index <= ? AND end_cycle_index >= ?
            ORDER BY start_cycle_index
            """,
            (link_id, resolved_cycle_index, resolved_cycle_index),
        ).fetchall()
        intervals = [_load_json(row["interval_json"]) for row in interval_rows]
        interval_ids = {interval["interval_id"] for interval in intervals}

        action_rows = connection.execute(
            "SELECT action_json FROM maintenance_actions WHERE link_id=? ORDER BY rank",
            (link_id,),
        ).fetchall()
        all_actions = [_load_json(row["action_json"]) for row in action_rows]
        linked_actions = [
            action
            for action in all_actions
            if interval_ids.intersection(set(action.get("merged_interval_ids", [])))
        ]

        cycle_detail = {
            "link_id": cycle_row["link_id"],
            "cycle_index": cycle_row["cycle_index"],
            "cycle_id": cycle_row["cycle_id"],
            "logical_time": cycle_row["logical_time"],
            "pair_state": cycle_row["pair_state"],
            "missing_direction": cycle_row["missing_direction"],
            "included_in_window_stats": bool(cycle_row["included_in_window_stats"]),
            "uplink_record_id": cycle_row["uplink_record_id"],
            "downlink_record_id": cycle_row["downlink_record_id"],
            "uplink_sample": _load_json(cycle_row["uplink_json"]),
            "downlink_sample": _load_json(cycle_row["downlink_json"]),
            "duplicate_resolution": _load_json(cycle_row["duplicate_resolution_json"], {}),
        }

        has_degradation = bool(intervals)
        return {
            "found": True,
            "link_id": link_id,
            "cycle": cycle_detail,
            "windows": windows,
            "degradation_intervals": intervals,
            "maintenance_actions": linked_actions,
            "has_degradation": has_degradation,
            "message": (
                f"周期 {cycle_row['cycle_id']} 命中 {len(intervals)} 个劣化区间，"
                f"关联 {len(linked_actions)} 条维护优先级条目"
                if has_degradation
                else f"周期 {cycle_row['cycle_id']} 无劣化记录：未命中任何劣化区间归因"
            ),
        }
    finally:
        connection.close()


def query_interval(db_path: str | Path, interval_id: str) -> dict[str, Any]:
    path = Path(db_path)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        row = connection.execute(
            "SELECT interval_json FROM degradation_intervals WHERE interval_id=?",
            (interval_id,),
        ).fetchone()
        if row is None:
            return {"found": False, "interval_id": interval_id, "message": "未找到劣化区间"}
        interval = _load_json(row["interval_json"])
        action_row = connection.execute(
            "SELECT action_json FROM maintenance_actions WHERE merged_interval_ids_json LIKE ?",
            (f'%"{interval_id}"%',),
        ).fetchone()
        action = _load_json(action_row["action_json"]) if action_row else None
        return {"found": True, "interval": interval, "maintenance_action": action}
    finally:
        connection.close()
