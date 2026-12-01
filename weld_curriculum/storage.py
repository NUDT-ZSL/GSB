from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence

from .config import CLASS_NAMES, FEATURE_NAMES, PipelineConfig
from .difficulty import BucketBoundaries
from .errors import BusinessError
from .records import SampleRecord
from .trainer import RoundRecord


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS samples (
    sample_id TEXT PRIMARY KEY,
    label TEXT NOT NULL,
    rust_area REAL NOT NULL,
    pitting_depth REAL NOT NULL,
    crack_length REAL NOT NULL,
    edge_contrast REAL NOT NULL,
    image_blur REAL NOT NULL,
    texture_entropy REAL NOT NULL,
    initial_loss REAL NOT NULL,
    confidence REAL NOT NULL,
    analytic_difficulty REAL NOT NULL,
    difficulty_score REAL NOT NULL,
    difficulty_rank INTEGER NOT NULL,
    bucket TEXT NOT NULL,
    truth_bucket TEXT NOT NULL,
    feature_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS bucket_boundaries (
    snapshot_version TEXT PRIMARY KEY,
    lower_boundary REAL NOT NULL,
    upper_boundary REAL NOT NULL,
    easy_ratio REAL NOT NULL,
    upper_ratio REAL NOT NULL,
    interval_rule TEXT NOT NULL,
    source TEXT NOT NULL,
    truth_counts_json TEXT NOT NULL,
    sample_count INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS run_metadata (
    key TEXT PRIMARY KEY,
    value_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS validation_issues (
    issue_id INTEGER PRIMARY KEY AUTOINCREMENT,
    code TEXT NOT NULL,
    field TEXT NOT NULL,
    message TEXT NOT NULL,
    sample_id TEXT,
    round_no INTEGER,
    severity TEXT NOT NULL,
    details_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS round_metrics (
    strategy TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    strategy_id TEXT NOT NULL,
    train_loss REAL NOT NULL,
    eval_loss REAL NOT NULL,
    accuracy REAL NOT NULL,
    bucket_weights_json TEXT NOT NULL,
    bucket_distribution_json TEXT NOT NULL,
    class_distribution_json TEXT NOT NULL,
    class_bucket_distribution_json TEXT NOT NULL,
    PRIMARY KEY (strategy, round_no)
);

CREATE TABLE IF NOT EXISTS class_recalls (
    strategy TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    class_name TEXT NOT NULL,
    support INTEGER NOT NULL,
    correct INTEGER NOT NULL,
    recall REAL NOT NULL,
    PRIMARY KEY (strategy, round_no, class_name)
);

CREATE TABLE IF NOT EXISTS step_metrics (
    strategy TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    step INTEGER NOT NULL,
    batch_loss REAL NOT NULL,
    sample_ids_json TEXT NOT NULL,
    bucket_distribution_json TEXT NOT NULL,
    class_distribution_json TEXT NOT NULL,
    PRIMARY KEY (strategy, round_no, step)
);

CREATE TABLE IF NOT EXISTS sampling_events (
    strategy TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    step INTEGER NOT NULL,
    event_index INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    label TEXT NOT NULL,
    bucket TEXT NOT NULL,
    difficulty_score REAL NOT NULL,
    selection_rank INTEGER NOT NULL,
    PRIMARY KEY (strategy, round_no, event_index)
);

CREATE TABLE IF NOT EXISTS sample_round_metrics (
    strategy TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    loss REAL NOT NULL,
    predicted_label TEXT NOT NULL,
    correct INTEGER NOT NULL,
    sampled_count INTEGER NOT NULL,
    PRIMARY KEY (strategy, round_no, sample_id)
);

CREATE TABLE IF NOT EXISTS checkpoint_metadata (
    checkpoint_id INTEGER PRIMARY KEY AUTOINCREMENT,
    strategy_name TEXT NOT NULL,
    strategy_id TEXT NOT NULL,
    round_no INTEGER NOT NULL,
    checkpoint_path TEXT NOT NULL,
    bucket_snapshot_version TEXT NOT NULL,
    bucket_snapshot_hash TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    data_seed INTEGER NOT NULL,
    sample_count INTEGER NOT NULL,
    model_hash TEXT NOT NULL,
    created_at_utc TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_sampling_sample
ON sampling_events(strategy, sample_id, round_no);

CREATE INDEX IF NOT EXISTS idx_sample_round
ON sample_round_metrics(strategy, sample_id, round_no);
"""


def connect(path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def write_samples(
    connection: sqlite3.Connection,
    samples: Sequence[SampleRecord],
) -> None:
    rows = []
    for sample in samples:
        features = sample.feature_dict()
        rows.append(
            (
                sample.sample_id,
                sample.label,
                *(features[name] for name in FEATURE_NAMES),
                sample.initial_loss,
                sample.confidence,
                sample.analytic_difficulty,
                sample.difficulty_score,
                sample.rank,
                sample.bucket,
                sample.truth_bucket,
                _json(features),
            )
        )
    connection.executemany(
        """
        INSERT OR REPLACE INTO samples (
            sample_id, label, rust_area, pitting_depth, crack_length,
            edge_contrast, image_blur, texture_entropy, initial_loss,
            confidence, analytic_difficulty, difficulty_score,
            difficulty_rank, bucket, truth_bucket, feature_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    connection.commit()


def write_boundaries(
    connection: sqlite3.Connection,
    boundaries: BucketBoundaries,
    snapshot_version: str,
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO bucket_boundaries (
            snapshot_version, lower_boundary, upper_boundary, easy_ratio,
            upper_ratio, interval_rule, source, truth_counts_json,
            sample_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            snapshot_version,
            boundaries.lower,
            boundaries.upper,
            boundaries.ratios[0],
            boundaries.ratios[1],
            boundaries.interval_rule,
            boundaries.source,
            _json(boundaries.truth_counts),
            boundaries.sample_count,
        ),
    )
    connection.commit()


def write_metadata(connection: sqlite3.Connection, key: str, value: Any) -> None:
    connection.execute(
        "INSERT OR REPLACE INTO run_metadata (key, value_json) VALUES (?, ?)",
        (key, _json(value)),
    )
    connection.commit()


def write_validation_issues(
    connection: sqlite3.Connection,
    issues: Iterable[BusinessError],
    *,
    severity: str = "sample_skipped",
) -> None:
    rows = []
    for issue in issues:
        rows.append(
            (
                issue.code,
                issue.field,
                issue.message,
                issue.sample_id,
                issue.round_no,
                severity,
                _json(issue.details),
            )
        )
    connection.executemany(
        """
        INSERT INTO validation_issues (
            code, field, message, sample_id, round_no, severity, details_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        rows,
    )
    connection.commit()


def write_round(
    connection: sqlite3.Connection,
    strategy: str,
    record: RoundRecord,
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO round_metrics (
            strategy, round_no, strategy_id, train_loss, eval_loss, accuracy,
            bucket_weights_json, bucket_distribution_json,
            class_distribution_json, class_bucket_distribution_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            strategy,
            record.round_no,
            record.strategy_id,
            record.train_loss,
            record.eval_loss,
            record.accuracy,
            _json(record.bucket_weights),
            _json(record.bucket_distribution),
            _json(record.class_distribution),
            _json(record.class_bucket_distribution),
        ),
    )
    recall_rows = [
        (
            strategy,
            record.round_no,
            class_name,
            record.supports[class_name],
            record.correct_counts[class_name],
            record.recalls[class_name],
        )
        for class_name in CLASS_NAMES
    ]
    connection.executemany(
        """
        INSERT OR REPLACE INTO class_recalls (
            strategy, round_no, class_name, support, correct, recall
        ) VALUES (?, ?, ?, ?, ?, ?)
        """,
        recall_rows,
    )
    step_rows = [
        (
            strategy,
            step.round_no,
            step.step,
            step.batch_loss,
            _json(step.sample_ids),
            _json(step.bucket_distribution),
            _json(step.class_distribution),
        )
        for step in record.step_records
    ]
    connection.executemany(
        """
        INSERT OR REPLACE INTO step_metrics (
            strategy, round_no, step, batch_loss, sample_ids_json,
            bucket_distribution_json, class_distribution_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        step_rows,
    )
    draw_rows = [
        (
            strategy,
            record.round_no,
            draw.step,
            draw.event_index,
            draw.sample_id,
            draw.label,
            draw.bucket,
            draw.difficulty_score,
            draw.selection_rank,
        )
        for draw in record.sampling.draws
    ]
    connection.executemany(
        """
        INSERT OR REPLACE INTO sampling_events (
            strategy, round_no, step, event_index, sample_id, label,
            bucket, difficulty_score, selection_rank
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        draw_rows,
    )
    trace_rows = [
        (
            strategy,
            record.round_no,
            sample_id,
            record.per_sample_loss[sample_id],
            record.predictions[sample_id],
            int(record.sample_correct[sample_id]),
            record.sampled_count[sample_id],
        )
        for sample_id in sorted(record.per_sample_loss)
    ]
    connection.executemany(
        """
        INSERT OR REPLACE INTO sample_round_metrics (
            strategy, round_no, sample_id, loss, predicted_label, correct,
            sampled_count
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        trace_rows,
    )
    connection.commit()


def fetch_round_metrics(
    connection: sqlite3.Connection, strategy: str
) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT * FROM round_metrics
        WHERE strategy = ?
        ORDER BY round_no
        """,
        (strategy,),
    ).fetchall()
    recalls = connection.execute(
        """
        SELECT round_no, class_name, support, correct, recall
        FROM class_recalls
        WHERE strategy = ?
        ORDER BY round_no, class_name
        """,
        (strategy,),
    ).fetchall()
    recall_map: dict[int, dict[str, dict[str, Any]]] = {}
    for row in recalls:
        recall_map.setdefault(row["round_no"], {})[row["class_name"]] = {
            "support": row["support"],
            "correct": row["correct"],
            "recall": row["recall"],
        }
    result = []
    for row in rows:
        result.append(
            {
                "strategy_id": row["strategy_id"],
                "round_no": row["round_no"],
                "train_loss": row["train_loss"],
                "eval_loss": row["eval_loss"],
                "accuracy": row["accuracy"],
                "bucket_weights": json.loads(row["bucket_weights_json"]),
                "bucket_distribution": json.loads(row["bucket_distribution_json"]),
                "class_distribution": json.loads(row["class_distribution_json"]),
                "class_bucket_distribution": json.loads(
                    row["class_bucket_distribution_json"]
                ),
                "recalls": {
                    class_name: recall_map[row["round_no"]][class_name]["recall"]
                    for class_name in CLASS_NAMES
                },
                "supports": {
                    class_name: recall_map[row["round_no"]][class_name]["support"]
                    for class_name in CLASS_NAMES
                },
                "correct_counts": {
                    class_name: recall_map[row["round_no"]][class_name]["correct"]
                    for class_name in CLASS_NAMES
                },
            }
        )
    return result


def fetch_samples(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute("SELECT * FROM samples ORDER BY sample_id").fetchall()
    return [dict(row) for row in rows]


def fetch_validation_issues(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT code, field, message, sample_id, round_no, severity, details_json
        FROM validation_issues
        ORDER BY issue_id
        """
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["details"] = json.loads(item.pop("details_json"))
        result.append(item)
    return result


def fetch_checkpoints(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT strategy_name, strategy_id, round_no, checkpoint_path,
               bucket_snapshot_version, bucket_snapshot_hash, config_hash,
               data_seed, sample_count, model_hash, created_at_utc
        FROM checkpoint_metadata
        ORDER BY checkpoint_id
        """
    ).fetchall()
    return [dict(row) for row in rows]


def record_checkpoint_metadata(
    connection: sqlite3.Connection,
    *,
    strategy_name: str,
    strategy_id: str,
    round_no: int,
    checkpoint_path: str,
    bucket_snapshot_version: str,
    bucket_snapshot_hash: str,
    config_hash: str,
    data_seed: int,
    sample_count: int,
    model_hash: str,
    created_at_utc: str,
) -> None:
    connection.execute(
        """
        INSERT INTO checkpoint_metadata (
            strategy_name, strategy_id, round_no, checkpoint_path,
            bucket_snapshot_version, bucket_snapshot_hash, config_hash,
            data_seed, sample_count, model_hash, created_at_utc
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            strategy_name,
            strategy_id,
            round_no,
            checkpoint_path,
            bucket_snapshot_version,
            bucket_snapshot_hash,
            config_hash,
            data_seed,
            sample_count,
            model_hash,
            created_at_utc,
        ),
    )
    connection.commit()


def write_config_metadata(
    connection: sqlite3.Connection,
    config: PipelineConfig,
    *,
    seed: int,
    sample_count: int,
) -> None:
    write_metadata(connection, "round_config", config.rounds.to_dict())
    write_metadata(connection, "difficulty_config", config.difficulty.__dict__)
    write_metadata(connection, "pipeline_identity", {
        "seed": seed,
        "sample_count": sample_count,
        "class_names": list(CLASS_NAMES),
        "feature_names": list(FEATURE_NAMES),
    })
