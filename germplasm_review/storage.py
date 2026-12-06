from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _load(value: str | None, default: Any) -> Any:
    if not value:
        return default
    try:
        return json.loads(value)
    except json.JSONDecodeError:
        return default


class SQLiteStore:
    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        Path(self.path).parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self._initialize()

    def _initialize(self) -> None:
        self.connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS applications (
                application_id TEXT PRIMARY KEY,
                text TEXT NOT NULL,
                normalized_text TEXT NOT NULL,
                normalized_tokens_json TEXT NOT NULL,
                thresholded_labels_json TEXT NOT NULL,
                labels_json TEXT NOT NULL,
                probabilities_json TEXT NOT NULL,
                corrections_json TEXT NOT NULL,
                violations_json TEXT NOT NULL,
                review_items_json TEXT NOT NULL,
                feature_dimension INTEGER NOT NULL,
                training_samples INTEGER NOT NULL,
                unknown_feature_count INTEGER NOT NULL,
                threshold_version TEXT NOT NULL,
                hierarchy_version TEXT NOT NULL,
                model_version TEXT NOT NULL,
                source_type TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS application_revisions (
                revision_id INTEGER PRIMARY KEY AUTOINCREMENT,
                application_id TEXT NOT NULL,
                revision_no INTEGER NOT NULL,
                previous_snapshot_json TEXT NOT NULL,
                new_snapshot_json TEXT NOT NULL,
                feature_dimension INTEGER NOT NULL,
                threshold_version TEXT NOT NULL,
                created_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_revisions_application
                ON application_revisions(application_id, revision_no);

            CREATE TABLE IF NOT EXISTS run_metadata (
                key TEXT PRIMARY KEY,
                value_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            """
        )
        self.connection.commit()

    @staticmethod
    def _now() -> str:
        return datetime.now(timezone.utc).isoformat()

    @staticmethod
    def _snapshot(result: dict[str, Any]) -> dict[str, Any]:
        keys = (
            "application_id",
            "text",
            "normalized_text",
            "normalized_tokens",
            "thresholded_labels",
            "labels",
            "probabilities",
            "corrections",
            "violations",
            "review_items",
            "feature_dimension",
            "training_samples",
            "unknown_feature_count",
            "threshold_version",
            "hierarchy_version",
            "model_version",
            "source_type",
        )
        return {key: result.get(key) for key in keys}

    def upsert_application(self, result: dict[str, Any]) -> dict[str, Any]:
        now = self._now()
        previous = self.connection.execute(
            "SELECT * FROM applications WHERE application_id = ?",
            (result["application_id"],),
        ).fetchone()
        snapshot = self._snapshot(result)
        revision_written = False

        with self.connection:
            if previous is not None:
                previous_snapshot = {
                    "application_id": previous["application_id"],
                    "text": previous["text"],
                    "normalized_text": previous["normalized_text"],
                    "normalized_tokens": _load(previous["normalized_tokens_json"], []),
                    "thresholded_labels": _load(previous["thresholded_labels_json"], []),
                    "labels": _load(previous["labels_json"], []),
                    "probabilities": _load(previous["probabilities_json"], {}),
                    "corrections": _load(previous["corrections_json"], []),
                    "violations": _load(previous["violations_json"], []),
                    "review_items": _load(previous["review_items_json"], []),
                    "feature_dimension": previous["feature_dimension"],
                    "training_samples": previous["training_samples"],
                    "unknown_feature_count": previous["unknown_feature_count"],
                    "threshold_version": previous["threshold_version"],
                    "hierarchy_version": previous["hierarchy_version"],
                    "model_version": previous["model_version"],
                    "source_type": previous["source_type"],
                }
                revision_count = self.connection.execute(
                    "SELECT COUNT(*) FROM application_revisions WHERE application_id = ?",
                    (result["application_id"],),
                ).fetchone()[0]
                self.connection.execute(
                    """
                    INSERT INTO application_revisions (
                        application_id, revision_no, previous_snapshot_json,
                        new_snapshot_json, feature_dimension, threshold_version, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        result["application_id"],
                        revision_count + 1,
                        _json(previous_snapshot),
                        _json(snapshot),
                        result["feature_dimension"],
                        result["threshold_version"],
                        now,
                    ),
                )
                revision_written = True

            self.connection.execute(
                """
                INSERT INTO applications (
                    application_id, text, normalized_text, normalized_tokens_json,
                    thresholded_labels_json, labels_json, probabilities_json,
                    corrections_json, violations_json, review_items_json,
                    feature_dimension, training_samples, unknown_feature_count,
                    threshold_version, hierarchy_version, model_version,
                    source_type, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(application_id) DO UPDATE SET
                    text = excluded.text,
                    normalized_text = excluded.normalized_text,
                    normalized_tokens_json = excluded.normalized_tokens_json,
                    thresholded_labels_json = excluded.thresholded_labels_json,
                    labels_json = excluded.labels_json,
                    probabilities_json = excluded.probabilities_json,
                    corrections_json = excluded.corrections_json,
                    violations_json = excluded.violations_json,
                    review_items_json = excluded.review_items_json,
                    feature_dimension = excluded.feature_dimension,
                    training_samples = excluded.training_samples,
                    unknown_feature_count = excluded.unknown_feature_count,
                    threshold_version = excluded.threshold_version,
                    hierarchy_version = excluded.hierarchy_version,
                    model_version = excluded.model_version,
                    source_type = excluded.source_type,
                    updated_at = excluded.updated_at
                """,
                (
                    result["application_id"],
                    result["text"],
                    result["normalized_text"],
                    _json(result["normalized_tokens"]),
                    _json(result["thresholded_labels"]),
                    _json(result["labels"]),
                    _json(result["probabilities"]),
                    _json(result["corrections"]),
                    _json(result["violations"]),
                    _json(result["review_items"]),
                    result["feature_dimension"],
                    result["training_samples"],
                    result["unknown_feature_count"],
                    result["threshold_version"],
                    result["hierarchy_version"],
                    result["model_version"],
                    result["source_type"],
                    now,
                ),
            )
        return {
            "application_id": result["application_id"],
            "replaced_existing": previous is not None,
            "revision_written": revision_written,
            "updated_at": now,
        }

    def query_application(self, application_id: str) -> dict[str, Any] | None:
        row = self.connection.execute(
            "SELECT * FROM applications WHERE application_id = ?",
            (application_id,),
        ).fetchone()
        if row is None:
            return None
        revisions = self.connection.execute(
            "SELECT * FROM application_revisions WHERE application_id = ? ORDER BY revision_no",
            (application_id,),
        ).fetchall()
        return {
            "application_id": row["application_id"],
            "text": row["text"],
            "normalized_text": row["normalized_text"],
            "normalized_tokens": _load(row["normalized_tokens_json"], []),
            "thresholded_labels": _load(row["thresholded_labels_json"], []),
            "labels": _load(row["labels_json"], []),
            "probabilities": _load(row["probabilities_json"], {}),
            "corrections": _load(row["corrections_json"], []),
            "violations": _load(row["violations_json"], []),
            "review_items": _load(row["review_items_json"], []),
            "feature_dimension": row["feature_dimension"],
            "training_samples": row["training_samples"],
            "unknown_feature_count": row["unknown_feature_count"],
            "threshold_version": row["threshold_version"],
            "hierarchy_version": row["hierarchy_version"],
            "model_version": row["model_version"],
            "source_type": row["source_type"],
            "updated_at": row["updated_at"],
            "revisions": [
                {
                    "revision_id": revision["revision_id"],
                    "revision_no": revision["revision_no"],
                    "previous_snapshot": _load(revision["previous_snapshot_json"], {}),
                    "new_snapshot": _load(revision["new_snapshot_json"], {}),
                    "feature_dimension": revision["feature_dimension"],
                    "threshold_version": revision["threshold_version"],
                    "created_at": revision["created_at"],
                }
                for revision in revisions
            ],
        }

    def write_run_metadata(self, key: str, value: Any) -> None:
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO run_metadata (key, value_json, updated_at)
                VALUES (?, ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value_json = excluded.value_json,
                    updated_at = excluded.updated_at
                """,
                (key, _json(value), self._now()),
            )

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "SQLiteStore":
        return self

    def __exit__(self, exc_type, exc, traceback) -> None:
        self.close()
