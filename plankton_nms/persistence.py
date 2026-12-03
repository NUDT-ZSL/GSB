"""Transactional SQLite persistence and ledger lookup."""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .analysis import CategoryDeviation
from .config import RunConfig
from .operators import NMSResult
from .synthesis import CandidateBatch

_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        seed INTEGER NOT NULL,
        iou_threshold REAL NOT NULL,
        confidence_min REAL NOT NULL,
        implementation TEXT NOT NULL,
        candidate_count INTEGER NOT NULL,
        retained_count INTEGER NOT NULL,
        prefiltered_count INTEGER NOT NULL,
        suppressed_count INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        config_json TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS candidates (
        run_id TEXT NOT NULL,
        candidate_id INTEGER NOT NULL,
        category_id INTEGER NOT NULL,
        view_id INTEGER NOT NULL,
        group_id INTEGER NOT NULL,
        x REAL NOT NULL,
        y REAL NOT NULL,
        width REAL NOT NULL,
        height REAL NOT NULL,
        score REAL NOT NULL,
        PRIMARY KEY (run_id, candidate_id),
        FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS retained_boxes (
        run_id TEXT NOT NULL,
        candidate_id INTEGER NOT NULL,
        category_id INTEGER NOT NULL,
        view_id INTEGER NOT NULL,
        x REAL NOT NULL,
        y REAL NOT NULL,
        width REAL NOT NULL,
        height REAL NOT NULL,
        score REAL NOT NULL,
        PRIMARY KEY (run_id, candidate_id),
        FOREIGN KEY (run_id, candidate_id)
            REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS suppression_ledger (
        run_id TEXT NOT NULL,
        candidate_id INTEGER NOT NULL,
        source_id INTEGER NOT NULL,
        category_id INTEGER NOT NULL,
        iou REAL NOT NULL,
        PRIMARY KEY (run_id, candidate_id),
        FOREIGN KEY (run_id, candidate_id)
            REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE,
        FOREIGN KEY (run_id, source_id)
            REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS prefilter_ledger (
        run_id TEXT NOT NULL,
        candidate_id INTEGER NOT NULL,
        category_id INTEGER NOT NULL,
        score REAL NOT NULL,
        confidence_min REAL NOT NULL,
        PRIMARY KEY (run_id, candidate_id),
        FOREIGN KEY (run_id, candidate_id)
            REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS truth_retained (
        run_id TEXT NOT NULL,
        category_id INTEGER NOT NULL,
        candidate_id INTEGER NOT NULL,
        PRIMARY KEY (run_id, category_id, candidate_id),
        FOREIGN KEY (run_id, candidate_id)
            REFERENCES candidates(run_id, candidate_id) ON DELETE CASCADE
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS count_deviations (
        run_id TEXT NOT NULL,
        category_id INTEGER NOT NULL,
        retained_count INTEGER NOT NULL,
        truth_count INTEGER NOT NULL,
        deviation INTEGER NOT NULL,
        deviation_source TEXT NOT NULL,
        first_mismatch_id INTEGER,
        missing_truth_count INTEGER NOT NULL,
        extra_retained_count INTEGER NOT NULL,
        PRIMARY KEY (run_id, category_id),
        FOREIGN KEY (run_id) REFERENCES runs(run_id) ON DELETE CASCADE
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_candidates_run_category "
    "ON candidates(run_id, category_id)",
    "CREATE INDEX IF NOT EXISTS idx_retained_run_category "
    "ON retained_boxes(run_id, category_id)",
    "CREATE INDEX IF NOT EXISTS idx_suppression_run_category "
    "ON suppression_ledger(run_id, category_id)",
    "CREATE INDEX IF NOT EXISTS idx_prefilter_run_category "
    "ON prefilter_ledger(run_id, category_id)",
)


def _new_run_id(config: RunConfig, implementation: str) -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S.%fZ")
    suffix = uuid.uuid4().hex[:10]
    return (
        f"seed{config.seed}-iou{config.iou_threshold:.6g}-"
        f"conf{config.confidence_min:.6g}-{implementation}-{timestamp}-{suffix}"
    )


def _connect(db_path: str | Path) -> sqlite3.Connection:
    connection = sqlite3.connect(str(db_path), timeout=30.0, isolation_level=None)
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def write_run_to_sqlite(
    db_path: str | Path,
    batch: CandidateBatch,
    result: NMSResult,
    deviations: Iterable[CategoryDeviation],
    *,
    run_id: str | None = None,
) -> str:
    """Write one complete run in a single transaction.

    Validation and computation happen before this function is called. On any
    exception the whole transaction is rolled back, so a run never leaves a
    partially written set of ledgers.
    """

    database = Path(db_path)
    database.parent.mkdir(parents=True, exist_ok=True)
    actual_run_id = run_id or _new_run_id(result.config, result.implementation)
    created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")

    connection = _connect(database)
    try:
        connection.execute("BEGIN IMMEDIATE")
        for statement in _SCHEMA:
            connection.execute(statement)

        connection.execute(
            """
            INSERT INTO runs (
                run_id, seed, iou_threshold, confidence_min, implementation,
                candidate_count, retained_count, prefiltered_count,
                suppressed_count, created_at, config_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                actual_run_id,
                int(result.config.seed),
                float(result.config.iou_threshold),
                float(result.config.confidence_min),
                result.implementation,
                int(result.candidate_count),
                int(result.retained_count),
                int(result.prefiltered_count),
                int(result.suppressed_count),
                created_at,
                json.dumps(result.config.as_dict(), sort_keys=True),
            ),
        )

        candidate_rows = [
            (
                actual_run_id,
                int(batch.candidate_ids[row]),
                int(batch.category_ids[row]),
                int(batch.view_ids[row]),
                int(batch.group_ids[row]),
                float(batch.boxes[row, 0]),
                float(batch.boxes[row, 1]),
                float(batch.boxes[row, 2]),
                float(batch.boxes[row, 3]),
                float(batch.scores[row]),
            )
            for row in range(batch.candidate_count)
        ]
        connection.executemany(
            """
            INSERT INTO candidates (
                run_id, candidate_id, category_id, view_id, group_id,
                x, y, width, height, score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            candidate_rows,
        )

        retained_rows: list[tuple[Any, ...]] = []
        for candidate_id in result.retained_ids:
            row = batch.candidate_row(candidate_id)
            retained_rows.append(
                (
                    actual_run_id,
                    int(candidate_id),
                    int(batch.category_ids[row]),
                    int(batch.view_ids[row]),
                    float(batch.boxes[row, 0]),
                    float(batch.boxes[row, 1]),
                    float(batch.boxes[row, 2]),
                    float(batch.boxes[row, 3]),
                    float(batch.scores[row]),
                )
            )
        connection.executemany(
            """
            INSERT INTO retained_boxes (
                run_id, candidate_id, category_id, view_id,
                x, y, width, height, score
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            retained_rows,
        )

        connection.executemany(
            """
            INSERT INTO suppression_ledger (
                run_id, candidate_id, source_id, category_id, iou
            ) VALUES (?, ?, ?, ?, ?)
            """,
            [
                (
                    actual_run_id,
                    int(entry.candidate_id),
                    int(entry.source_id),
                    int(entry.category_id),
                    float(entry.iou),
                )
                for entry in result.suppression_ledger
            ],
        )

        prefilter_rows = [
            (
                actual_run_id,
                int(decision.candidate_id),
                int(decision.category_id),
                float(batch.scores[batch.candidate_row(decision.candidate_id)]),
                float(result.config.confidence_min),
            )
            for decision in sorted(
                (
                    decision
                    for decision in result.decisions.values()
                    if decision.status == "prefiltered"
                ),
                key=lambda value: value.candidate_id,
            )
        ]
        connection.executemany(
            """
            INSERT INTO prefilter_ledger (
                run_id, candidate_id, category_id, score, confidence_min
            ) VALUES (?, ?, ?, ?, ?)
            """,
            prefilter_rows,
        )

        truth_rows = [
            (actual_run_id, int(category_id), int(candidate_id))
            for category_id, truth_ids in sorted(batch.truth_ids.items())
            for candidate_id in truth_ids
        ]
        connection.executemany(
            """
            INSERT INTO truth_retained (run_id, category_id, candidate_id)
            VALUES (?, ?, ?)
            """,
            truth_rows,
        )

        connection.executemany(
            """
            INSERT INTO count_deviations (
                run_id, category_id, retained_count, truth_count,
                deviation, deviation_source, first_mismatch_id,
                missing_truth_count, extra_retained_count
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            [
                (
                    actual_run_id,
                    int(entry.category_id),
                    int(entry.retained_count),
                    int(entry.truth_count),
                    int(entry.deviation),
                    entry.deviation_source,
                    None
                    if entry.first_mismatch_id is None
                    else int(entry.first_mismatch_id),
                    int(entry.missing_truth_count),
                    int(entry.extra_retained_count),
                )
                for entry in deviations
            ],
        )
        connection.execute("COMMIT")
    except Exception:
        try:
            connection.execute("ROLLBACK")
        except sqlite3.Error:
            pass
        raise
    finally:
        connection.close()
    return actual_run_id


def list_runs(db_path: str | Path) -> list[dict[str, Any]]:
    database = Path(db_path)
    if not database.exists():
        raise FileNotFoundError(f"database not found: {database}")
    connection = _connect(database)
    try:
        rows = connection.execute(
            """
            SELECT run_id, seed, iou_threshold, confidence_min, implementation,
                   candidate_count, retained_count, prefiltered_count,
                   suppressed_count, created_at
            FROM runs
            ORDER BY created_at DESC, rowid DESC
            """
        ).fetchall()
    finally:
        connection.close()
    return [
        {
            "run_id": row[0],
            "seed": row[1],
            "iou_threshold": row[2],
            "confidence_min": row[3],
            "implementation": row[4],
            "candidate_count": row[5],
            "retained_count": row[6],
            "prefiltered_count": row[7],
            "suppressed_count": row[8],
            "created_at": row[9],
        }
        for row in rows
    ]


def latest_run_id(db_path: str | Path) -> str:
    runs = list_runs(db_path)
    if not runs:
        raise LookupError("database contains no runs")
    return str(runs[0]["run_id"])


def _resolve_run(connection: sqlite3.Connection, run_id: str | None) -> str:
    if run_id is not None:
        row = connection.execute(
            "SELECT run_id FROM runs WHERE run_id = ?", (str(run_id),)
        ).fetchone()
        if row is None:
            raise LookupError(f"run not found: {run_id}")
        return str(run_id)
    row = connection.execute(
        "SELECT run_id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
    ).fetchone()
    if row is None:
        raise LookupError("database contains no runs")
    return str(row[0])


def _candidate_record(row: Iterable[Any] | None) -> dict[str, Any] | None:
    if row is None:
        return None
    values = tuple(row)
    return {
        "candidate_id": values[0],
        "category_id": values[1],
        "view_id": values[2],
        "x": values[3],
        "y": values[4],
        "width": values[5],
        "height": values[6],
        "score": values[7],
    }


def query_candidate(
    db_path: str | Path,
    candidate_id: int,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    database = Path(db_path)
    if not database.exists():
        raise FileNotFoundError(f"database not found: {database}")
    connection = _connect(database)
    try:
        actual_run_id = _resolve_run(connection, run_id)
        candidate = connection.execute(
            """
            SELECT candidate_id, category_id, view_id,
                   x, y, width, height, score
            FROM candidates
            WHERE run_id = ? AND candidate_id = ?
            """,
            (actual_run_id, int(candidate_id)),
        ).fetchone()
        if candidate is None:
            raise LookupError(
                f"candidate {candidate_id} not found in run {actual_run_id}"
            )

        retained = connection.execute(
            """
            SELECT candidate_id, category_id, view_id,
                   x, y, width, height, score
            FROM retained_boxes
            WHERE run_id = ? AND candidate_id = ?
            """,
            (actual_run_id, int(candidate_id)),
        ).fetchone()
        suppression = connection.execute(
            """
            SELECT s.source_id, s.category_id, s.iou
            FROM suppression_ledger AS s
            WHERE s.run_id = ? AND s.candidate_id = ?
            """,
            (actual_run_id, int(candidate_id)),
        ).fetchone()
        prefilter = connection.execute(
            """
            SELECT category_id, score, confidence_min
            FROM prefilter_ledger
            WHERE run_id = ? AND candidate_id = ?
            """,
            (actual_run_id, int(candidate_id)),
        ).fetchone()

        source_record = None
        source_iou = None
        if suppression is not None:
            source_id, source_category, source_iou = suppression
            source_row = connection.execute(
                """
                SELECT candidate_id, category_id, view_id,
                       x, y, width, height, score
                FROM candidates
                WHERE run_id = ? AND candidate_id = ?
                """,
                (actual_run_id, int(source_id)),
            ).fetchone()
            source_record = _candidate_record(source_row)

        if retained is not None:
            decision = "retained"
        elif suppression is not None:
            decision = "suppressed"
        elif prefilter is not None:
            decision = "prefiltered"
        else:
            decision = "unclassified"

        return {
            "run_id": actual_run_id,
            "candidate": _candidate_record(candidate),
            "decision": decision,
            "retained": retained is not None,
            "suppressed_by": (
                None
                if suppression is None
                else {
                    "source_id": int(suppression[0]),
                    "category_id": int(suppression[1]),
                    "iou": float(suppression[2]),
                    "source_candidate": source_record,
                }
            ),
            "prefilter": (
                None
                if prefilter is None
                else {
                    "category_id": int(prefilter[0]),
                    "score": float(prefilter[1]),
                    "confidence_min": float(prefilter[2]),
                }
            ),
            "source_iou": None if source_iou is None else float(source_iou),
        }
    finally:
        connection.close()


def query_category(
    db_path: str | Path,
    category_id: int,
    *,
    run_id: str | None = None,
) -> dict[str, Any]:
    database = Path(db_path)
    if not database.exists():
        raise FileNotFoundError(f"database not found: {database}")
    connection = _connect(database)
    try:
        actual_run_id = _resolve_run(connection, run_id)
        candidate_count = connection.execute(
            """
            SELECT COUNT(*) FROM candidates
            WHERE run_id = ? AND category_id = ?
            """,
            (actual_run_id, int(category_id)),
        ).fetchone()[0]
        if candidate_count == 0:
            raise LookupError(
                f"category {category_id} not found in run {actual_run_id}"
            )

        deviation = connection.execute(
            """
            SELECT retained_count, truth_count, deviation, deviation_source,
                   first_mismatch_id, missing_truth_count, extra_retained_count
            FROM count_deviations
            WHERE run_id = ? AND category_id = ?
            """,
            (actual_run_id, int(category_id)),
        ).fetchone()
        retained_ids = [
            int(row[0])
            for row in connection.execute(
                """
                SELECT candidate_id FROM retained_boxes
                WHERE run_id = ? AND category_id = ?
                ORDER BY candidate_id
                """,
                (actual_run_id, int(category_id)),
            )
        ]
        suppressed = [
            {
                "candidate_id": int(row[0]),
                "source_id": int(row[1]),
                "iou": float(row[2]),
            }
            for row in connection.execute(
                """
                SELECT candidate_id, source_id, iou FROM suppression_ledger
                WHERE run_id = ? AND category_id = ?
                ORDER BY candidate_id
                """,
                (actual_run_id, int(category_id)),
            )
        ]
        prefiltered = [
            {
                "candidate_id": int(row[0]),
                "score": float(row[1]),
                "confidence_min": float(row[2]),
            }
            for row in connection.execute(
                """
                SELECT candidate_id, score, confidence_min FROM prefilter_ledger
                WHERE run_id = ? AND category_id = ?
                ORDER BY candidate_id
                """,
                (actual_run_id, int(category_id)),
            )
        ]
        truth_ids = [
            int(row[0])
            for row in connection.execute(
                """
                SELECT candidate_id FROM truth_retained
                WHERE run_id = ? AND category_id = ?
                ORDER BY candidate_id
                """,
                (actual_run_id, int(category_id)),
            )
        ]

        return {
            "run_id": actual_run_id,
            "category_id": int(category_id),
            "candidate_count": int(candidate_count),
            "retained_ids": retained_ids,
            "suppression_ledger": suppressed,
            "prefilter_ledger": prefiltered,
            "truth_ids": truth_ids,
            "count_deviation": (
                None
                if deviation is None
                else {
                    "retained_count": int(deviation[0]),
                    "truth_count": int(deviation[1]),
                    "deviation": int(deviation[2]),
                    "deviation_source": deviation[3],
                    "first_mismatch_id": (
                        None if deviation[4] is None else int(deviation[4])
                    ),
                    "missing_truth_count": int(deviation[5]),
                    "extra_retained_count": int(deviation[6]),
                }
            ),
        }
    finally:
        connection.close()
