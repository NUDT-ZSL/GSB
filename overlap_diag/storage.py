from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .errors import BusinessError
from .util import DEFAULT_DB_PATH, canonical_json, digest, rounded


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS evaluations (
    run_id INTEGER PRIMARY KEY AUTOINCREMENT,
    created_at TEXT NOT NULL,
    scheme_id TEXT NOT NULL,
    scheme_digest TEXT NOT NULL,
    events_digest TEXT NOT NULL,
    input_digest TEXT NOT NULL,
    input_version INTEGER NOT NULL,
    scenario TEXT NOT NULL,
    scenario_context_json TEXT NOT NULL DEFAULT '[]',
    startup_share_threshold REAL NOT NULL,
    bucket_count INTEGER NOT NULL,
    overlap_ratio REAL NOT NULL,
    avg_step_us REAL NOT NULL,
    step_total_us REAL NOT NULL,
    communication_wait_us REAL NOT NULL,
    gpu_tail_wait_us REAL NOT NULL,
    comm_idle_wait_us REAL NOT NULL,
    communication_batches INTEGER NOT NULL,
    communication_launches INTEGER NOT NULL,
    metrics_json TEXT NOT NULL,
    timeline_json TEXT NOT NULL,
    attribution_json TEXT NOT NULL,
    recommendation_json TEXT
);
CREATE INDEX IF NOT EXISTS idx_evaluations_scheme_run
    ON evaluations(scheme_id, run_id DESC);
CREATE INDEX IF NOT EXISTS idx_evaluations_scheme_digest
    ON evaluations(scheme_id, input_digest);
"""


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        connection = sqlite3.connect(str(path), timeout=15)
    except sqlite3.Error as exc:
        raise BusinessError(
            "E_HISTORY",
            f"cannot open SQLite database: {path}: {exc}",
            details={"path": str(path)},
        ) from exc
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode=WAL")
    connection.executescript(SCHEMA_SQL)
    return connection


def input_digest(
    *,
    scheme: dict[str, Any],
    events_digest: str,
    scenario: str,
    startup_share_threshold: float,
    scenario_context: Any | None = None,
) -> str:
    return digest(
        {
            "scheme": scheme,
            "events_digest": events_digest,
            "scenario": scenario,
            "startup_share_threshold": startup_share_threshold,
            "scenario_context": scenario_context or [],
        }
    )


def store_evaluation(
    db_path: str | Path,
    *,
    events: dict[str, Any],
    scheme: dict[str, Any],
    simulation: dict[str, Any],
    recommendation: dict[str, Any] | None = None,
    scenario_context: Any | None = None,
) -> dict[str, Any]:
    events_digest = digest(events)
    scheme_digest = digest(scheme)
    scenario = simulation["scenario"]
    threshold = float(simulation["startup_share_threshold"])
    digest_value = input_digest(
        scheme=scheme,
        events_digest=events_digest,
        scenario=scenario,
        startup_share_threshold=threshold,
        scenario_context=scenario_context,
    )
    metrics = simulation["summary"]
    attributions = []
    for step in simulation["steps"]:
        attributions.extend(step["wait_records"])

    try:
        with _connect(db_path) as connection:
            existing = connection.execute(
                """
                SELECT input_version
                FROM evaluations
                WHERE scheme_id = ? AND input_digest = ?
                ORDER BY run_id DESC
                LIMIT 1
                """,
                (scheme["scheme_id"], digest_value),
            ).fetchone()
            if existing is not None:
                input_version = int(existing["input_version"])
            else:
                row = connection.execute(
                    "SELECT MAX(input_version) AS version FROM evaluations WHERE scheme_id = ?",
                    (scheme["scheme_id"],),
                ).fetchone()
                input_version = int(row["version"] or 0) + 1

            created_at = datetime.now(timezone.utc).isoformat(timespec="microseconds")
            cursor = connection.execute(
                """
                INSERT INTO evaluations (
                    created_at, scheme_id, scheme_digest, events_digest,
                    input_digest, input_version, scenario,
                    scenario_context_json, startup_share_threshold,
                    bucket_count, overlap_ratio,
                    avg_step_us, step_total_us, communication_wait_us,
                    gpu_tail_wait_us, comm_idle_wait_us,
                    communication_batches, communication_launches,
                    metrics_json, timeline_json, attribution_json,
                    recommendation_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    created_at,
                    scheme["scheme_id"],
                    scheme_digest,
                    events_digest,
                    digest_value,
                    input_version,
                    scenario,
                    canonical_json(scenario_context or []),
                    threshold,
                    int(simulation["bucket_count"]),
                    float(metrics["overlap_ratio"]),
                    float(metrics["avg_step_us"]),
                    float(metrics["step_total_us"]),
                    float(metrics["communication_wait_us"]),
                    float(metrics["gpu_tail_wait_us"]),
                    float(metrics["comm_idle_wait_us"]),
                    int(metrics["communication_batches"]),
                    int(metrics["communication_launches"]),
                    canonical_json(simulation),
                    canonical_json(simulation),
                    canonical_json(attributions),
                    canonical_json(recommendation) if recommendation is not None else None,
                ),
            )
            run_id = int(cursor.lastrowid)
    except sqlite3.Error as exc:
        raise BusinessError(
            "E_HISTORY",
            f"cannot store evaluation history: {exc}",
            details={"path": str(db_path), "scheme_id": scheme["scheme_id"]},
        ) from exc

    return {
        "run_id": run_id,
        "scheme_id": scheme["scheme_id"],
        "input_version": input_version,
        "input_digest": digest_value,
        "created_at": created_at,
    }


def _metric_diff(current: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
    fields = (
        "overlap_ratio",
        "avg_step_us",
        "step_total_us",
        "communication_wait_us",
        "gpu_tail_wait_us",
        "comm_idle_wait_us",
        "communication_batches",
        "communication_launches",
    )
    if previous is None:
        return {
            field: {"previous": None, "current": current[field], "delta": None}
            for field in fields
        }
    return {
        field: {
            "previous": previous[field],
            "current": current[field],
            "delta": (
                rounded(float(current[field]) - float(previous[field]))
                if field != "communication_batches" and field != "communication_launches"
                else int(current[field]) - int(previous[field])
            ),
        }
        for field in fields
    }


def get_history(
    db_path: str | Path,
    *,
    scheme_id: str | None = None,
    limit: int = 20,
) -> dict[str, Any]:
    if limit < 1:
        raise BusinessError("E_HISTORY", "history limit must be at least 1")
    path = Path(db_path)
    if not path.exists():
        return {"ok": True, "database": str(path), "scheme_id": scheme_id, "runs": []}
    try:
        with _connect(path) as connection:
            if scheme_id:
                rows = connection.execute(
                    """
                    SELECT * FROM evaluations
                    WHERE scheme_id = ?
                    ORDER BY run_id ASC
                    """,
                    (scheme_id,),
                ).fetchall()
            else:
                rows = connection.execute(
                    "SELECT * FROM evaluations ORDER BY run_id ASC"
                ).fetchall()
    except sqlite3.Error as exc:
        raise BusinessError(
            "E_HISTORY",
            f"cannot read evaluation history: {exc}",
            details={"path": str(path), "scheme_id": scheme_id},
        ) from exc

    previous_by_scheme: dict[str, dict[str, Any]] = {}
    all_runs = []
    for row in rows:
        timeline = json.loads(row["timeline_json"])
        metrics = {
            "bucket_count": row["bucket_count"],
            "overlap_ratio": row["overlap_ratio"],
            "avg_step_us": row["avg_step_us"],
            "step_total_us": row["step_total_us"],
            "communication_wait_us": row["communication_wait_us"],
            "gpu_tail_wait_us": row["gpu_tail_wait_us"],
            "comm_idle_wait_us": row["comm_idle_wait_us"],
            "communication_batches": row["communication_batches"],
            "communication_launches": row["communication_launches"],
        }
        previous = previous_by_scheme.get(row["scheme_id"])
        all_runs.append(
            {
                "run_id": row["run_id"],
                "created_at": row["created_at"],
                "scheme_id": row["scheme_id"],
                "scheme_digest": row["scheme_digest"],
                "events_digest": row["events_digest"],
                "input_digest": row["input_digest"],
                "input_digest_short": row["input_digest"][:12],
                "input_version": row["input_version"],
                "scenario": row["scenario"],
                "scenario_context": json.loads(row["scenario_context_json"]),
                "startup_share_threshold": row["startup_share_threshold"],
                "metrics": metrics,
                "metric_diff": _metric_diff(metrics, previous),
                "input_changed_from_previous": (
                    previous is None or previous["input_digest"] != row["input_digest"]
                ),
                "timeline": timeline,
                "attributions": json.loads(row["attribution_json"]),
                "recommendation": (
                    json.loads(row["recommendation_json"])
                    if row["recommendation_json"]
                    else None
                ),
            }
        )
        previous_by_scheme[row["scheme_id"]] = {
            **metrics,
            "input_digest": row["input_digest"],
        }
    runs = all_runs[-limit:]
    return {
        "ok": True,
        "database": str(path),
        "scheme_id": scheme_id,
        "run_count": len(runs),
        "runs": runs,
    }

