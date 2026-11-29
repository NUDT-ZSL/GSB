"""SQLite-backed rewrite trace and result cache."""

from __future__ import annotations

import json
import os
import sqlite3
from datetime import datetime, timezone


SCHEMA = """
CREATE TABLE IF NOT EXISTS query_reports (
    query_id TEXT PRIMARY KEY,
    query_hash TEXT NOT NULL,
    input_signature TEXT NOT NULL,
    data_version TEXT NOT NULL,
    config_signature TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    status TEXT NOT NULL,
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS rewrite_steps (
    query_id TEXT NOT NULL,
    rewrite_seq INTEGER NOT NULL,
    status TEXT NOT NULL,
    rule_name TEXT NOT NULL,
    node_path TEXT NOT NULL,
    before_signature TEXT,
    after_signature TEXT,
    check_conclusion TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (query_id, rewrite_seq)
);
CREATE INDEX IF NOT EXISTS ix_rewrite_steps_query ON rewrite_steps(query_id, rewrite_seq);
"""


class StateStore:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self):
        self.conn.close()

    def get_report_row(self, query_id):
        row = self.conn.execute(
            "SELECT * FROM query_reports WHERE query_id = ?", (query_id,)
        ).fetchone()
        return dict(row) if row else None

    def cache_decision(
        self,
        query_id,
        *,
        query_hash,
        input_signature,
        data_version,
        config_signature,
        engine_version,
    ):
        row = self.get_report_row(query_id)
        if row is None:
            return {"status": "miss", "reason": "new_query"}, None
        if row["query_hash"] != query_hash:
            return {"status": "miss", "reason": "sql_changed"}, row
        if row["input_signature"] != input_signature:
            return {"status": "miss", "reason": "input_plan_changed"}, row
        if row["data_version"] != data_version:
            return {"status": "miss", "reason": "data_version_changed"}, row
        if row["config_signature"] != config_signature:
            return {"status": "miss", "reason": "analysis_config_changed"}, row
        if row["engine_version"] != engine_version:
            return {"status": "miss", "reason": "engine_version_changed"}, row
        return {"status": "hit", "reason": "unchanged_input_and_data"}, row

    def load_cached_report(self, row):
        return json.loads(row["report_json"])

    def store_report(
        self,
        report,
        *,
        query_hash,
        input_signature,
        data_version,
        config_signature,
        engine_version,
        steps,
    ):
        now = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(
            report,
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
            default=str,
        )
        self.conn.execute(
            """
            INSERT INTO query_reports
              (query_id, query_hash, input_signature, data_version,
               config_signature, engine_version, status, report_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(query_id) DO UPDATE SET
              query_hash=excluded.query_hash,
              input_signature=excluded.input_signature,
              data_version=excluded.data_version,
              config_signature=excluded.config_signature,
              engine_version=excluded.engine_version,
              status=excluded.status,
              report_json=excluded.report_json,
              created_at=excluded.created_at
            """,
            (
                report["id"],
                query_hash,
                input_signature,
                data_version,
                config_signature,
                engine_version,
                report.get("status", "unknown"),
                payload,
                now,
            ),
        )
        self.conn.execute("DELETE FROM rewrite_steps WHERE query_id = ?", (report["id"],))
        for step in steps:
            status = step.get("status", "unknown")
            conclusion = {
                "accepted": "passed",
                "rejected": "failed",
                "cycle_detected": "cycle",
                "budget_exhausted": "budget_exhausted",
            }.get(status, "not_applicable")
            self.conn.execute(
                """
                INSERT INTO rewrite_steps
                  (query_id, rewrite_seq, status, rule_name, node_path,
                   before_signature, after_signature, check_conclusion,
                   details_json, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report["id"],
                    int(step.get("seq", 0)),
                    status,
                    step.get("rule", ""),
                    step.get("path", "0"),
                    step.get("before_signature") or step.get("before_sig"),
                    step.get("after_signature") or step.get("candidate_signature"),
                    conclusion,
                    json.dumps(step, ensure_ascii=False, sort_keys=True, default=str),
                    now,
                ),
            )
        self.conn.commit()

    def steps_for(self, query_id):
        rows = self.conn.execute(
            "SELECT * FROM rewrite_steps WHERE query_id = ? ORDER BY rewrite_seq",
            (query_id,),
        ).fetchall()
        return [dict(row) for row in rows]

