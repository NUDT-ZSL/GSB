from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .config import utc_now


SCHEMA = """
CREATE TABLE IF NOT EXISTS experiment_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    pipeline_id TEXT NOT NULL,
    config_id TEXT NOT NULL UNIQUE,
    stage TEXT NOT NULL,
    model_id TEXT NOT NULL,
    model_path TEXT NOT NULL,
    model_size_bytes INTEGER NOT NULL,
    dataset_id TEXT NOT NULL,
    dataset_manifest_path TEXT NOT NULL,
    dataset_manifest_sha256 TEXT NOT NULL,
    validation_samples INTEGER NOT NULL,
    accuracy REAL NOT NULL,
    avg_latency_ms REAL NOT NULL,
    latency_p50_ms REAL NOT NULL,
    latency_p95_ms REAL NOT NULL,
    latency_p99_ms REAL NOT NULL,
    metrics_json TEXT NOT NULL,
    validation_manifest_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS training_epochs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    experiment_id INTEGER NOT NULL,
    epoch INTEGER NOT NULL,
    train_loss REAL NOT NULL,
    val_accuracy REAL NOT NULL,
    extra_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(experiment_id, epoch)
);

CREATE TABLE IF NOT EXISTS benchmark_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    pipeline_id TEXT NOT NULL,
    config_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    model_path TEXT NOT NULL,
    model_size_bytes INTEGER NOT NULL,
    batch_size INTEGER NOT NULL,
    batch_count INTEGER NOT NULL,
    image_count INTEGER NOT NULL,
    total_duration_ms REAL NOT NULL,
    throughput_images_per_sec REAL NOT NULL,
    latency_mean_ms REAL NOT NULL,
    latency_p50_ms REAL NOT NULL,
    latency_p95_ms REAL NOT NULL,
    latency_p99_ms REAL NOT NULL,
    latency_min_ms REAL NOT NULL,
    latency_max_ms REAL NOT NULL,
    per_image_latency_p50_ms REAL NOT NULL,
    per_image_latency_p95_ms REAL NOT NULL,
    per_image_latency_p99_ms REAL NOT NULL,
    dataset_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    details_json TEXT NOT NULL,
    UNIQUE(run_id, config_id, batch_size)
);

CREATE TABLE IF NOT EXISTS batch_records (
    batch_id TEXT PRIMARY KEY,
    request_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    batch_size INTEGER NOT NULL,
    processing_ms REAL NOT NULL,
    status TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS inference_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    request_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    image_index INTEGER NOT NULL,
    class_id INTEGER NOT NULL,
    confidence REAL NOT NULL,
    filename TEXT,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_experiment_stage
    ON experiment_records(pipeline_id, stage);
CREATE INDEX IF NOT EXISTS idx_inference_batch
    ON inference_records(batch_id);
CREATE INDEX IF NOT EXISTS idx_benchmark_config
    ON benchmark_records(pipeline_id, config_id, batch_size);

CREATE VIEW IF NOT EXISTS experiments AS
    SELECT * FROM experiment_records;
CREATE VIEW IF NOT EXISTS performance_metrics AS
    SELECT * FROM benchmark_records;
CREATE VIEW IF NOT EXISTS predictions AS
    SELECT * FROM inference_records;
"""


class ExperimentDB:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.initialize()

    def connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.path, timeout=30.0)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA journal_mode=WAL")
        connection.execute("PRAGMA synchronous=NORMAL")
        return connection

    def initialize(self) -> None:
        with self.connect() as connection:
            connection.executescript(SCHEMA)

    def upsert_experiment(self, record: dict[str, Any]) -> int:
        fields = [
            "pipeline_id",
            "config_id",
            "stage",
            "model_id",
            "model_path",
            "model_size_bytes",
            "dataset_id",
            "dataset_manifest_path",
            "dataset_manifest_sha256",
            "validation_samples",
            "accuracy",
            "avg_latency_ms",
            "latency_p50_ms",
            "latency_p95_ms",
            "latency_p99_ms",
            "metrics_json",
            "validation_manifest_json",
        ]
        values = dict(record)
        values.setdefault("created_at", utc_now())
        placeholders = ", ".join("?" for _ in fields)
        updates = ", ".join(
            f"{field}=excluded.{field}" for field in fields if field != "config_id"
        )
        parameters = [values.get(field) for field in fields]
        with self.connect() as connection:
            connection.execute(
                f"""
                INSERT INTO experiment_records ({", ".join(fields)}, created_at)
                VALUES ({placeholders}, ?)
                ON CONFLICT(config_id) DO UPDATE SET
                    {updates},
                    created_at=excluded.created_at
                """,
                [*parameters, values["created_at"]],
            )
            row = connection.execute(
                "SELECT id FROM experiment_records WHERE config_id = ?",
                (values["config_id"],),
            ).fetchone()
        if row is None:
            raise RuntimeError("failed to persist experiment record")
        return int(row["id"])

    def replace_epochs(
        self, experiment_id: int, epochs: Iterable[dict[str, Any]]
    ) -> None:
        with self.connect() as connection:
            connection.execute(
                "DELETE FROM training_epochs WHERE experiment_id = ?",
                (experiment_id,),
            )
            for item in epochs:
                connection.execute(
                    """
                    INSERT INTO training_epochs
                        (experiment_id, epoch, train_loss, val_accuracy, extra_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        experiment_id,
                        int(item["epoch"]),
                        float(item["train_loss"]),
                        float(item["val_accuracy"]),
                        json.dumps(item.get("extra", {}), sort_keys=True),
                        utc_now(),
                    ),
                )

    def insert_benchmark(self, record: dict[str, Any]) -> int:
        fields = [
            "run_id",
            "pipeline_id",
            "config_id",
            "model_id",
            "model_path",
            "model_size_bytes",
            "batch_size",
            "batch_count",
            "image_count",
            "total_duration_ms",
            "throughput_images_per_sec",
            "latency_mean_ms",
            "latency_p50_ms",
            "latency_p95_ms",
            "latency_p99_ms",
            "latency_min_ms",
            "latency_max_ms",
            "per_image_latency_p50_ms",
            "per_image_latency_p95_ms",
            "per_image_latency_p99_ms",
            "dataset_id",
            "details_json",
        ]
        values = dict(record)
        values.setdefault("created_at", utc_now())
        placeholders = ", ".join("?" for _ in fields)
        with self.connect() as connection:
            cursor = connection.execute(
                f"""
                INSERT INTO benchmark_records ({", ".join(fields)}, created_at)
                VALUES ({placeholders}, ?)
                ON CONFLICT(run_id, config_id, batch_size) DO UPDATE SET
                    batch_count=excluded.batch_count,
                    image_count=excluded.image_count,
                    total_duration_ms=excluded.total_duration_ms,
                    throughput_images_per_sec=excluded.throughput_images_per_sec,
                    latency_mean_ms=excluded.latency_mean_ms,
                    latency_p50_ms=excluded.latency_p50_ms,
                    latency_p95_ms=excluded.latency_p95_ms,
                    latency_p99_ms=excluded.latency_p99_ms,
                    latency_min_ms=excluded.latency_min_ms,
                    latency_max_ms=excluded.latency_max_ms,
                    per_image_latency_p50_ms=excluded.per_image_latency_p50_ms,
                    per_image_latency_p95_ms=excluded.per_image_latency_p95_ms,
                    per_image_latency_p99_ms=excluded.per_image_latency_p99_ms,
                    details_json=excluded.details_json,
                    created_at=excluded.created_at
                """,
                [*(values.get(field) for field in fields), values["created_at"]],
            )
            return int(cursor.lastrowid)

    def record_batch(
        self,
        *,
        batch_id: str,
        request_id: str,
        model_id: str,
        processing_ms: float,
        results: list[dict[str, Any]],
    ) -> list[int]:
        created_at = utc_now()
        record_ids: list[int] = []
        with self.connect() as connection:
            connection.execute(
                """
                INSERT INTO batch_records
                    (batch_id, request_id, model_id, batch_size, processing_ms, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    request_id,
                    model_id,
                    len(results),
                    float(processing_ms),
                    "ok",
                    created_at,
                ),
            )
            for item in results:
                cursor = connection.execute(
                    """
                    INSERT INTO inference_records
                        (batch_id, request_id, model_id, image_index, class_id,
                         confidence, filename, created_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        batch_id,
                        request_id,
                        model_id,
                        int(item["index"]),
                        int(item["class_id"]),
                        float(item["confidence"]),
                        item.get("filename"),
                        created_at,
                    ),
                )
                record_ids.append(int(cursor.lastrowid))
        return record_ids

    def latest_experiment(
        self, stage: str, pipeline_id: str | None = None
    ) -> dict[str, Any] | None:
        query = "SELECT * FROM experiment_records WHERE stage = ?"
        parameters: list[Any] = [stage]
        if pipeline_id is not None:
            query += " AND pipeline_id = ?"
            parameters.append(pipeline_id)
        query += " ORDER BY id DESC LIMIT 1"
        with self.connect() as connection:
            row = connection.execute(query, parameters).fetchone()
        return dict(row) if row is not None else None

    def stage_records(self, pipeline_id: str) -> dict[str, dict[str, Any]]:
        result: dict[str, dict[str, Any]] = {}
        with self.connect() as connection:
            for stage in ("baseline", "quantized", "distilled"):
                row = connection.execute(
                    """
                    SELECT * FROM experiment_records
                    WHERE pipeline_id = ? AND stage = ?
                    ORDER BY id DESC LIMIT 1
                    """,
                    (pipeline_id, stage),
                ).fetchone()
                if row is not None:
                    result[stage] = dict(row)
        return result

    def latest_pipeline_id(self) -> str | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT pipeline_id FROM experiment_records ORDER BY id DESC LIMIT 1"
            ).fetchone()
        return str(row["pipeline_id"]) if row is not None else None

    def epochs_for(self, experiment_id: int) -> list[dict[str, Any]]:
        with self.connect() as connection:
            rows = connection.execute(
                """
                SELECT epoch, train_loss, val_accuracy, extra_json
                FROM training_epochs WHERE experiment_id = ?
                ORDER BY epoch
                """,
                (experiment_id,),
            ).fetchall()
        return [
            {
                "epoch": int(row["epoch"]),
                "train_loss": float(row["train_loss"]),
                "val_accuracy": float(row["val_accuracy"]),
                "extra": json.loads(row["extra_json"]),
            }
            for row in rows
        ]

    def benchmarks(
        self, pipeline_id: str, *, run_id: str | None = None
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM benchmark_records WHERE pipeline_id = ?"
        parameters: list[Any] = [pipeline_id]
        if run_id is not None:
            query += " AND run_id = ?"
            parameters.append(run_id)
        query += " ORDER BY model_id, batch_size"
        with self.connect() as connection:
            rows = connection.execute(query, parameters).fetchall()
        return [dict(row) for row in rows]

    def inference_count(self) -> int:
        with self.connect() as connection:
            return int(
                connection.execute("SELECT COUNT(*) FROM inference_records").fetchone()[0]
            )

    def record_for_id(self, record_id: int) -> dict[str, Any] | None:
        with self.connect() as connection:
            row = connection.execute(
                "SELECT * FROM inference_records WHERE id = ?", (record_id,)
            ).fetchone()
        return dict(row) if row is not None else None
