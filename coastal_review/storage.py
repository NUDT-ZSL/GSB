"""SQLite archive for probabilities, disagreement history and review writeback."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable


SCHEMA = """
CREATE TABLE IF NOT EXISTS run_meta (
    run_id TEXT PRIMARY KEY,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    input_dir TEXT,
    output_dir TEXT,
    seed INTEGER,
    config_json TEXT,
    metrics_json TEXT,
    resource_json TEXT
);
CREATE TABLE IF NOT EXISTS model_probability (
    run_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    model_name TEXT NOT NULL,
    class_code TEXT NOT NULL,
    probability REAL NOT NULL,
    predicted_label TEXT,
    PRIMARY KEY (run_id, segment_id, model_name, class_code)
);
CREATE TABLE IF NOT EXISTS segment_result (
    run_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    fusion_code TEXT,
    fusion_label_zh TEXT,
    fusion_confidence REAL,
    in_holdout INTEGER NOT NULL,
    is_disagreement INTEGER NOT NULL,
    urgency_score REAL,
    review_rank INTEGER,
    top_half INTEGER,
    true_code TEXT,
    is_fusion_error INTEGER,
    PRIMARY KEY (run_id, segment_id)
);
CREATE TABLE IF NOT EXISTS disagreement (
    run_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    review_rank INTEGER,
    urgency_score REAL,
    competing_pair TEXT,
    cause_code TEXT,
    attribution_json TEXT,
    model_labels_json TEXT,
    PRIMARY KEY (run_id, segment_id)
);
CREATE TABLE IF NOT EXISTS disagreement_history (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    recorded_at TEXT NOT NULL,
    review_rank INTEGER,
    urgency_score REAL,
    fusion_code TEXT,
    competing_pair TEXT,
    cause_code TEXT,
    attribution_json TEXT
);
CREATE TABLE IF NOT EXISTS review_note (
    review_id INTEGER PRIMARY KEY AUTOINCREMENT,
    segment_id TEXT NOT NULL,
    conclusion_code TEXT NOT NULL,
    conclusion_zh TEXT,
    reviewer TEXT,
    note TEXT,
    run_id TEXT,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS current_review (
    segment_id TEXT PRIMARY KEY,
    conclusion_code TEXT NOT NULL,
    conclusion_zh TEXT,
    reviewer TEXT,
    note TEXT,
    review_id INTEGER,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_disagreement_history_segment ON disagreement_history(segment_id);
CREATE INDEX IF NOT EXISTS idx_review_note_segment ON review_note(segment_id);
"""


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


class ReviewStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def save_run_meta(
        self,
        run_id: str,
        started_at: str,
        input_dir: str,
        output_dir: str,
        seed: int,
        config: dict[str, Any],
        metrics: dict[str, Any] | None = None,
        resource: dict[str, Any] | None = None,
        finished_at: str | None = None,
    ) -> None:
        self.conn.execute(
            """INSERT OR REPLACE INTO run_meta
               (run_id, started_at, finished_at, input_dir, output_dir, seed,
                config_json, metrics_json, resource_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
            (
                run_id, started_at, finished_at or utc_now(), input_dir, output_dir, seed,
                json.dumps(config, ensure_ascii=False, sort_keys=True),
                json.dumps(metrics or {}, ensure_ascii=False, sort_keys=True),
                json.dumps(resource or {}, ensure_ascii=False, sort_keys=True),
            ),
        )
        self.conn.commit()

    def save_predictions(
        self,
        run_id: str,
        probability_rows: Iterable[dict[str, Any]],
        result_rows: Iterable[dict[str, Any]],
        disagreement_rows: Iterable[dict[str, Any]],
        append_history: bool = True,
    ) -> None:
        self.conn.executemany(
            """INSERT OR REPLACE INTO model_probability
               (run_id, segment_id, model_name, class_code, probability, predicted_label)
               VALUES (:run_id, :segment_id, :model_name, :class_code, :probability, :predicted_label)""",
            list(probability_rows),
        )
        self.conn.executemany(
            """INSERT OR REPLACE INTO segment_result
               (run_id, segment_id, fusion_code, fusion_label_zh, fusion_confidence,
                in_holdout, is_disagreement, urgency_score, review_rank, top_half,
                true_code, is_fusion_error)
               VALUES (:run_id, :segment_id, :fusion_code, :fusion_label_zh, :fusion_confidence,
                :in_holdout, :is_disagreement, :urgency_score, :review_rank, :top_half,
                :true_code, :is_fusion_error)""",
            list(result_rows),
        )
        disagreements = list(disagreement_rows)
        self.conn.executemany(
            """INSERT OR REPLACE INTO disagreement
               (run_id, segment_id, review_rank, urgency_score, competing_pair,
                cause_code, attribution_json, model_labels_json)
               VALUES (:run_id, :segment_id, :review_rank, :urgency_score, :competing_pair,
                :cause_code, :attribution_json, :model_labels_json)""",
            disagreements,
        )
        if append_history:
            recorded_at = utc_now()
            self.conn.executemany(
                """INSERT INTO disagreement_history
                   (run_id, segment_id, recorded_at, review_rank, urgency_score,
                    fusion_code, competing_pair, cause_code, attribution_json)
                   VALUES (:run_id, :segment_id, :recorded_at, :review_rank, :urgency_score,
                    :fusion_code, :competing_pair, :cause_code, :attribution_json)""",
                [{
                    "run_id": row["run_id"],
                    "segment_id": row["segment_id"],
                    "recorded_at": recorded_at,
                    "review_rank": row.get("review_rank"),
                    "urgency_score": row.get("urgency_score"),
                    "fusion_code": row.get("fusion_code"),
                    "competing_pair": row.get("competing_pair"),
                    "cause_code": row.get("cause_code"),
                    "attribution_json": row.get("attribution_json"),
                } for row in disagreements],
            )
        self.conn.commit()

    def add_review(
        self,
        segment_id: str,
        conclusion_code: str,
        conclusion_zh: str,
        reviewer: str = "analyst",
        note: str = "",
        run_id: str | None = None,
    ) -> int:
        created_at = utc_now()
        cursor = self.conn.execute(
            """INSERT INTO review_note
               (segment_id, conclusion_code, conclusion_zh, reviewer, note, run_id, created_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)""",
            (segment_id, conclusion_code, conclusion_zh, reviewer, note, run_id, created_at),
        )
        review_id = int(cursor.lastrowid)
        self.conn.execute(
            """INSERT INTO current_review
               (segment_id, conclusion_code, conclusion_zh, reviewer, note, review_id, updated_at)
               VALUES (?, ?, ?, ?, ?, ?, ?)
               ON CONFLICT(segment_id) DO UPDATE SET
                 conclusion_code=excluded.conclusion_code,
                 conclusion_zh=excluded.conclusion_zh,
                 reviewer=excluded.reviewer,
                 note=excluded.note,
                 review_id=excluded.review_id,
                 updated_at=excluded.updated_at""",
            (segment_id, conclusion_code, conclusion_zh, reviewer, note, review_id, created_at),
        )
        self.conn.commit()
        return review_id

    def current_review(self, segment_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM current_review WHERE segment_id=?", (segment_id,)
        ).fetchone()
        return dict(row) if row else None

    def all_current_reviews(self) -> dict[str, dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM current_review").fetchall()
        return {row["segment_id"]: dict(row) for row in rows}

    def segment_history(self, segment_id: str) -> dict[str, Any]:
        reviews = [dict(row) for row in self.conn.execute(
            "SELECT * FROM review_note WHERE segment_id=? ORDER BY review_id", (segment_id,)
        ).fetchall()]
        disagreements = [dict(row) for row in self.conn.execute(
            """SELECT * FROM disagreement_history WHERE segment_id=? ORDER BY history_id""",
            (segment_id,),
        ).fetchall()]
        latest_run = self.conn.execute(
            """SELECT r.* FROM segment_result r
               JOIN run_meta m ON m.run_id=r.run_id
               WHERE r.segment_id=? ORDER BY m.started_at DESC, r.run_id DESC LIMIT 1""",
            (segment_id,),
        ).fetchone()
        probabilities = [dict(row) for row in self.conn.execute(
            """SELECT p.* FROM model_probability p
               JOIN run_meta m ON m.run_id=p.run_id
               WHERE p.segment_id=? ORDER BY m.started_at DESC, p.model_name, p.class_code""",
            (segment_id,),
        ).fetchall()]
        return {
            "segment_id": segment_id,
            "current_review": self.current_review(segment_id),
            "review_history": reviews,
            "disagreement_history": disagreements,
            "latest_result": dict(latest_run) if latest_run else None,
            "latest_probabilities": probabilities,
        }

    def latest_run_id(self) -> str | None:
        row = self.conn.execute(
            "SELECT run_id FROM run_meta ORDER BY started_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        return str(row["run_id"]) if row else None
