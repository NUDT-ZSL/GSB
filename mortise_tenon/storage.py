"""SQLite persistence for review queue, teacher confirmations and archive steps."""

from __future__ import annotations
import json
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Dict, List, Optional


SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    record_dir TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    gap_threshold REAL NOT NULL,
    candidate_count INTEGER NOT NULL,
    review_count INTEGER NOT NULL,
    archive_step_count INTEGER NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS review_items (
    review_uid TEXT PRIMARY KEY,
    occurrence_uid TEXT NOT NULL UNIQUE,
    run_id TEXT NOT NULL,
    record_id TEXT NOT NULL,
    record_path TEXT NOT NULL,
    sentence_index INTEGER NOT NULL,
    token_id INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    term_id TEXT NOT NULL,
    term TEXT NOT NULL,
    matched_text TEXT NOT NULL,
    process_name TEXT,
    candidate_senses_json TEXT NOT NULL,
    scores_json TEXT NOT NULL,
    score_gap REAL,
    low_reasons_json TEXT NOT NULL,
    context_snippet TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'open',
    confirmed_sense_id TEXT,
    first_seen_at TEXT NOT NULL,
    last_seen_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS confirmation_log (
    confirmation_id INTEGER PRIMARY KEY AUTOINCREMENT,
    review_uid TEXT NOT NULL,
    occurrence_uid TEXT NOT NULL,
    term_id TEXT NOT NULL,
    term TEXT NOT NULL,
    sense_id TEXT NOT NULL,
    confirmed_by TEXT NOT NULL,
    note TEXT,
    action TEXT NOT NULL DEFAULT 'confirm',
    created_at TEXT NOT NULL,
    source_run_id TEXT
);

CREATE TABLE IF NOT EXISTS confirmed_occurrences (
    occurrence_uid TEXT PRIMARY KEY,
    review_uid TEXT NOT NULL,
    term_id TEXT NOT NULL,
    term TEXT NOT NULL,
    sense_id TEXT NOT NULL,
    confirmed_by TEXT NOT NULL,
    note TEXT,
    confirmation_id INTEGER NOT NULL,
    confirmed_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS archive_records (
    record_id TEXT PRIMARY KEY,
    record_path TEXT NOT NULL,
    work_id TEXT,
    work_name TEXT,
    step_count INTEGER NOT NULL,
    latest_run_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS archive_steps (
    step_id TEXT PRIMARY KEY,
    occurrence_uid TEXT NOT NULL UNIQUE,
    record_id TEXT NOT NULL,
    record_path TEXT NOT NULL,
    work_id TEXT,
    process_id TEXT,
    process_name TEXT,
    process_order INTEGER,
    sequence INTEGER NOT NULL,
    sentence_index INTEGER NOT NULL,
    token_id INTEGER NOT NULL,
    start_offset INTEGER NOT NULL,
    end_offset INTEGER NOT NULL,
    term_id TEXT NOT NULL,
    term TEXT NOT NULL,
    matched_text TEXT NOT NULL,
    sense_id TEXT NOT NULL,
    sense_label TEXT NOT NULL,
    decision_source TEXT NOT NULL,
    original_sentence TEXT NOT NULL,
    backfilled_sentence TEXT NOT NULL,
    latest_run_id TEXT,
    updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_review_status ON review_items(status);
CREATE INDEX IF NOT EXISTS idx_archive_record ON archive_steps(record_id, sequence);
CREATE INDEX IF NOT EXISTS idx_confirmation_occurrence ON confirmation_log(occurrence_uid);
"""


def now_text() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def connect(db_path: Path | str) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)
    connection.commit()
    return connection


def load_confirmed_map(connection: sqlite3.Connection) -> Dict[str, dict]:
    rows = connection.execute("SELECT * FROM confirmed_occurrences").fetchall()
    return {row["occurrence_uid"]: dict(row) for row in rows}


def save_run(connection: sqlite3.Connection, run: dict) -> None:
    connection.execute(
        """
        INSERT INTO runs(run_id, started_at, record_dir, output_dir, gap_threshold,
                         candidate_count, review_count, archive_step_count, summary_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(run_id) DO UPDATE SET
            candidate_count=excluded.candidate_count,
            review_count=excluded.review_count,
            archive_step_count=excluded.archive_step_count,
            summary_json=excluded.summary_json
        """,
        (
            run["run_id"],
            run["started_at"],
            run["record_dir"],
            run["output_dir"],
            run["gap_threshold"],
            run["candidate_count"],
            run["review_count"],
            run["archive_step_count"],
            json.dumps(run.get("summary", {}), ensure_ascii=False, sort_keys=True),
        ),
    )


def upsert_review_items(connection: sqlite3.Connection, run_id: str, reviews: List[dict]) -> None:
    timestamp = now_text()
    for review in reviews:
        connection.execute(
            """
            INSERT INTO review_items(
                review_uid, occurrence_uid, run_id, record_id, record_path, sentence_index,
                token_id, start_offset, end_offset, term_id, term, matched_text, process_name,
                candidate_senses_json, scores_json, score_gap, low_reasons_json,
                context_snippet, status, first_seen_at, last_seen_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'open', ?, ?)
            ON CONFLICT(review_uid) DO UPDATE SET
                run_id=excluded.run_id,
                record_path=excluded.record_path,
                sentence_index=excluded.sentence_index,
                token_id=excluded.token_id,
                start_offset=excluded.start_offset,
                end_offset=excluded.end_offset,
                process_name=excluded.process_name,
                candidate_senses_json=excluded.candidate_senses_json,
                scores_json=excluded.scores_json,
                score_gap=excluded.score_gap,
                low_reasons_json=excluded.low_reasons_json,
                context_snippet=excluded.context_snippet,
                last_seen_at=excluded.last_seen_at
            """,
            (
                review["review_uid"],
                review["occurrence_uid"],
                run_id,
                review["record_id"],
                review["record_path"],
                review["sentence_index"],
                review["token_id"],
                review["start"],
                review["end"],
                review["term_id"],
                review["term"],
                review["matched_text"],
                review.get("process_name"),
                json.dumps(review["candidate_senses"], ensure_ascii=False),
                json.dumps(review["scores"], ensure_ascii=False),
                review.get("score_gap"),
                json.dumps(review["low_reasons"], ensure_ascii=False),
                review["context_snippet"],
                timestamp,
                timestamp,
            ),
        )
    connection.commit()


def confirm_review(
    connection: sqlite3.Connection,
    review_uid: str,
    sense_id: str,
    confirmed_by: str,
    note: Optional[str],
) -> dict:
    row = connection.execute("SELECT * FROM review_items WHERE review_uid = ?", (review_uid,)).fetchone()
    if row is None:
        row = connection.execute(
            "SELECT * FROM review_items WHERE occurrence_uid = ?", (review_uid,)
        ).fetchone()
    if row is None:
        raise KeyError(f"未找到复核项: {review_uid}")

    candidate_senses = json.loads(row["candidate_senses_json"])
    valid_sense_ids = {item["sense_id"] for item in candidate_senses}
    if sense_id not in valid_sense_ids:
        raise ValueError(f"义项 {sense_id} 不在候选 {sorted(valid_sense_ids)} 中")

    timestamp = now_text()
    cursor = connection.execute(
        """
        INSERT INTO confirmation_log(
            review_uid, occurrence_uid, term_id, term, sense_id,
            confirmed_by, note, action, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, 'confirm', ?)
        """,
        (
            row["review_uid"],
            row["occurrence_uid"],
            row["term_id"],
            row["term"],
            sense_id,
            confirmed_by,
            note,
            timestamp,
        ),
    )
    confirmation_id = int(cursor.lastrowid)
    connection.execute(
        """
        INSERT INTO confirmed_occurrences(
            occurrence_uid, review_uid, term_id, term, sense_id,
            confirmed_by, note, confirmation_id, confirmed_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        ON CONFLICT(occurrence_uid) DO UPDATE SET
            review_uid=excluded.review_uid,
            term_id=excluded.term_id,
            term=excluded.term,
            sense_id=excluded.sense_id,
            confirmed_by=excluded.confirmed_by,
            note=excluded.note,
            confirmation_id=excluded.confirmation_id,
            confirmed_at=excluded.confirmed_at
        """,
        (
            row["occurrence_uid"],
            row["review_uid"],
            row["term_id"],
            row["term"],
            sense_id,
            confirmed_by,
            note,
            confirmation_id,
            timestamp,
        ),
    )
    connection.execute(
        "UPDATE review_items SET status='confirmed', confirmed_sense_id=? WHERE review_uid=?",
        (sense_id, row["review_uid"]),
    )
    connection.commit()
    return {
        "confirmation_id": confirmation_id,
        "review_uid": row["review_uid"],
        "occurrence_uid": row["occurrence_uid"],
        "term": row["term"],
        "sense_id": sense_id,
        "confirmed_by": confirmed_by,
        "note": note,
        "confirmed_at": timestamp,
    }


def list_reviews(connection: sqlite3.Connection, status: Optional[str] = "open") -> List[dict]:
    if status and status != "all":
        rows = connection.execute(
            "SELECT * FROM review_items WHERE status=? ORDER BY record_id, sentence_index, start_offset",
            (status,),
        ).fetchall()
    else:
        rows = connection.execute(
            "SELECT * FROM review_items ORDER BY record_id, sentence_index, start_offset"
        ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["candidate_senses"] = json.loads(item.pop("candidate_senses_json"))
        item["scores"] = json.loads(item.pop("scores_json"))
        item["low_reasons"] = json.loads(item.pop("low_reasons_json"))
        result.append(item)
    return result


def list_confirmations(connection: sqlite3.Connection) -> List[dict]:
    rows = connection.execute(
        "SELECT * FROM confirmation_log ORDER BY confirmation_id DESC"
    ).fetchall()
    return [dict(row) for row in rows]


def save_archive(connection: sqlite3.Connection, archive: dict, run_id: str) -> None:
    timestamp = now_text()
    for record in archive["records"]:
        connection.execute(
            """
            INSERT INTO archive_records(record_id, record_path, work_id, work_name,
                                        step_count, latest_run_id, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(record_id) DO UPDATE SET
                record_path=excluded.record_path,
                work_id=excluded.work_id,
                work_name=excluded.work_name,
                step_count=excluded.step_count,
                latest_run_id=excluded.latest_run_id,
                updated_at=excluded.updated_at
            """,
            (
                record["record_id"],
                record["record_path"],
                record.get("work_id"),
                record.get("work_name"),
                len(record["steps"]),
                run_id,
                timestamp,
            ),
        )
        for step in record["steps"]:
            connection.execute(
                """
                INSERT INTO archive_steps(
                    step_id, occurrence_uid, record_id, record_path, work_id, process_id,
                    process_name, process_order, sequence, sentence_index, token_id,
                    start_offset, end_offset, term_id, term, matched_text, sense_id,
                    sense_label, decision_source, original_sentence, backfilled_sentence,
                    latest_run_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(step_id) DO UPDATE SET
                    record_id=excluded.record_id,
                    record_path=excluded.record_path,
                    work_id=excluded.work_id,
                    process_id=excluded.process_id,
                    process_name=excluded.process_name,
                    process_order=excluded.process_order,
                    sequence=excluded.sequence,
                    sentence_index=excluded.sentence_index,
                    token_id=excluded.token_id,
                    start_offset=excluded.start_offset,
                    end_offset=excluded.end_offset,
                    term_id=excluded.term_id,
                    term=excluded.term,
                    matched_text=excluded.matched_text,
                    sense_id=excluded.sense_id,
                    sense_label=excluded.sense_label,
                    decision_source=excluded.decision_source,
                    original_sentence=excluded.original_sentence,
                    backfilled_sentence=excluded.backfilled_sentence,
                    latest_run_id=excluded.latest_run_id,
                    updated_at=excluded.updated_at
                """,
                (
                    step["step_id"],
                    step["occurrence_uid"],
                    step["record_id"],
                    step["record_path"],
                    step.get("work_id"),
                    step.get("process_id"),
                    step.get("process_name"),
                    step.get("process_order"),
                    step["sequence"],
                    step["sentence_index"],
                    step["token_id"],
                    step["start"],
                    step["end"],
                    step["term_id"],
                    step["term"],
                    step["matched_text"],
                    step["sense_id"],
                    step["sense_label"],
                    step["decision_source"],
                    step["original_sentence"],
                    step["backfilled_sentence"],
                    run_id,
                    timestamp,
                ),
            )
    connection.commit()


def database_stats(connection: sqlite3.Connection) -> dict:
    def count(table: str, where: str = "") -> int:
        return int(connection.execute(f"SELECT COUNT(*) FROM {table} {where}").fetchone()[0])

    return {
        "runs": count("runs"),
        "review_items": count("review_items"),
        "open_reviews": count("review_items", "WHERE status='open'"),
        "confirmed_reviews": count("review_items", "WHERE status='confirmed'"),
        "confirmation_log_entries": count("confirmation_log"),
        "confirmed_occurrences": count("confirmed_occurrences"),
        "archive_records": count("archive_records"),
        "archive_steps": count("archive_steps"),
    }
