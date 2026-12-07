from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from app.config import DB_PATH


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS cases (
    case_id TEXT PRIMARY KEY,
    title TEXT NOT NULL DEFAULT '',
    current_version_no INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_versions (
    version_id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL REFERENCES cases(case_id),
    version_no INTEGER NOT NULL,
    parent_version_no INTEGER,
    kind TEXT NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL,
    engine_version TEXT NOT NULL,
    input_fingerprint TEXT,
    result_fingerprint TEXT,
    input_json TEXT NOT NULL,
    annotation_json TEXT,
    state_json TEXT NOT NULL,
    UNIQUE(case_id, version_no)
);

CREATE INDEX IF NOT EXISTS idx_versions_case ON review_versions(case_id, version_no);

CREATE TABLE IF NOT EXISTS sentence_structures (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    paragraph_id TEXT NOT NULL,
    paragraph_index INTEGER NOT NULL,
    sentence_id TEXT NOT NULL,
    sentence_index INTEGER NOT NULL,
    global_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    start_char INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    tokens_json TEXT NOT NULL,
    dependencies_json TEXT NOT NULL,
    oov_terms_json TEXT NOT NULL,
    UNIQUE(case_id, version_no, sentence_id)
);

CREATE INDEX IF NOT EXISTS idx_sentences_case_para
ON sentence_structures(case_id, version_no, paragraph_id, sentence_index);

CREATE TABLE IF NOT EXISTS paragraph_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    paragraph_id TEXT NOT NULL,
    paragraph_index INTEGER NOT NULL,
    dominant_topic TEXT NOT NULL,
    topic_density REAL NOT NULL,
    chain_continuity REAL NOT NULL,
    mixed_paragraph INTEGER NOT NULL,
    internal_topic_shift REAL NOT NULL,
    topic_vector_json TEXT NOT NULL,
    score_curve_json TEXT NOT NULL,
    UNIQUE(case_id, version_no, paragraph_id)
);

CREATE TABLE IF NOT EXISTS boundary_decisions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    boundary_id TEXT NOT NULL,
    after_paragraph_index INTEGER NOT NULL,
    after_paragraph_id TEXT NOT NULL,
    before_paragraph_id TEXT NOT NULL,
    status TEXT NOT NULL,
    candidate INTEGER NOT NULL,
    topic_diff REAL NOT NULL,
    lexical_overlap REAL NOT NULL,
    dependency_link_strength REAL NOT NULL,
    left_topic TEXT NOT NULL,
    right_topic TEXT NOT NULL,
    confidence TEXT NOT NULL,
    reason TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    UNIQUE(case_id, version_no, boundary_id)
);

CREATE TABLE IF NOT EXISTS chapters (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    chapter_id TEXT NOT NULL,
    chapter_no INTEGER NOT NULL,
    theme_label TEXT NOT NULL,
    start_paragraph_index INTEGER NOT NULL,
    end_paragraph_index INTEGER NOT NULL,
    start_paragraph_id TEXT NOT NULL,
    end_paragraph_id TEXT NOT NULL,
    boundary_reason TEXT NOT NULL,
    opening_opinion TEXT,
    chapter_json TEXT NOT NULL,
    UNIQUE(case_id, version_no, chapter_id)
);

CREATE TABLE IF NOT EXISTS sensitive_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    item_id TEXT NOT NULL,
    chapter_id TEXT,
    paragraph_id TEXT NOT NULL,
    paragraph_index INTEGER NOT NULL,
    sentence_id TEXT NOT NULL,
    category TEXT NOT NULL,
    severity TEXT NOT NULL,
    status TEXT NOT NULL,
    is_sensitive INTEGER NOT NULL,
    manual INTEGER NOT NULL,
    start_char INTEGER NOT NULL,
    end_char INTEGER NOT NULL,
    desensitization TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    item_json TEXT NOT NULL,
    UNIQUE(case_id, version_no, item_id)
);

CREATE INDEX IF NOT EXISTS idx_sensitive_case_chapter
ON sensitive_items(case_id, version_no, chapter_id);

CREATE TABLE IF NOT EXISTS review_items (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    review_item_id TEXT NOT NULL,
    type TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    status TEXT NOT NULL,
    reason TEXT NOT NULL,
    item_json TEXT NOT NULL,
    UNIQUE(case_id, version_no, review_item_id)
);

CREATE TABLE IF NOT EXISTS ruling_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    source_version_no INTEGER,
    result_version_no INTEGER NOT NULL,
    reviewer TEXT NOT NULL,
    note TEXT NOT NULL,
    target_type TEXT NOT NULL,
    target_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    applied INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rulings_case
ON ruling_events(case_id, result_version_no, target_type, target_id);

CREATE TABLE IF NOT EXISTS version_metrics (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    case_id TEXT NOT NULL,
    version_no INTEGER NOT NULL,
    sentence_count INTEGER NOT NULL,
    paragraph_count INTEGER NOT NULL,
    chapter_count INTEGER NOT NULL,
    boundary_hit_rate REAL NOT NULL,
    boundary_precision REAL NOT NULL,
    boundary_recall REAL NOT NULL,
    boundary_f1 REAL NOT NULL,
    sensitive_hit_rate REAL NOT NULL,
    sensitive_precision REAL NOT NULL,
    sensitive_recall REAL NOT NULL,
    sensitive_f1 REAL NOT NULL,
    metrics_json TEXT NOT NULL,
    UNIQUE(case_id, version_no)
);
"""


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class Database:
    def __init__(self, path: str | Path = DB_PATH) -> None:
        self.path = Path(path)

    def connect(self) -> sqlite3.Connection:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(self.path, timeout=30)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys=ON")
        return connection

    def init(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA_SQL)

    def create_version(
        self,
        *,
        payload: dict[str, Any],
        annotation: dict[str, Any] | None,
        state: dict[str, Any],
        kind: str = "machine",
        parent_version_no: int | None = None,
        reviewer: str | None = None,
        note: str = "",
        rulings_payload: list[dict[str, Any]] | None = None,
    ) -> dict[str, Any]:
        case_id = str(payload["case_id"])
        timestamp = now_iso()
        with self.connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            row = connection.execute(
                "SELECT current_version_no FROM cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            if row is None:
                version_no = 1
                connection.execute(
                    """
                    INSERT INTO cases(case_id, title, current_version_no, created_at, updated_at)
                    VALUES(?, ?, ?, ?, ?)
                    """,
                    (
                        case_id,
                        str(payload.get("title", "")),
                        version_no,
                        timestamp,
                        timestamp,
                    ),
                )
            else:
                max_row = connection.execute(
                    "SELECT COALESCE(MAX(version_no), 0) AS version_no FROM review_versions WHERE case_id = ?",
                    (case_id,),
                ).fetchone()
                version_no = int(max_row["version_no"]) + 1
                connection.execute(
                    "UPDATE cases SET title = ?, current_version_no = ?, updated_at = ? WHERE case_id = ?",
                    (
                        str(payload.get("title", "")),
                        version_no,
                        timestamp,
                        case_id,
                    ),
                )
            cursor = connection.execute(
                """
                INSERT INTO review_versions(
                    case_id, version_no, parent_version_no, kind, status, created_at,
                    engine_version, input_fingerprint, result_fingerprint,
                    input_json, annotation_json, state_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    parent_version_no,
                    kind,
                    state.get("status", "reviewed"),
                    timestamp,
                    state.get("engine_version", "1.0.0"),
                    state.get("input_fingerprint"),
                    state.get("result_fingerprint"),
                    json_dumps(payload),
                    json_dumps(annotation) if annotation is not None else None,
                    "{}",
                ),
            )
            version_id = int(cursor.lastrowid)
            state["version_id"] = version_id
            state["version_no"] = version_no
            state["parent_version_no"] = parent_version_no
            state["kind"] = kind
            state["created_at"] = timestamp
            connection.execute(
                "UPDATE review_versions SET state_json = ? WHERE version_id = ?",
                (json_dumps(state), version_id),
            )
            self._insert_version_details(connection, case_id, version_no, state)
            if rulings_payload:
                for ruling in rulings_payload:
                    connection.execute(
                        """
                        INSERT INTO ruling_events(
                            case_id, source_version_no, result_version_no, reviewer, note,
                            target_type, target_id, decision, applied, payload_json, created_at
                        ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            case_id,
                            parent_version_no,
                            version_no,
                            reviewer or "审核员",
                            note,
                            str(ruling.get("target_type", "")),
                            str(ruling.get("target_id", "")),
                            str(ruling.get("decision", "")),
                            1 if ruling.get("applied", True) else 0,
                            json_dumps(ruling),
                            timestamp,
                        ),
                    )
            connection.commit()
            return state

    def _insert_version_details(
        self, connection: sqlite3.Connection, case_id: str, version_no: int, state: dict[str, Any]
    ) -> None:
        for sentence in state.get("sentences", []):
            connection.execute(
                """
                INSERT INTO sentence_structures(
                    case_id, version_no, paragraph_id, paragraph_index, sentence_id,
                    sentence_index, global_index, text, start_char, end_char,
                    tokens_json, dependencies_json, oov_terms_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    sentence["paragraph_id"],
                    sentence["paragraph_index"],
                    sentence["sentence_id"],
                    sentence["sentence_index"],
                    sentence["global_index"],
                    sentence["text"],
                    sentence["start_char"],
                    sentence["end_char"],
                    json_dumps(sentence["tokens"]),
                    json_dumps(sentence["dependencies"]),
                    json_dumps(sentence["oov_terms"]),
                ),
            )
        for paragraph in state.get("paragraphs", []):
            connection.execute(
                """
                INSERT INTO paragraph_metrics(
                    case_id, version_no, paragraph_id, paragraph_index, dominant_topic,
                    topic_density, chain_continuity, mixed_paragraph,
                    internal_topic_shift, topic_vector_json, score_curve_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    paragraph["paragraph_id"],
                    paragraph["paragraph_index"],
                    paragraph["dominant_topic"],
                    paragraph["topic_density"],
                    paragraph["chain_continuity"],
                    1 if paragraph["mixed_paragraph"] else 0,
                    paragraph["internal_topic_shift"],
                    json_dumps(paragraph["topic_vector"]),
                    json_dumps(paragraph["score_curve"]),
                ),
            )
        for boundary in state.get("boundaries", []):
            connection.execute(
                """
                INSERT INTO boundary_decisions(
                    case_id, version_no, boundary_id, after_paragraph_index,
                    after_paragraph_id, before_paragraph_id, status, candidate,
                    topic_diff, lexical_overlap, dependency_link_strength,
                    left_topic, right_topic, confidence, reason, evidence_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    boundary["boundary_id"],
                    boundary["after_paragraph_index"],
                    boundary["after_paragraph_id"],
                    boundary["before_paragraph_id"],
                    boundary["status"],
                    1 if boundary["candidate"] else 0,
                    boundary["topic_diff"],
                    boundary["lexical_overlap"],
                    boundary["dependency_link_strength"],
                    boundary["left_topic"],
                    boundary["right_topic"],
                    boundary["confidence"],
                    boundary["reason"],
                    json_dumps(boundary["evidence"]),
                ),
            )
        for chapter in state.get("chapters", []):
            connection.execute(
                """
                INSERT INTO chapters(
                    case_id, version_no, chapter_id, chapter_no, theme_label,
                    start_paragraph_index, end_paragraph_index, start_paragraph_id,
                    end_paragraph_id, boundary_reason, opening_opinion, chapter_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    chapter["chapter_id"],
                    chapter["chapter_no"],
                    chapter["theme_label"],
                    chapter["start_paragraph_index"],
                    chapter["end_paragraph_index"],
                    chapter["start_paragraph_id"],
                    chapter["end_paragraph_id"],
                    chapter["boundary_reason"],
                    chapter.get("opening_opinion"),
                    json_dumps(chapter),
                ),
            )
        for item in state.get("sensitive_items", []):
            connection.execute(
                """
                INSERT INTO sensitive_items(
                    case_id, version_no, item_id, chapter_id, paragraph_id,
                    paragraph_index, sentence_id, category, severity, status,
                    is_sensitive, manual, start_char, end_char, desensitization,
                    evidence_json, item_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    item["item_id"],
                    item.get("chapter_id"),
                    item["paragraph_id"],
                    item["paragraph_index"],
                    item["sentence_id"],
                    item["category"],
                    item["severity"],
                    item["status"],
                    1 if item["is_sensitive"] else 0,
                    1 if item.get("manual") else 0,
                    item["start_char"],
                    item["end_char"],
                    item["desensitization"],
                    json_dumps(item["evidence"]),
                    json_dumps(item),
                ),
            )
        for item in state.get("review_queue", []):
            connection.execute(
                """
                INSERT INTO review_items(
                    case_id, version_no, review_item_id, type, target_type,
                    target_id, status, reason, item_json
                ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_id,
                    version_no,
                    item["review_item_id"],
                    item["type"],
                    item["target_type"],
                    item["target_id"],
                    item["status"],
                    item["reason"],
                    json_dumps(item),
                ),
            )
        metrics = state.get("metrics", {})
        summary = state.get("summary", {})
        connection.execute(
            """
            INSERT INTO version_metrics(
                case_id, version_no, sentence_count, paragraph_count, chapter_count,
                boundary_hit_rate, boundary_precision, boundary_recall, boundary_f1,
                sensitive_hit_rate, sensitive_precision, sensitive_recall,
                sensitive_f1, metrics_json
            ) VALUES(?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                case_id,
                version_no,
                summary.get("sentence_count", len(state.get("sentences", []))),
                summary.get("paragraph_count", len(state.get("paragraphs", []))),
                summary.get("chapter_count", len(state.get("chapters", []))),
                metrics.get("boundary_hit_rate", 0.0),
                metrics.get("boundary_precision", 0.0),
                metrics.get("boundary_recall", 0.0),
                metrics.get("boundary_f1", 0.0),
                metrics.get("sensitive_hit_rate", 0.0),
                metrics.get("sensitive_precision", 0.0),
                metrics.get("sensitive_recall", 0.0),
                metrics.get("sensitive_f1", 0.0),
                json_dumps(metrics),
            ),
        )

    def get_version(self, case_id: str, version_no: int | str | None = None) -> dict[str, Any] | None:
        with self.connect() as connection:
            if version_no in (None, "", "current", "latest"):
                row = connection.execute(
                    """
                    SELECT v.* FROM review_versions v
                    JOIN cases c ON c.case_id = v.case_id AND c.current_version_no = v.version_no
                    WHERE v.case_id = ?
                    """,
                    (case_id,),
                ).fetchone()
            else:
                row = connection.execute(
                    "SELECT * FROM review_versions WHERE case_id = ? AND version_no = ?",
                    (case_id, int(version_no)),
                ).fetchone()
            if row is None:
                return None
            state = json.loads(row["state_json"])
            state["version_id"] = row["version_id"]
            state["version_no"] = row["version_no"]
            state["parent_version_no"] = row["parent_version_no"]
            state["kind"] = row["kind"]
            state["created_at"] = row["created_at"]
            state["input_fingerprint"] = row["input_fingerprint"]
            state["result_fingerprint"] = row["result_fingerprint"]
            return state

    def get_version_input(self, case_id: str, version_no: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                """
                SELECT input_json, annotation_json FROM review_versions
                WHERE case_id = ? AND version_no = ?
                """,
                (case_id, version_no),
            ).fetchone()
            if row is None:
                return None
            return {
                "payload": json.loads(row["input_json"]),
                "annotation": (
                    json.loads(row["annotation_json"])
                    if row["annotation_json"]
                    else None
                ),
            }

    def list_versions(self, case_id: str) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT v.version_id, v.version_no, v.parent_version_no, v.kind,
                       v.status, v.created_at, v.result_fingerprint,
                       c.current_version_no
                FROM review_versions v
                JOIN cases c ON c.case_id = v.case_id
                WHERE v.case_id = ?
                ORDER BY v.version_no
                """,
                (case_id,),
            ).fetchall()
            return [
                {
                    **dict(row),
                    "is_current": row["version_no"] == row["current_version_no"],
                }
                for row in rows
            ]

    def list_cases(self) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT c.case_id, c.title, c.current_version_no, c.created_at,
                       c.updated_at, v.result_fingerprint
                FROM cases c
                LEFT JOIN review_versions v
                  ON v.case_id = c.case_id AND v.version_no = c.current_version_no
                ORDER BY c.updated_at DESC, c.case_id
                """
            ).fetchall()
            return [dict(row) for row in rows]

    def get_case(self, case_id: str) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM cases WHERE case_id = ?", (case_id,)
            ).fetchone()
            return dict(row) if row else None

    def list_rulings(
        self, case_id: str, version_no: int | None = None
    ) -> list[dict[str, Any]]:
        with self.connect() as connection:
            if version_no is None:
                rows = connection.execute(
                    """
                    SELECT * FROM ruling_events WHERE case_id = ?
                    ORDER BY id
                    """,
                    (case_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    """
                    SELECT * FROM ruling_events
                    WHERE case_id = ? AND result_version_no = ?
                    ORDER BY id
                    """,
                    (case_id, version_no),
                ).fetchall()
            return [
                {
                    **dict(row),
                    "payload": json.loads(row["payload_json"]),
                }
                for row in rows
            ]
