"""SQLite 持久化：健康状态表 + 版本化门禁快照（首次运行自动建表）。"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Optional


class SnapshotVersionError(RuntimeError):
    """快照整体替换时版本号没有单调递增。"""


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS terminals (
    terminal_id TEXT PRIMARY KEY,
    project_id TEXT NOT NULL,
    project_name TEXT,
    site TEXT,
    firmware TEXT
);
CREATE TABLE IF NOT EXISTS instances (
    instance_id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,
    name TEXT,
    start_time INTEGER,
    start_iso TEXT
);
CREATE TABLE IF NOT EXISTS raw_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    row_no INTEGER NOT NULL,
    local_row_no INTEGER,
    parse_status TEXT NOT NULL,
    terminal_id TEXT,
    instance_id TEXT,
    logical_time INTEGER,
    detail TEXT,
    raw_json TEXT NOT NULL,
    UNIQUE(batch_id, row_no)
);
CREATE TABLE IF NOT EXISTS observations (
    uid TEXT PRIMARY KEY,
    row_no INTEGER NOT NULL,
    batch_id TEXT,
    terminal_id TEXT NOT NULL,
    project_id TEXT NOT NULL,
    instance_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    firmware TEXT NOT NULL,
    response_code INTEGER NOT NULL,
    latency_ms REAL NOT NULL,
    is_timeout INTEGER NOT NULL,
    result TEXT NOT NULL,
    source_firmware_family TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS dedup_groups (
    instance_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    group_size INTEGER NOT NULL,
    conflict INTEGER NOT NULL,
    kept_uid TEXT NOT NULL,
    kept_row_no INTEGER NOT NULL,
    summary_json TEXT NOT NULL,
    PRIMARY KEY (instance_id, logical_time)
);
CREATE TABLE IF NOT EXISTS dropped_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    instance_id TEXT NOT NULL,
    logical_time INTEGER NOT NULL,
    row_no INTEGER NOT NULL,
    terminal_id TEXT,
    firmware TEXT,
    kept_row_no INTEGER,
    reason TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS normalization_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    row_no INTEGER NOT NULL,
    batch_id TEXT,
    terminal_id TEXT,
    project_id TEXT,
    instance_id TEXT,
    firmware TEXT,
    reasons_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS window_stats (
    instance_id TEXT NOT NULL,
    eval_time INTEGER NOT NULL,
    window_json TEXT NOT NULL,
    boundaries_json TEXT NOT NULL,
    PRIMARY KEY (instance_id, eval_time)
);
CREATE TABLE IF NOT EXISTS grades (
    instance_id TEXT NOT NULL,
    eval_time INTEGER NOT NULL,
    grade TEXT NOT NULL,
    grade_rank INTEGER NOT NULL,
    threshold_version TEXT,
    detail_json TEXT NOT NULL,
    PRIMARY KEY (instance_id, eval_time)
);
CREATE TABLE IF NOT EXISTS gate_decisions (
    instance_id TEXT PRIMARY KEY,
    verdict TEXT NOT NULL,
    started_at INTEGER,
    deadline INTEGER,
    released_at INTEGER,
    wait_remaining_seconds INTEGER,
    self_grade_at_eval TEXT,
    reasons_json TEXT NOT NULL,
    dependencies_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    snapshot_version INTEGER
);
CREATE TABLE IF NOT EXISTS handover_requests (
    seq INTEGER PRIMARY KEY,
    request_id TEXT NOT NULL UNIQUE,
    submit_time INTEGER NOT NULL,
    target_instance TEXT NOT NULL,
    conclusion TEXT NOT NULL,
    assigned_instance TEXT,
    queue_until INTEGER,
    wait_remaining_at_submit INTEGER,
    reason TEXT NOT NULL,
    payload_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS snapshots (
    version INTEGER PRIMARY KEY,
    created_at TEXT NOT NULL,
    seed INTEGER,
    config_source TEXT,
    payload_json TEXT NOT NULL
);
"""


class Storage:
    def __init__(self, db_path: str | Path):
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL;")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def latest_snapshot_version(self) -> int:
        row = self.conn.execute("SELECT COALESCE(MAX(version), 0) AS m FROM snapshots").fetchone()
        return int(row["m"])

    def next_snapshot_version(self) -> int:
        return self.latest_snapshot_version() + 1

    def save_snapshot(self, payload: dict[str, Any], *, created_at: str,
                      seed: Optional[int] = None, config_source: Optional[str] = None) -> int:
        version = int(payload["snapshot_version"])
        current_max = self.latest_snapshot_version()
        if version <= current_max:
            raise SnapshotVersionError(
                f"快照版本号必须单调递增：待写入 v{version}，当前最大 v{current_max}"
            )
        with self.conn:
            self.conn.execute(
                "INSERT INTO snapshots(version, created_at, seed, config_source, payload_json) "
                "VALUES (?, ?, ?, ?, ?)",
                (version, created_at, seed, config_source,
                 json.dumps(payload, ensure_ascii=False)),
            )
            self.conn.execute(
                "INSERT OR REPLACE INTO meta(key, value) VALUES('latest_snapshot_version', ?)",
                (str(version),),
            )
        return version

    def latest_snapshot(self) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT payload_json FROM snapshots ORDER BY version DESC LIMIT 1"
        ).fetchone()
        if row is None:
            return None
        return json.loads(row["payload_json"])

    def get_snapshot(self, version: int) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT payload_json FROM snapshots WHERE version=?", (version,)
        ).fetchone()
        return json.loads(row["payload_json"]) if row else None

    def snapshot_versions(self) -> list[int]:
        return [int(r["version"]) for r in self.conn.execute(
            "SELECT version FROM snapshots ORDER BY version"
        ).fetchall()]

    def commit(self) -> None:
        self.conn.commit()

    def reset_working_tables(self) -> None:
        for table in (
            "terminals", "instances", "raw_records", "observations", "dedup_groups",
            "dropped_records", "normalization_errors", "window_stats", "grades",
            "gate_decisions", "handover_requests",
        ):
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()

    def upsert_terminal(self, terminal: dict[str, Any], project_name: str) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO terminals(terminal_id, project_id, project_name, site, firmware) "
            "VALUES (?, ?, ?, ?, ?)",
            (terminal["terminal_id"], terminal["project_id"], project_name,
             terminal.get("site"), terminal.get("firmware")),
        )

    def upsert_instance(self, instance: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO instances(instance_id, kind, name, start_time, start_iso) "
            "VALUES (?, ?, ?, ?, ?)",
            (instance["instance_id"], instance["kind"], instance.get("name"),
             instance.get("start_time"), instance.get("start_iso")),
        )

    def insert_raw_record(self, batch_id: str, row_no: int, local_row: int | None,
                          parse_status: str, raw: dict[str, Any], detail: str = "",
                          terminal_id: str = "", instance_id: str = "",
                          logical_time: int | None = None) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO raw_records(batch_id, row_no, local_row_no, parse_status, "
            "terminal_id, instance_id, logical_time, detail, raw_json) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (batch_id, row_no, local_row, parse_status, terminal_id, instance_id,
             logical_time, detail, json.dumps(raw, ensure_ascii=False)),
        )

    def insert_observation(self, obs) -> None:
        data = obs.to_dict()
        self.conn.execute(
            "INSERT OR REPLACE INTO observations(uid, row_no, batch_id, terminal_id, project_id, "
            "instance_id, logical_time, firmware, response_code, latency_ms, is_timeout, result, "
            "source_firmware_family, payload_json) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (obs.uid, obs.row_no, obs.batch_id, obs.terminal_id, obs.project_id,
             obs.instance_id, obs.logical_time, obs.firmware, obs.response_code,
             obs.latency_ms, int(obs.is_timeout), obs.result,
             obs.source_firmware_family, json.dumps(data, ensure_ascii=False)),
        )

    def upsert_dedup_group(self, group: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO dedup_groups(instance_id, logical_time, group_size, conflict, "
            "kept_uid, kept_row_no, summary_json) VALUES (?,?,?,?,?,?,?)",
            (group["instance_id"], group["logical_time"], group["group_size"],
             int(group["conflict"]), group["kept_uid"], group["kept_row_no"],
             json.dumps(group, ensure_ascii=False)),
        )

    def insert_dropped(self, dropped: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT INTO dropped_records(instance_id, logical_time, row_no, terminal_id, firmware, "
            "kept_row_no, reason, payload_json) VALUES (?,?,?,?,?,?,?,?)",
            (dropped["instance_id"], dropped["logical_time"], dropped["row_no"],
             dropped["terminal_id"], dropped["firmware"], dropped["kept_row_no"],
             dropped["reason"], json.dumps(dropped, ensure_ascii=False)),
        )

    def insert_error(self, err) -> None:
        self.conn.execute(
            "INSERT INTO normalization_errors(row_no, batch_id, terminal_id, project_id, "
            "instance_id, firmware, reasons_json) VALUES (?,?,?,?,?,?,?)",
            (err.row_no, err.batch_id, err.terminal_id, err.project_id, err.instance_id,
             err.firmware, json.dumps(err.reasons, ensure_ascii=False)),
        )

    def upsert_window(self, window_result: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO window_stats(instance_id, eval_time, window_json, boundaries_json) "
            "VALUES (?,?,?,?)",
            (window_result["instance_id"], window_result["eval_time"],
             json.dumps(window_result["window"], ensure_ascii=False),
             json.dumps(window_result["boundaries"], ensure_ascii=False)),
        )

    def upsert_grade(self, grade: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO grades(instance_id, eval_time, grade, grade_rank, "
            "threshold_version, detail_json) VALUES (?,?,?,?,?,?)",
            (grade["instance_id"], grade["eval_time"], grade["grade"], grade["grade_rank"],
             grade.get("threshold_version"), json.dumps(grade, ensure_ascii=False)),
        )

    def upsert_gate_decision(self, decision: dict[str, Any], snapshot_version: int) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO gate_decisions(instance_id, verdict, started_at, deadline, "
            "released_at, wait_remaining_seconds, self_grade_at_eval, reasons_json, "
            "dependencies_json, payload_json, snapshot_version) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (decision["instance_id"], decision["verdict"], decision.get("started_at"),
             decision.get("deadline"), decision.get("released_at"),
             decision.get("wait_remaining_seconds"), decision.get("self_grade_at_eval"),
             json.dumps(decision["reasons"], ensure_ascii=False),
             json.dumps(decision["dependencies"], ensure_ascii=False),
             json.dumps(decision, ensure_ascii=False), snapshot_version),
        )

    def upsert_request(self, req: dict[str, Any]) -> None:
        self.conn.execute(
            "INSERT OR REPLACE INTO handover_requests(seq, request_id, submit_time, target_instance, "
            "conclusion, assigned_instance, queue_until, wait_remaining_at_submit, reason, payload_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?)",
            (req["seq"], req["request_id"], req["submit_time"], req["target_instance"],
             req["conclusion"], req.get("assigned_instance"), req.get("queue_until"),
             req.get("wait_remaining_at_submit"), req["reason"],
             json.dumps(req, ensure_ascii=False)),
        )
