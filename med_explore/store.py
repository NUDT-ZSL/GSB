"""SQLite persistence for exposure decisions, budgets and coverage events."""

from __future__ import annotations

import json
import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Any, Iterable, Iterator


SCHEMA = """
CREATE TABLE IF NOT EXISTS resources (
    resource_id TEXT PRIMARY KEY,
    body_part TEXT NOT NULL,
    signs_json TEXT NOT NULL,
    quality_score REAL NOT NULL,
    uploaded_at TEXT NOT NULL,
    title TEXT NOT NULL DEFAULT '',
    raw_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS exposure_events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    event_key TEXT NOT NULL UNIQUE,
    source TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    query_id TEXT NOT NULL,
    query_date TEXT NOT NULL,
    position INTEGER NOT NULL,
    is_exploration INTEGER NOT NULL DEFAULT 0,
    cost REAL NOT NULL DEFAULT 0.0,
    clicked INTEGER NOT NULL DEFAULT 0,
    theme_tags_json TEXT NOT NULL DEFAULT '[]',
    score REAL,
    selection_score REAL
);

CREATE INDEX IF NOT EXISTS idx_exposure_date
    ON exposure_events(query_date, resource_id);
CREATE INDEX IF NOT EXISTS idx_exposure_resource
    ON exposure_events(resource_id, query_date);

CREATE TABLE IF NOT EXISTS query_decisions (
    decision_id INTEGER PRIMARY KEY AUTOINCREMENT,
    decision_key TEXT NOT NULL UNIQUE,
    query_id TEXT NOT NULL,
    query_date TEXT NOT NULL,
    query_text TEXT NOT NULL,
    status TEXT NOT NULL,
    budget_total INTEGER NOT NULL,
    budget_before REAL NOT NULL,
    budget_after REAL NOT NULL,
    result_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_decision_date
    ON query_decisions(query_date, query_id);

CREATE TABLE IF NOT EXISTS attribution_records (
    attribution_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT NOT NULL,
    query_id TEXT NOT NULL,
    query_date TEXT NOT NULL,
    resource_id TEXT NOT NULL,
    category TEXT NOT NULL,
    match_score REAL NOT NULL,
    rank_score REAL NOT NULL,
    position INTEGER,
    position_type TEXT NOT NULL,
    clicked INTEGER NOT NULL DEFAULT 0,
    exposure_count INTEGER NOT NULL DEFAULT 0,
    evidence_json TEXT NOT NULL,
    record_json TEXT NOT NULL,
    UNIQUE(run_key, resource_id)
);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


class ExplorationStore:
    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path, timeout=30.0)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA journal_mode=WAL")
        self.conn.execute("PRAGMA synchronous=NORMAL")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "ExplorationStore":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    @contextmanager
    def transaction(self) -> Iterator[sqlite3.Connection]:
        try:
            yield self.conn
            self.conn.commit()
        except Exception:
            self.conn.rollback()
            raise

    def sync_resources(self, resources: Iterable[dict[str, Any]]) -> None:
        with self.conn:
            for resource in resources:
                self.conn.execute(
                    """
                    INSERT INTO resources
                        (resource_id, body_part, signs_json, quality_score,
                         uploaded_at, title, raw_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    ON CONFLICT(resource_id) DO UPDATE SET
                        body_part=excluded.body_part,
                        signs_json=excluded.signs_json,
                        quality_score=excluded.quality_score,
                        uploaded_at=excluded.uploaded_at,
                        title=excluded.title,
                        raw_json=excluded.raw_json
                    """,
                    (
                        resource["resource_id"],
                        resource["body_part"],
                        _json(resource["signs"]),
                        float(resource["quality_score"]),
                        resource["uploaded_at"],
                        resource.get("title", ""),
                        _json(resource),
                    ),
                )

    def get_resources(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM resources ORDER BY resource_id"
        ).fetchall()
        return [
            {
                "resource_id": row["resource_id"],
                "body_part": row["body_part"],
                "signs": json.loads(row["signs_json"]),
                "quality_score": row["quality_score"],
                "uploaded_at": row["uploaded_at"],
                "title": row["title"],
            }
            for row in rows
        ]

    def has_resource(self, resource_id: str) -> bool:
        row = self.conn.execute(
            "SELECT 1 FROM resources WHERE resource_id = ?", (resource_id,)
        ).fetchone()
        return row is not None

    def insert_event(
        self,
        event: dict[str, Any],
        *,
        conn: sqlite3.Connection | None = None,
    ) -> None:
        target = conn or self.conn
        target.execute(
            """
            INSERT OR IGNORE INTO exposure_events
                (event_key, source, resource_id, query_id, query_date, position,
                 is_exploration, cost, clicked, theme_tags_json, score,
                 selection_score)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_key"],
                event.get("source", "kernel"),
                event["resource_id"],
                event.get("query_id", ""),
                event["query_date"],
                int(event["position"]),
                int(bool(event.get("is_exploration", False))),
                float(event.get("cost", 0.0)),
                int(bool(event.get("clicked", False))),
                _json(event.get("theme_tags", [])),
                event.get("score"),
                event.get("selection_score"),
            ),
        )
        if conn is None:
            self.conn.commit()

    def event_exists(self, event_key: str) -> bool:
        return (
            self.conn.execute(
                "SELECT 1 FROM exposure_events WHERE event_key = ?", (event_key,)
            ).fetchone()
            is not None
        )

    def save_decision(
        self,
        decision_key: str,
        query: dict[str, Any],
        result: dict[str, Any],
        events: list[dict[str, Any]],
    ) -> None:
        with self.transaction() as conn:
            for event in events:
                self.insert_event(event, conn=conn)
            conn.execute(
                """
                INSERT INTO query_decisions
                    (decision_key, query_id, query_date, query_text, status,
                     budget_total, budget_before, budget_after, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    decision_key,
                    query["query_id"],
                    query["query_date"],
                    query["query_text"],
                    result.get("status", "ok"),
                    int(query["budget_total"]),
                    float(result.get("budget_before", 0.0)),
                    float(result.get("remaining_budget", 0.0)),
                    _json(result),
                ),
            )

    def get_decision(self, decision_key: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT result_json FROM query_decisions WHERE decision_key = ?",
            (decision_key,),
        ).fetchone()
        return json.loads(row["result_json"]) if row else None

    def list_decisions(
        self,
        query_dates: Iterable[str] | None = None,
    ) -> list[dict[str, Any]]:
        if query_dates is None:
            rows = self.conn.execute(
                "SELECT * FROM query_decisions ORDER BY query_date, decision_id"
            ).fetchall()
        else:
            dates = sorted(set(query_dates))
            if not dates:
                return []
            placeholders = ",".join("?" for _ in dates)
            rows = self.conn.execute(
                f"""
                SELECT * FROM query_decisions
                WHERE query_date IN ({placeholders})
                ORDER BY query_date, decision_id
                """,
                dates,
            ).fetchall()
        decisions: list[dict[str, Any]] = []
        for row in rows:
            result = json.loads(row["result_json"])
            decisions.append(
                {
                    "decision_key": row["decision_key"],
                    "query_id": row["query_id"],
                    "query_date": row["query_date"],
                    "result": result,
                }
            )
        return decisions

    def decision_keys(self, query_dates: Iterable[str] | None = None) -> list[str]:
        return [
            decision["decision_key"]
            for decision in self.list_decisions(query_dates)
        ]

    def daily_spent(self, query_date: str) -> float:
        row = self.conn.execute(
            """
            SELECT COALESCE(SUM(cost), 0.0) AS spent
            FROM exposure_events
            WHERE query_date = ? AND source = 'kernel' AND is_exploration = 1
            """,
            (query_date,),
        ).fetchone()
        return float(row["spent"])

    def spent_by_date(self) -> dict[str, float]:
        rows = self.conn.execute(
            """
            SELECT query_date, COALESCE(SUM(cost), 0.0) AS spent
            FROM exposure_events
            WHERE source = 'kernel' AND is_exploration = 1
            GROUP BY query_date
            ORDER BY query_date
            """
        ).fetchall()
        return {row["query_date"]: float(row["spent"]) for row in rows}

    def resource_stats(self) -> dict[str, dict[str, int]]:
        rows = self.conn.execute(
            """
            SELECT resource_id,
                   COUNT(*) AS exposures,
                   COALESCE(SUM(clicked), 0) AS clicks
            FROM exposure_events
            GROUP BY resource_id
            """
        ).fetchall()
        return {
            row["resource_id"]: {
                "exposure_count": int(row["exposures"]),
                "click_count": int(row["clicks"]),
            }
            for row in rows
        }

    def exposure_history(
        self,
        query_date: str | None = None,
        resource_id: str | None = None,
    ) -> list[dict[str, Any]]:
        clauses: list[str] = []
        parameters: list[Any] = []
        if query_date is not None:
            clauses.append("query_date = ?")
            parameters.append(query_date)
        if resource_id is not None:
            clauses.append("resource_id = ?")
            parameters.append(resource_id)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = self.conn.execute(
            f"""
            SELECT * FROM exposure_events
            {where}
            ORDER BY query_date, event_id
            """,
            parameters,
        ).fetchall()
        result: list[dict[str, Any]] = []
        for row in rows:
            result.append(
                {
                    "event_id": row["event_id"],
                    "event_key": row["event_key"],
                    "source": row["source"],
                    "resource_id": row["resource_id"],
                    "query_id": row["query_id"],
                    "query_date": row["query_date"],
                    "position": row["position"],
                    "is_exploration": bool(row["is_exploration"]),
                    "cost": row["cost"],
                    "clicked": bool(row["clicked"]),
                    "theme_tags": json.loads(row["theme_tags_json"]),
                    "score": row["score"],
                    "selection_score": row["selection_score"],
                }
            )
        return result

    def iter_exposure_events(self) -> list[dict[str, Any]]:
        return self.exposure_history()

    def record_click(
        self,
        query_id: str,
        resource_id: str,
        position: int | None = None,
    ) -> bool:
        """Mark one matching unclicked impression as clicked.

        Repeated calls are harmless once every impression has been marked.
        """

        clause = "query_id = ? AND resource_id = ? AND clicked = 0"
        params: list[Any] = [query_id, resource_id]
        if position is not None:
            clause += " AND position = ?"
            params.append(position)
        with self.conn:
            row = self.conn.execute(
                f"""
                SELECT event_id FROM exposure_events
                WHERE {clause}
                ORDER BY query_date, position, event_id
                LIMIT 1
                """,
                params,
            ).fetchone()
            if row is None:
                return False
            self.conn.execute(
                "UPDATE exposure_events SET clicked = 1 WHERE event_id = ?",
                (row["event_id"],),
            )
        return True

    def save_attribution_run(
        self,
        run_key: str,
        records: list[dict[str, Any]],
    ) -> None:
        with self.transaction() as conn:
            conn.execute(
                "DELETE FROM attribution_records WHERE run_key = ?", (run_key,)
            )
            for record in records:
                evidence = {
                    key: record.get(key)
                    for key in (
                        "query_id",
                        "query_date",
                        "match_score",
                        "rank_score",
                        "position",
                        "position_type",
                        "exposure_count",
                        "click_count",
                        "evidence",
                    )
                }
                conn.execute(
                    """
                    INSERT INTO attribution_records
                        (run_key, query_id, query_date, resource_id, category,
                         match_score, rank_score, position, position_type,
                         clicked, exposure_count, evidence_json, record_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_key,
                        record.get("query_id", ""),
                        record.get("query_date", ""),
                        record["resource_id"],
                        record["category"],
                        float(record.get("match_score", 0.0)),
                        float(record.get("rank_score", 0.0)),
                        record.get("position"),
                        record.get("position_type", "none"),
                        int(record.get("click_count", 0)),
                        int(record.get("exposure_count", 0)),
                        _json(evidence),
                        _json(record),
                    ),
                )
