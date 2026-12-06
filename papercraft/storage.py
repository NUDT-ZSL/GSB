from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .io_utils import sha256_file

SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS plan_versions (
    plan_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    source_path TEXT,
    input_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (plan_id, version),
    UNIQUE (plan_id, content_hash)
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    plan_version INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    created_at TEXT NOT NULL,
    status TEXT NOT NULL,
    verification_passed INTEGER NOT NULL DEFAULT 0,
    output_dir TEXT,
    closure_tolerance_mm REAL,
    texture_threshold REAL,
    summary_json TEXT,
    report_json TEXT,
    validation_json TEXT,
    FOREIGN KEY (plan_id, plan_version) REFERENCES plan_versions(plan_id, version)
);

CREATE TABLE IF NOT EXISTS relation_rows (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    connection_id TEXT NOT NULL,
    connection_type TEXT,
    face_a_index INTEGER,
    face_a_id TEXT,
    face_b_index INTEGER,
    face_b_id TEXT,
    crease_id TEXT,
    angle_min_deg REAL,
    angle_max_deg REAL,
    target_angle_deg REAL,
    actual_angle_deg REAL,
    angle_deviation_deg REAL,
    angle_over_limit INTEGER,
    raw_closure_error_mm REAL,
    ls_adjusted_closure_error_mm REAL,
    raw_closed INTEGER,
    ls_adjusted_closed INTEGER,
    texture_break INTEGER,
    texture_score REAL,
    payload_json TEXT,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS issues (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    issue_no TEXT,
    issue_category TEXT,
    severity TEXT,
    code TEXT,
    element_type TEXT,
    element_id TEXT,
    connection_id TEXT,
    crease_id TEXT,
    face_ids_json TEXT,
    message TEXT,
    details_json TEXT,
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS texture_assets (
    run_id TEXT NOT NULL,
    face_id TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    bytes INTEGER NOT NULL,
    width INTEGER,
    height INTEGER,
    image_png BLOB NOT NULL,
    PRIMARY KEY (run_id, face_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS artifacts (
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT,
    bytes INTEGER,
    content_text TEXT,
    PRIMARY KEY (run_id, kind, path),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE INDEX IF NOT EXISTS idx_runs_plan ON runs(plan_id, plan_version);
CREATE INDEX IF NOT EXISTS idx_relations_run ON relation_rows(run_id);
CREATE INDEX IF NOT EXISTS idx_issues_run ON issues(run_id);
"""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="microseconds")


class PapercraftDatabase:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "PapercraftDatabase":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def register_plan_version(
        self,
        plan_id: str,
        content_hash: str,
        input_text: str,
        source_path: str | Path | None = None,
    ) -> tuple[int, bool]:
        existing = self.conn.execute(
            "SELECT version FROM plan_versions WHERE plan_id = ? AND content_hash = ?",
            (plan_id, content_hash),
        ).fetchone()
        if existing is not None:
            return int(existing["version"]), False
        row = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS max_version FROM plan_versions WHERE plan_id = ?",
            (plan_id,),
        ).fetchone()
        version = int(row["max_version"]) + 1
        self.conn.execute(
            """
            INSERT INTO plan_versions(plan_id, version, content_hash, source_path, input_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (plan_id, version, content_hash, str(source_path) if source_path else None, input_text, utc_now_iso()),
        )
        self.conn.commit()
        return version, True

    def create_run(
        self,
        *,
        plan_id: str,
        plan_version: int,
        content_hash: str,
        status: str,
        verification_passed: bool,
        output_dir: str | Path,
        closure_tolerance_mm: float,
        texture_threshold: float,
        summary: dict[str, Any] | None = None,
        report: dict[str, Any] | None = None,
        validation: list[dict[str, Any]] | None = None,
        run_id: str | None = None,
    ) -> str:
        run_id = run_id or uuid.uuid4().hex
        self.conn.execute(
            """
            INSERT INTO runs(
                run_id, plan_id, plan_version, content_hash, created_at, status,
                verification_passed, output_dir, closure_tolerance_mm, texture_threshold,
                summary_json, report_json, validation_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                plan_id,
                plan_version,
                content_hash,
                utc_now_iso(),
                status,
                1 if verification_passed else 0,
                str(output_dir),
                closure_tolerance_mm,
                texture_threshold,
                json.dumps(summary or {}, ensure_ascii=False, sort_keys=True),
                json.dumps(report or {}, ensure_ascii=False, sort_keys=True),
                json.dumps(validation or [], ensure_ascii=False, sort_keys=True),
            ),
        )
        self.conn.commit()
        return run_id

    def insert_relation_row(self, run_id: str, row: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO relation_rows(
                run_id, connection_id, connection_type, face_a_index, face_a_id,
                face_b_index, face_b_id, crease_id, angle_min_deg, angle_max_deg,
                target_angle_deg, actual_angle_deg, angle_deviation_deg, angle_over_limit,
                raw_closure_error_mm, ls_adjusted_closure_error_mm, raw_closed,
                ls_adjusted_closed, texture_break, texture_score, payload_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                row.get("connection_id"),
                row.get("connection_type"),
                row.get("face_a_index"),
                row.get("face_a_id"),
                row.get("face_b_index"),
                row.get("face_b_id"),
                row.get("crease_id") or None,
                row.get("angle_min_deg"),
                row.get("angle_max_deg"),
                row.get("target_angle_deg"),
                row.get("actual_angle_deg"),
                row.get("angle_deviation_deg"),
                1 if row.get("angle_over_limit") else 0,
                row.get("raw_closure_error_mm"),
                row.get("ls_adjusted_closure_error_mm"),
                1 if row.get("raw_closed") else 0,
                1 if row.get("ls_adjusted_closed") else 0,
                1 if row.get("texture_break") else 0,
                row.get("texture_score"),
                json.dumps(row.get("payload", {}), ensure_ascii=False, sort_keys=True),
            ),
        )

    def insert_issue(self, run_id: str, issue: dict[str, Any]) -> None:
        self.conn.execute(
            """
            INSERT INTO issues(
                run_id, issue_no, issue_category, severity, code, element_type, element_id,
                connection_id, crease_id, face_ids_json, message, details_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                issue.get("report_issue_no") or issue.get("error_no"),
                issue.get("issue_category") or issue.get("code"),
                issue.get("severity", "error"),
                issue.get("code"),
                issue.get("element_type"),
                issue.get("element_id"),
                issue.get("connection_id"),
                issue.get("crease_id"),
                json.dumps(issue.get("face_ids", []), ensure_ascii=False),
                issue.get("message"),
                json.dumps({key: value for key, value in issue.items() if key not in {
                    "report_issue_no", "error_no", "issue_category", "severity", "code",
                    "element_type", "element_id", "connection_id", "crease_id", "face_ids", "message"
                }}, ensure_ascii=False, sort_keys=True, default=str),
            ),
        )

    def insert_texture_asset(self, run_id: str, face_id: str, path: str | Path, width: int, height: int) -> None:
        path = Path(path)
        blob = path.read_bytes()
        self.conn.execute(
            """
            INSERT OR REPLACE INTO texture_assets(run_id, face_id, path, sha256, bytes, width, height, image_png)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (run_id, face_id, str(path), sha256_file(path), len(blob), width, height, blob),
        )

    def insert_artifact(
        self,
        run_id: str,
        kind: str,
        path: str | Path,
        *,
        store_text: bool = True,
    ) -> None:
        path = Path(path)
        text = None
        if store_text and path.suffix.lower() in {".json", ".csv", ".md", ".txt"}:
            text = path.read_text(encoding="utf-8")
        self.conn.execute(
            """
            INSERT OR REPLACE INTO artifacts(run_id, kind, path, sha256, bytes, content_text)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (run_id, kind, str(path), sha256_file(path), path.stat().st_size, text),
        )

    def commit(self) -> None:
        self.conn.commit()

    def list_plans(self) -> list[sqlite3.Row]:
        return self.conn.execute(
            """
            SELECT p.plan_id, COUNT(DISTINCT p.version) AS version_count,
                   COUNT(r.run_id) AS run_count, MAX(r.created_at) AS last_run_at
            FROM plan_versions p LEFT JOIN runs r ON r.plan_id = p.plan_id AND r.plan_version = p.version
            GROUP BY p.plan_id ORDER BY p.plan_id
            """
        ).fetchall()

    def list_versions(self, plan_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM plan_versions WHERE plan_id = ? ORDER BY version",
            (plan_id,),
        ).fetchall()

    def list_runs(self, plan_id: str) -> list[sqlite3.Row]:
        return self.conn.execute(
            "SELECT * FROM runs WHERE plan_id = ? ORDER BY rowid",
            (plan_id,),
        ).fetchall()

    def get_run(self, run_id: str) -> sqlite3.Row | None:
        return self.conn.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()

    def list_issues(self, run_id: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM issues WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()

    def list_relations(self, run_id: str) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM relation_rows WHERE run_id = ? ORDER BY id", (run_id,)).fetchall()
