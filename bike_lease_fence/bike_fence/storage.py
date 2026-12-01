"""SQLite 持久化与按站点/终端组织的回看查询。

所有复盘所需产物均落库：原始事件与声明、逐终端轨迹、令牌台账、
请求裁决、版本化主属归属、移交记录（含在途处置）、车辆数历史、
站点配置、独立审计发现与汇总。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .engine import EngineResult
from .model import ScenarioBundle


SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS declaration (
        terminal_id TEXT PRIMARY KEY,
        site_id TEXT NOT NULL,
        lease_ttl INTEGER NOT NULL,
        priority INTEGER NOT NULL,
        terminal_name TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS stream_event (
        seq INTEGER PRIMARY KEY,
        time INTEGER NOT NULL,
        site_id TEXT NOT NULL,
        terminal_id TEXT NOT NULL,
        etype TEXT NOT NULL,
        token INTEGER,
        sent_at INTEGER,
        payload TEXT NOT NULL DEFAULT '{}',
        tags TEXT NOT NULL DEFAULT '[]',
        note TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS terminal_trace (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id TEXT NOT NULL,
        terminal_id TEXT NOT NULL,
        time INTEGER NOT NULL,
        event_seq INTEGER,
        trace_kind TEXT NOT NULL,
        transition TEXT NOT NULL,
        from_state TEXT NOT NULL,
        to_state TEXT NOT NULL,
        event_type TEXT NOT NULL,
        basis TEXT NOT NULL,
        token INTEGER,
        detail TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS token_ledger (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id TEXT NOT NULL,
        ledger_order INTEGER NOT NULL,
        token INTEGER NOT NULL,
        kind TEXT NOT NULL,
        holder_terminal TEXT,
        time INTEGER NOT NULL,
        event_seq INTEGER,
        reason TEXT NOT NULL,
        detail TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS request (
        seq INTEGER PRIMARY KEY,
        time INTEGER NOT NULL,
        site_id TEXT NOT NULL,
        terminal_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        token INTEGER,
        sent_at INTEGER,
        payload TEXT NOT NULL DEFAULT '{}',
        tags TEXT NOT NULL DEFAULT '[]',
        note TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS adjudication (
        request_seq INTEGER PRIMARY KEY,
        site_id TEXT NOT NULL,
        time INTEGER NOT NULL,
        writer_terminal TEXT NOT NULL,
        request_kind TEXT NOT NULL,
        carried_token INTEGER,
        sent_at INTEGER,
        verdict TEXT NOT NULL,
        reason_code TEXT NOT NULL,
        current_owner TEXT,
        current_token INTEGER,
        basis_chain TEXT NOT NULL DEFAULT '[]',
        count_before INTEGER,
        count_after INTEGER,
        applied INTEGER NOT NULL,
        tags TEXT NOT NULL DEFAULT '[]',
        note TEXT NOT NULL DEFAULT ''
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS ownership_version (
        site_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        terminal_id TEXT NOT NULL,
        token INTEGER NOT NULL,
        granted_at INTEGER NOT NULL,
        expires_at INTEGER NOT NULL,
        superseded_at INTEGER,
        handover_from TEXT,
        handover_reason TEXT NOT NULL,
        basis TEXT NOT NULL,
        event_seq INTEGER,
        latest_token INTEGER NOT NULL,
        latest_token_at INTEGER NOT NULL,
        PRIMARY KEY (site_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS handover (
        site_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        time INTEGER NOT NULL,
        event_seq INTEGER,
        from_terminal TEXT NOT NULL,
        from_token INTEGER NOT NULL,
        from_version INTEGER,
        to_terminal TEXT NOT NULL,
        to_token INTEGER NOT NULL,
        barrier_token INTEGER NOT NULL,
        max_issued_before INTEGER NOT NULL,
        reason TEXT NOT NULL,
        basis TEXT NOT NULL DEFAULT '[]',
        inflight_blocked TEXT NOT NULL DEFAULT '[]',
        effective_after TEXT NOT NULL DEFAULT '[]',
        PRIMARY KEY (site_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS vehicle_state (
        site_id TEXT PRIMARY KEY,
        bike_count INTEGER NOT NULL,
        updated_at INTEGER,
        request_seq INTEGER,
        token INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS vehicle_state_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id TEXT NOT NULL,
        request_seq INTEGER NOT NULL,
        time INTEGER NOT NULL,
        terminal_id TEXT NOT NULL,
        token INTEGER,
        verdict TEXT NOT NULL,
        count_before INTEGER,
        count_after INTEGER,
        payload_count INTEGER
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS site_config (
        site_id TEXT NOT NULL,
        config_key TEXT NOT NULL,
        config_value TEXT NOT NULL,
        updated_at INTEGER NOT NULL,
        request_seq INTEGER NOT NULL,
        token INTEGER,
        PRIMARY KEY (site_id, config_key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_finding (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        site_id TEXT,
        scope TEXT NOT NULL,
        ref_key TEXT NOT NULL,
        source TEXT NOT NULL,
        severity TEXT NOT NULL,
        message TEXT NOT NULL,
        expected TEXT,
        actual TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS audit_summary (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_trace_site_term ON terminal_trace(site_id, terminal_id, time)",
    "CREATE INDEX IF NOT EXISTS idx_ledger_site ON token_ledger(site_id, ledger_order)",
    "CREATE INDEX IF NOT EXISTS idx_adj_site ON adjudication(site_id, verdict)",
    "CREATE INDEX IF NOT EXISTS idx_hist_site ON vehicle_state_history(site_id, request_seq)",
    """
    CREATE VIEW IF NOT EXISTS v_current_ownership AS
    SELECT ov.*
    FROM ownership_version ov
    JOIN (
        SELECT site_id, MAX(version) AS max_version
        FROM ownership_version GROUP BY site_id
    ) latest ON ov.site_id = latest.site_id AND ov.version = latest.max_version
    """,
    """
    CREATE VIEW IF NOT EXISTS v_rejected_detail AS
    SELECT a.request_seq, a.site_id, a.time, a.writer_terminal AS old_owner_terminal,
           a.carried_token, a.current_owner, a.current_token, a.reason_code,
           a.basis_chain, a.count_after, r.kind, r.payload
    FROM adjudication a
    JOIN request r ON r.seq = a.request_seq
    WHERE a.verdict = 'REJECT'
    ORDER BY a.site_id, a.request_seq
    """,
    """
    CREATE VIEW IF NOT EXISTS v_terminal_token_sequence AS
    SELECT site_id, holder_terminal AS terminal_id, token, kind, time, event_seq
    FROM token_ledger
    WHERE kind IN ('GRANT', 'RENEW')
    ORDER BY site_id, id
    """,
]


class Storage:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")

    def init_schema(self) -> None:
        for statement in SCHEMA_STATEMENTS:
            self.conn.execute(statement)
        self.conn.commit()

    def replace_all(self) -> None:
        tables = [
            "audit_finding",
            "audit_summary",
            "vehicle_state_history",
            "site_config",
            "vehicle_state",
            "handover",
            "ownership_version",
            "adjudication",
            "request",
            "token_ledger",
            "terminal_trace",
            "stream_event",
            "declaration",
            "meta",
        ]
        for table in tables:
            self.conn.execute(f"DELETE FROM {table}")
        self.conn.commit()

    def persist(self, bundle: ScenarioBundle, result: EngineResult) -> None:
        self.init_schema()
        self.replace_all()
        conn = self.conn
        with conn:
                conn.executemany(
                    "INSERT INTO meta(key, value) VALUES(?, ?)",
                    [
                        ("seed", str(bundle.seed)),
                        ("event_count", str(len(bundle.events))),
                        ("declaration_count", str(len(bundle.declarations))),
                        ("generator_meta", json.dumps(bundle.meta, ensure_ascii=False)),
                    ],
                )
                conn.executemany(
                    "INSERT INTO declaration(terminal_id, site_id, lease_ttl, priority, terminal_name) "
                    "VALUES(?, ?, ?, ?, ?)",
                    [
                        (
                            d.terminal_id,
                            d.site_id,
                            d.lease_ttl,
                            d.priority,
                            d.terminal_name,
                        )
                        for d in bundle.declarations
                    ],
                )
                conn.executemany(
                    "INSERT INTO stream_event(seq, time, site_id, terminal_id, etype, token, "
                    "sent_at, payload, tags, note) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            e.seq, e.time, e.site_id, e.terminal_id, e.etype, e.token,
                            e.sent_at, json.dumps(e.payload, ensure_ascii=False),
                            json.dumps(e.tags, ensure_ascii=False), e.note,
                        )
                        for e in bundle.events
                    ],
                )
                conn.executemany(
                    "INSERT INTO terminal_trace(site_id, terminal_id, time, event_seq, trace_kind, "
                    "transition, from_state, to_state, event_type, basis, token, detail) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["site_id"], row["terminal_id"], row["time"],
                            row["event_seq"], row["trace_kind"], row["transition"],
                            row["from_state"], row["to_state"], row["event_type"],
                            row["basis"], row["token"], row["detail"],
                        )
                        for row in result.trace
                    ],
                )
                conn.executemany(
                    "INSERT INTO token_ledger(site_id, ledger_order, token, kind, holder_terminal, "
                    "time, event_seq, reason, detail) VALUES(?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["site_id"], row["ledger_order"], row["token"], row["kind"],
                            row["holder_terminal"], row["time"], row["event_seq"],
                            row["reason"], row["detail"],
                        )
                        for row in result.ledger
                    ],
                )
                conn.executemany(
                    "INSERT INTO request(seq, time, site_id, terminal_id, kind, token, sent_at, "
                    "payload, tags, note) VALUES(?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["seq"], row["time"], row["site_id"], row["terminal_id"],
                            row["kind"], row["token"], row["sent_at"],
                            json.dumps(row["payload"], ensure_ascii=False),
                            json.dumps(row["tags"], ensure_ascii=False), row["note"],
                        )
                        for row in result.requests
                    ],
                )
                conn.executemany(
                    "INSERT INTO adjudication(request_seq, site_id, time, writer_terminal, "
                    "request_kind, carried_token, sent_at, verdict, reason_code, current_owner, "
                    "current_token, basis_chain, count_before, count_after, applied, tags, note) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["request_seq"], row["site_id"], row["time"],
                            row["writer_terminal"], row["request_kind"],
                            row["carried_token"], row["sent_at"], row["verdict"],
                            row["reason_code"], row["current_owner"],
                            row["current_token"],
                            json.dumps(row["basis_chain"], ensure_ascii=False),
                            row["count_before"], row["count_after"],
                            1 if row["applied"] else 0,
                            json.dumps(row["tags"], ensure_ascii=False), row["note"],
                        )
                        for row in result.adjudications
                    ],
                )
                conn.executemany(
                    "INSERT INTO ownership_version(site_id, version, terminal_id, token, granted_at, "
                    "expires_at, superseded_at, handover_from, handover_reason, basis, event_seq, "
                    "latest_token, latest_token_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["site_id"], row["version"], row["terminal_id"], row["token"],
                            row["granted_at"], row["expires_at"], row["superseded_at"],
                            row["handover_from"], row["handover_reason"], row["basis"],
                            row["event_seq"], row["latest_token"], row["latest_token_at"],
                        )
                        for row in result.ownership_versions
                    ],
                )
                conn.executemany(
                    "INSERT INTO handover(site_id, version, time, event_seq, from_terminal, "
                    "from_token, from_version, to_terminal, to_token, barrier_token, "
                    "max_issued_before, reason, basis, inflight_blocked, effective_after) "
                    "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["site_id"], row["version"], row["time"], row["event_seq"],
                            row["from_terminal"], row["from_token"], row["from_version"],
                            row["to_terminal"], row["to_token"], row["barrier_token"],
                            row["max_issued_before"], row["reason"],
                            json.dumps(row["basis"], ensure_ascii=False),
                            json.dumps(row["inflight_blocked"], ensure_ascii=False),
                            json.dumps(row["effective_after"], ensure_ascii=False),
                        )
                        for row in result.handovers
                    ],
                )
                last_accepted: dict[str, dict[str, Any]] = {}
                for history_row in result.vehicle_history:
                    if history_row["verdict"] == "ALLOW":
                        last_accepted[history_row["site_id"]] = history_row
                conn.executemany(
                    "INSERT INTO vehicle_state(site_id, bike_count, updated_at, request_seq, token) "
                    "VALUES(?,?,?,?,?) ON CONFLICT(site_id) DO UPDATE SET "
                    "bike_count=excluded.bike_count, updated_at=excluded.updated_at, "
                    "request_seq=excluded.request_seq, token=excluded.token",
                    [
                        (
                            site_id,
                            count,
                            last_accepted.get(site_id, {}).get("time"),
                            last_accepted.get(site_id, {}).get("request_seq"),
                            last_accepted.get(site_id, {}).get("token"),
                        )
                        for site_id, count in result.site_counts.items()
                    ],
                )
                conn.executemany(
                    "INSERT INTO vehicle_state_history(site_id, request_seq, time, terminal_id, "
                    "token, verdict, count_before, count_after, payload_count) "
                    "VALUES(?,?,?,?,?,?,?,?,?)",
                    [
                        (
                            row["site_id"], row["request_seq"], row["time"],
                            row["terminal_id"], row["token"], row["verdict"],
                            row["count_before"], row["count_after"], row["payload_count"],
                        )
                        for row in result.vehicle_history
                    ],
                )
                conn.executemany(
                    "INSERT INTO site_config(site_id, config_key, config_value, updated_at, "
                    "request_seq, token) VALUES(?,?,?,?,?,?) "
                    "ON CONFLICT(site_id, config_key) DO UPDATE SET "
                    "config_value=excluded.config_value, updated_at=excluded.updated_at, "
                    "request_seq=excluded.request_seq, token=excluded.token",
                    [
                        (
                            row["site_id"], row["config_key"],
                            json.dumps(row["config_value"], ensure_ascii=False),
                            row["updated_at"], row["request_seq"], row["token"],
                        )
                        for row in result.site_configs.values()
                    ],
                )
        self.conn.commit()

    def save_audit(self, report: Any) -> None:
        self.conn.execute("DELETE FROM audit_finding")
        self.conn.execute("DELETE FROM audit_summary")
        with self.conn:
            self.conn.executemany(
                "INSERT INTO audit_finding(site_id, scope, ref_key, source, severity, message, "
                "expected, actual) VALUES(?,?,?,?,?,?,?,?)",
                [
                    (
                        finding.get("site_id"),
                        finding["scope"],
                        str(finding["ref_key"]),
                        finding["source"],
                        finding["severity"],
                        finding["message"],
                        finding.get("expected"),
                        finding.get("actual"),
                    )
                    for finding in report.findings
                ],
            )
            self.conn.executemany(
                "INSERT INTO audit_summary(key, value) VALUES(?, ?)",
                [(key, str(value)) for key, value in report.summary.items()],
            )
        self.conn.commit()

    # ------------------------------------------------------------- queries
    def query(self, sql: str, params: Iterable[Any] = ()) -> list[dict[str, Any]]:
        rows = self.conn.execute(sql, tuple(params)).fetchall()
        return [dict(row) for row in rows]

    def meta(self) -> dict[str, str]:
        return {
            row["key"]: row["value"]
            for row in self.conn.execute("SELECT key, value FROM meta").fetchall()
        }

    def current_ownership(self, site_id: str | None = None) -> list[dict[str, Any]]:
        if site_id:
            return self.query("SELECT * FROM v_current_ownership WHERE site_id=?", (site_id,))
        return self.query("SELECT * FROM v_current_ownership ORDER BY site_id")

    def ownership_versions(self, site_id: str) -> list[dict[str, Any]]:
        return self.query(
            "SELECT * FROM ownership_version WHERE site_id=? ORDER BY version", (site_id,)
        )

    def ownership_at(self, site_id: str, at_time: int) -> dict[str, Any] | None:
        rows = self.query(
            "SELECT * FROM ownership_version WHERE site_id=? AND granted_at <= ? "
            "AND (superseded_at IS NULL OR ? < superseded_at) ORDER BY version DESC LIMIT 1",
            (site_id, at_time, at_time),
        )
        return rows[0] if rows else None

    def trace(self, site_id: str, terminal_id: str | None = None) -> list[dict[str, Any]]:
        if terminal_id:
            return self.query(
                "SELECT * FROM terminal_trace WHERE site_id=? AND terminal_id=? "
                "ORDER BY time, id",
                (site_id, terminal_id),
            )
        return self.query(
            "SELECT * FROM terminal_trace WHERE site_id=? ORDER BY time, id", (site_id,)
        )

    def token_sequence(self, site_id: str, terminal_id: str | None = None) -> list[dict[str, Any]]:
        if terminal_id:
            return self.query(
                "SELECT * FROM v_terminal_token_sequence WHERE site_id=? AND terminal_id=? "
                "ORDER BY id",
                (site_id, terminal_id),
            )
        return self.query(
            "SELECT * FROM token_ledger WHERE site_id=? ORDER BY ledger_order, id", (site_id,)
        )

    def rejected(self, site_id: str | None = None) -> list[dict[str, Any]]:
        if site_id:
            return self.query(
                "SELECT * FROM v_rejected_detail WHERE site_id=? ORDER BY request_seq", (site_id,)
            )
        return self.query("SELECT * FROM v_rejected_detail ORDER BY site_id, request_seq")

    def handovers(self, site_id: str | None = None) -> list[dict[str, Any]]:
        if site_id:
            return self.query(
                "SELECT * FROM handover WHERE site_id=? ORDER BY time, version", (site_id,)
            )
        return self.query("SELECT * FROM handover ORDER BY site_id, time, version")

    def vehicle_history(self, site_id: str) -> list[dict[str, Any]]:
        return self.query(
            "SELECT * FROM vehicle_state_history WHERE site_id=? ORDER BY request_seq", (site_id,)
        )

    def audit_findings(self) -> list[dict[str, Any]]:
        return self.query("SELECT * FROM audit_finding ORDER BY id")

    def audit_summary(self) -> dict[str, str]:
        return {
            row["key"]: row["value"]
            for row in self.conn.execute("SELECT key, value FROM audit_summary").fetchall()
        }

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()
