"""SQLite persistence for repeatable batch-level coverage reports."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .analysis import BatchAnalysis
from .evaluation import EvaluationResult

SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    batch_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    created_at TEXT NOT NULL,
    definitions_path TEXT NOT NULL,
    samples_path TEXT NOT NULL,
    definitions_sha256 TEXT NOT NULL,
    samples_sha256 TEXT NOT NULL,
    total_samples INTEGER NOT NULL,
    layerable_samples INTEGER NOT NULL,
    unlayerable_samples INTEGER NOT NULL,
    unlayerable_rate REAL NOT NULL,
    reference_layer_count INTEGER NOT NULL,
    evaluated_layer_count INTEGER NOT NULL,
    sparse_layer_count INTEGER NOT NULL,
    sparse_rate REAL NOT NULL,
    critical_sparse_layer_count INTEGER NOT NULL,
    uncovered_backbone_count INTEGER NOT NULL,
    uncovered_psa_interval_count INTEGER NOT NULL,
    uncovered_mw_interval_count INTEGER NOT NULL,
    aggregate_coverage REAL NOT NULL,
    aggregate_actual_expected_ratio REAL NOT NULL,
    gap_count INTEGER NOT NULL,
    condition_not_driven_gap_count INTEGER NOT NULL,
    sampling_bias_gap_count INTEGER NOT NULL,
    pending_gap_count INTEGER NOT NULL,
    verdict TEXT NOT NULL,
    conclusion TEXT NOT NULL,
    definitions_json TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    config_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS sample_assignments (
    batch_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    layerable INTEGER NOT NULL,
    backbone TEXT NOT NULL,
    psa_interval TEXT NOT NULL,
    mw_interval TEXT NOT NULL,
    condition_text TEXT NOT NULL,
    scaffold_raw TEXT NOT NULL,
    psa REAL,
    mw REAL,
    source_model TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    reason_text TEXT NOT NULL,
    raw_metadata_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, sample_id),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS unlayerable_records (
    batch_id TEXT NOT NULL,
    sample_id TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    reason_text TEXT NOT NULL,
    scaffold_raw TEXT NOT NULL,
    psa_raw_json TEXT NOT NULL,
    mw_raw_json TEXT NOT NULL,
    psa REAL,
    mw REAL,
    condition_text TEXT NOT NULL,
    source_model TEXT NOT NULL,
    raw_metadata_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, sample_id),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS layer_evaluations (
    batch_id TEXT NOT NULL,
    backbone TEXT NOT NULL,
    psa_interval TEXT NOT NULL,
    mw_interval TEXT NOT NULL,
    backbone_label TEXT NOT NULL,
    psa_label TEXT NOT NULL,
    mw_label TEXT NOT NULL,
    psa_min REAL,
    psa_max REAL,
    psa_include_min INTEGER NOT NULL,
    psa_include_max INTEGER NOT NULL,
    mw_min REAL,
    mw_max REAL,
    mw_include_min INTEGER NOT NULL,
    mw_include_max INTEGER NOT NULL,
    actual_count INTEGER NOT NULL,
    expected_count REAL NOT NULL,
    expected_share REAL NOT NULL,
    coverage_score REAL,
    coverage_ratio REAL,
    threshold REAL NOT NULL,
    is_sparse INTEGER NOT NULL,
    deviation_direction TEXT NOT NULL,
    deficit REAL NOT NULL,
    surplus REAL NOT NULL,
    in_reference INTEGER NOT NULL,
    is_critical INTEGER NOT NULL,
    PRIMARY KEY (batch_id, backbone, psa_interval, mw_interval),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS dimension_coverage (
    batch_id TEXT NOT NULL,
    dimension TEXT NOT NULL,
    target TEXT NOT NULL,
    label TEXT NOT NULL,
    canonical TEXT,
    interval_id TEXT,
    min_value REAL,
    max_value REAL,
    include_min INTEGER,
    include_max INTEGER,
    actual_count INTEGER NOT NULL,
    expected_count REAL NOT NULL,
    expected_share REAL NOT NULL,
    coverage_score REAL,
    coverage_ratio REAL,
    threshold REAL NOT NULL,
    is_sparse INTEGER NOT NULL,
    is_absent INTEGER NOT NULL,
    critical INTEGER NOT NULL,
    deficit REAL NOT NULL,
    surplus REAL NOT NULL,
    deviation_direction TEXT NOT NULL,
    PRIMARY KEY (batch_id, dimension, target),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS coverage_gaps (
    batch_id TEXT NOT NULL,
    gap_id TEXT NOT NULL,
    gap_source TEXT NOT NULL,
    gap_type TEXT NOT NULL,
    gap_scope TEXT NOT NULL,
    backbone TEXT NOT NULL,
    backbone_label TEXT NOT NULL,
    psa_interval TEXT NOT NULL,
    psa_label TEXT NOT NULL,
    psa_min REAL,
    psa_max REAL,
    psa_include_min INTEGER,
    psa_include_max INTEGER,
    mw_interval TEXT NOT NULL,
    mw_label TEXT NOT NULL,
    mw_min REAL,
    mw_max REAL,
    mw_include_min INTEGER,
    mw_include_max INTEGER,
    expected_share REAL,
    expected_count REAL,
    actual_count INTEGER NOT NULL,
    coverage_score REAL,
    threshold REAL,
    sample_deficit REAL NOT NULL,
    deficit_basis TEXT NOT NULL,
    affected_sample_count INTEGER NOT NULL,
    is_critical INTEGER NOT NULL,
    attribution TEXT NOT NULL,
    attribution_rationale TEXT NOT NULL,
    missing_evidence_json TEXT NOT NULL,
    missing_text_elements_json TEXT NOT NULL,
    text_evidence_json TEXT NOT NULL,
    model_evidence_json TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    raw_psa_json TEXT,
    raw_mw_json TEXT,
    source_sample_id TEXT,
    PRIMARY KEY (batch_id, gap_id),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS resampling_recommendations (
    batch_id TEXT NOT NULL,
    recommendation_id TEXT NOT NULL,
    gap_id TEXT NOT NULL,
    action TEXT NOT NULL,
    target_backbone TEXT NOT NULL,
    target_backbone_label TEXT NOT NULL,
    target_psa_interval TEXT NOT NULL,
    target_psa_label TEXT NOT NULL,
    target_psa_min REAL,
    target_psa_max REAL,
    target_mw_interval TEXT NOT NULL,
    target_mw_label TEXT NOT NULL,
    target_mw_min REAL,
    target_mw_max REAL,
    additional_samples INTEGER NOT NULL,
    target_cell_share REAL,
    target_mix_json TEXT NOT NULL,
    text_elements_json TEXT NOT NULL,
    required_evidence_json TEXT NOT NULL,
    suggested_condition_text TEXT NOT NULL,
    recommendation_text TEXT NOT NULL,
    PRIMARY KEY (batch_id, recommendation_id),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE,
    FOREIGN KEY (batch_id, gap_id) REFERENCES coverage_gaps(batch_id, gap_id)
        ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS conclusion_triggers (
    batch_id TEXT NOT NULL,
    trigger_id TEXT NOT NULL,
    severity TEXT NOT NULL,
    category TEXT NOT NULL,
    message TEXT NOT NULL,
    gap_id TEXT,
    attribution TEXT,
    value_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, trigger_id),
    FOREIGN KEY (batch_id) REFERENCES runs(batch_id) ON DELETE CASCADE
);

CREATE INDEX IF NOT EXISTS idx_layer_batch_sparse
    ON layer_evaluations(batch_id, is_sparse);
CREATE INDEX IF NOT EXISTS idx_gap_batch_attribution
    ON coverage_gaps(batch_id, attribution);
CREATE INDEX IF NOT EXISTS idx_gap_batch_source
    ON coverage_gaps(batch_id, gap_source);
CREATE INDEX IF NOT EXISTS idx_trigger_batch_severity
    ON conclusion_triggers(batch_id, severity);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _sha256(path: str | Path) -> str:
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(65536), b""):
            digest.update(chunk)
    return digest.hexdigest()


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.executescript(SCHEMA)
    return connection


def _insert_assignment(
    connection: sqlite3.Connection,
    batch_id: str,
    assignment: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO sample_assignments (
            batch_id, sample_id, layerable, backbone, psa_interval, mw_interval,
            condition_text, scaffold_raw, psa, mw, source_model,
            reason_codes_json, reason_text, raw_metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            assignment["sample_id"],
            int(assignment["layerable"]),
            assignment["backbone"],
            assignment["psa_interval"],
            assignment["mw_interval"],
            assignment["condition_text"],
            assignment["scaffold_raw"],
            assignment["psa"],
            assignment["mw"],
            assignment["source_model"],
            _json(assignment["reason_codes"]),
            assignment["reason_text"],
            _json(assignment["raw_metadata_json"]),
        ),
    )


def _insert_unlayerable(
    connection: sqlite3.Connection,
    batch_id: str,
    record: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO unlayerable_records (
            batch_id, sample_id, reason_codes_json, reason_text, scaffold_raw,
            psa_raw_json, mw_raw_json, psa, mw, condition_text, source_model,
            raw_metadata_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            record["sample_id"],
            _json(record["reason_codes"]),
            record["reason_text"],
            record["scaffold_raw"],
            _json(record["psa_raw"]),
            _json(record["mw_raw"]),
            record["psa"],
            record["mw"],
            record["condition_text"],
            record["source_model"],
            _json(record["raw_metadata_json"]),
        ),
    )


def _insert_layer(
    connection: sqlite3.Connection,
    batch_id: str,
    layer: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO layer_evaluations (
            batch_id, backbone, psa_interval, mw_interval,
            backbone_label, psa_label, mw_label,
            psa_min, psa_max, psa_include_min, psa_include_max,
            mw_min, mw_max, mw_include_min, mw_include_max,
            actual_count, expected_count, expected_share,
            coverage_score, coverage_ratio, threshold, is_sparse,
            deviation_direction, deficit, surplus, in_reference, is_critical
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            batch_id,
            layer["backbone"],
            layer["psa_interval"],
            layer["mw_interval"],
            layer["backbone_label"],
            layer["psa_label"],
            layer["mw_label"],
            layer["psa_min"],
            layer["psa_max"],
            int(layer["psa_include_min"]),
            int(layer["psa_include_max"]),
            layer["mw_min"],
            layer["mw_max"],
            int(layer["mw_include_min"]),
            int(layer["mw_include_max"]),
            layer["actual_count"],
            layer["expected_count"],
            layer["expected_share"],
            layer["coverage_score"],
            layer["coverage_ratio"],
            layer["threshold"],
            int(layer["is_sparse"]),
            layer["deviation_direction"],
            layer["deficit"],
            layer["surplus"],
            int(layer["in_reference"]),
            int(layer["is_critical"]),
        ),
    )


def _insert_dimension(
    connection: sqlite3.Connection,
    batch_id: str,
    dimension: str,
    row: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO dimension_coverage (
            batch_id, dimension, target, label, canonical, interval_id,
            min_value, max_value, include_min, include_max,
            actual_count, expected_count, expected_share,
            coverage_score, coverage_ratio, threshold, is_sparse,
            is_absent, critical, deficit, surplus, deviation_direction
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            batch_id,
            dimension,
            row["target"],
            row["label"],
            row.get("canonical"),
            row.get("interval_id"),
            row.get("min"),
            row.get("max"),
            None if row.get("include_min") is None else int(row["include_min"]),
            None if row.get("include_max") is None else int(row["include_max"]),
            row["actual_count"],
            row["expected_count"],
            row["expected_share"],
            row["coverage_score"],
            row["coverage_ratio"],
            row["threshold"],
            int(row["is_sparse"]),
            int(row["is_absent"]),
            int(row["critical"]),
            row["deficit"],
            row["surplus"],
            row["deviation_direction"],
        ),
    )


def _insert_gap(
    connection: sqlite3.Connection,
    batch_id: str,
    gap: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO coverage_gaps (
            batch_id, gap_id, gap_source, gap_type, gap_scope,
            backbone, backbone_label, psa_interval, psa_label,
            psa_min, psa_max, psa_include_min, psa_include_max,
            mw_interval, mw_label, mw_min, mw_max, mw_include_min, mw_include_max,
            expected_share, expected_count, actual_count, coverage_score, threshold,
            sample_deficit, deficit_basis, affected_sample_count, is_critical,
            attribution, attribution_rationale, missing_evidence_json,
            missing_text_elements_json, text_evidence_json, model_evidence_json,
            reason_codes_json, raw_psa_json, raw_mw_json, source_sample_id
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            batch_id,
            gap["gap_id"],
            gap["gap_source"],
            gap["gap_type"],
            gap["gap_scope"],
            gap["backbone"],
            gap["backbone_label"],
            gap["psa_interval"],
            gap["psa_label"],
            gap["psa_min"],
            gap["psa_max"],
            None if gap["psa_include_min"] is None else int(gap["psa_include_min"]),
            None if gap["psa_include_max"] is None else int(gap["psa_include_max"]),
            gap["mw_interval"],
            gap["mw_label"],
            gap["mw_min"],
            gap["mw_max"],
            None if gap["mw_include_min"] is None else int(gap["mw_include_min"]),
            None if gap["mw_include_max"] is None else int(gap["mw_include_max"]),
            gap["expected_share"],
            gap["expected_count"],
            gap["actual_count"],
            gap["coverage_score"],
            gap["threshold"],
            gap["sample_deficit"],
            gap["deficit_basis"],
            gap["affected_sample_count"],
            int(gap["is_critical"]),
            gap["attribution"],
            gap["attribution_rationale"],
            _json(gap["missing_evidence"]),
            _json(gap["missing_text_elements"]),
            _json(gap["text_evidence_json"]),
            _json(gap["model_evidence_json"]),
            _json(gap["reason_codes"]),
            _json(gap["raw_psa"]),
            _json(gap["raw_mw"]),
            gap.get("source_sample_id"),
        ),
    )


def _insert_recommendation(
    connection: sqlite3.Connection,
    batch_id: str,
    recommendation: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT INTO resampling_recommendations (
            batch_id, recommendation_id, gap_id, action,
            target_backbone, target_backbone_label,
            target_psa_interval, target_psa_label, target_psa_min, target_psa_max,
            target_mw_interval, target_mw_label, target_mw_min, target_mw_max,
            additional_samples, target_cell_share, target_mix_json,
            text_elements_json, required_evidence_json, suggested_condition_text,
            recommendation_text
        ) VALUES (
            ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
        )
        """,
        (
            batch_id,
            recommendation["recommendation_id"],
            recommendation["gap_id"],
            recommendation["action"],
            recommendation["target_backbone"],
            recommendation["target_backbone_label"],
            recommendation["target_psa_interval"],
            recommendation["target_psa_label"],
            recommendation["target_psa_min"],
            recommendation["target_psa_max"],
            recommendation["target_mw_interval"],
            recommendation["target_mw_label"],
            recommendation["target_mw_min"],
            recommendation["target_mw_max"],
            recommendation["additional_samples"],
            recommendation["target_cell_share"],
            _json(recommendation["target_mix_json"]),
            _json(recommendation["text_elements_json"]),
            _json(recommendation["required_evidence_json"]),
            recommendation["suggested_condition_text"],
            recommendation["recommendation_text"],
        ),
    )


def _insert_trigger(
    connection: sqlite3.Connection,
    batch_id: str,
    trigger: dict[str, Any],
) -> None:
    extra = {
        key: value
        for key, value in trigger.items()
        if key
        not in {"trigger_id", "severity", "category", "message", "gap_id", "attribution"}
    }
    connection.execute(
        """
        INSERT INTO conclusion_triggers (
            batch_id, trigger_id, severity, category, message,
            gap_id, attribution, value_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            trigger["trigger_id"],
            trigger["severity"],
            trigger["category"],
            trigger["message"],
            trigger.get("gap_id"),
            trigger.get("attribution"),
            _json(extra),
        ),
    )


def write_evaluation(
    db_path: str | Path,
    result: EvaluationResult,
    analysis: BatchAnalysis,
    definitions_path: str | Path,
    samples_path: str | Path,
    *,
    created_at: str | None = None,
) -> None:
    """Persist a result, replacing every record for the same batch atomically."""

    metrics = result.metrics
    counts = analysis.attribution_counts
    definitions_json = result.definitions.to_canonical_json()
    config = {
        "min_coverage_score": result.definitions.config.min_coverage_score,
        "smoothing_alpha": result.definitions.config.smoothing_alpha,
        "model_concentration_threshold": (
            result.definitions.config.model_concentration_threshold
        ),
    }
    timestamp = created_at or datetime.now(timezone.utc).isoformat(timespec="seconds")
    connection = connect(db_path)
    try:
        with connection:
            connection.execute("DELETE FROM runs WHERE batch_id = ?", (result.batch_id,))
            connection.execute(
                """
                INSERT INTO runs (
                    batch_id, schema_version, created_at, definitions_path, samples_path,
                    definitions_sha256, samples_sha256,
                    total_samples, layerable_samples, unlayerable_samples,
                    unlayerable_rate, reference_layer_count, evaluated_layer_count,
                    sparse_layer_count, sparse_rate, critical_sparse_layer_count,
                    uncovered_backbone_count, uncovered_psa_interval_count,
                    uncovered_mw_interval_count, aggregate_coverage,
                    aggregate_actual_expected_ratio, gap_count,
                    condition_not_driven_gap_count, sampling_bias_gap_count,
                    pending_gap_count, verdict, conclusion,
                    definitions_json, metrics_json, config_json
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    result.batch_id,
                    result.definitions.schema_version,
                    timestamp,
                    str(Path(definitions_path).resolve()),
                    str(Path(samples_path).resolve()),
                    _sha256(definitions_path),
                    _sha256(samples_path),
                    metrics["total_samples"],
                    metrics["layerable_samples"],
                    metrics["unlayerable_samples"],
                    metrics["unlayerable_rate"],
                    metrics["reference_layer_count"],
                    metrics["evaluated_layer_count"],
                    metrics["sparse_layer_count"],
                    metrics["sparse_rate"],
                    metrics["critical_sparse_layer_count"],
                    metrics["uncovered_backbone_count"],
                    metrics["uncovered_psa_interval_count"],
                    metrics["uncovered_mw_interval_count"],
                    metrics["aggregate_coverage"],
                    metrics["aggregate_actual_expected_ratio"],
                    metrics["gap_count"],
                    counts.get("condition_not_driven", 0),
                    counts.get("sampling_bias", 0),
                    counts.get("pending", 0),
                    analysis.verdict,
                    analysis.conclusion,
                    definitions_json,
                    _json(metrics),
                    _json(config),
                ),
            )
            for assignment in result.assignments:
                _insert_assignment(
                    connection,
                    result.batch_id,
                    assignment.to_dict(result.definitions),
                )
            for record in result.unlayerable_records:
                _insert_unlayerable(connection, result.batch_id, record)
            for layer in result.layers:
                _insert_layer(connection, result.batch_id, layer)
            for row in result.backbone_coverage:
                _insert_dimension(connection, result.batch_id, "backbone", row)
            for row in result.psa_coverage:
                _insert_dimension(connection, result.batch_id, "psa", row)
            for row in result.mw_coverage:
                _insert_dimension(connection, result.batch_id, "mw", row)
            for gap in analysis.gaps:
                _insert_gap(connection, result.batch_id, gap)
            for recommendation in analysis.recommendations:
                _insert_recommendation(connection, result.batch_id, recommendation)
            for trigger in analysis.conclusion_triggers:
                _insert_trigger(connection, result.batch_id, trigger)
    finally:
        connection.close()


def list_batches(db_path: str | Path) -> list[dict[str, Any]]:
    connection = connect(db_path)
    try:
        rows = connection.execute(
            """
            SELECT batch_id, created_at, total_samples, layerable_samples,
                   unlayerable_samples, sparse_layer_count, uncovered_backbone_count,
                   aggregate_coverage, verdict
            FROM runs
            ORDER BY created_at DESC, batch_id
            """
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def _rows(
    connection: sqlite3.Connection,
    query: str,
    params: Iterable[Any],
) -> list[dict[str, Any]]:
    return [dict(row) for row in connection.execute(query, tuple(params)).fetchall()]


def fetch_batch(db_path: str | Path, batch_id: str) -> dict[str, Any] | None:
    connection = connect(db_path)
    try:
        run = connection.execute(
            "SELECT * FROM runs WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if run is None:
            return None
        payload = dict(run)
        for key in ("definitions_json", "metrics_json", "config_json"):
            if payload.get(key):
                payload[key] = json.loads(payload[key])
        payload["layers"] = _rows(
            connection,
            "SELECT * FROM layer_evaluations WHERE batch_id = ? "
            "ORDER BY backbone, psa_interval, mw_interval",
            (batch_id,),
        )
        payload["dimension_coverage"] = _rows(
            connection,
            "SELECT * FROM dimension_coverage WHERE batch_id = ? "
            "ORDER BY dimension, target",
            (batch_id,),
        )
        payload["unlayerable_records"] = _rows(
            connection,
            "SELECT * FROM unlayerable_records WHERE batch_id = ? ORDER BY sample_id",
            (batch_id,),
        )
        gaps = _rows(
            connection,
            "SELECT * FROM coverage_gaps WHERE batch_id = ? ORDER BY gap_id",
            (batch_id,),
        )
        for gap in gaps:
            for key in (
                "missing_evidence_json",
                "missing_text_elements_json",
                "text_evidence_json",
                "model_evidence_json",
                "reason_codes_json",
                "raw_psa_json",
                "raw_mw_json",
            ):
                if gap.get(key):
                    gap[key] = json.loads(gap[key])
        payload["gaps"] = gaps
        recommendations = _rows(
            connection,
            "SELECT * FROM resampling_recommendations WHERE batch_id = ? "
            "ORDER BY recommendation_id",
            (batch_id,),
        )
        for recommendation in recommendations:
            for key in (
                "target_mix_json",
                "text_elements_json",
                "required_evidence_json",
            ):
                if recommendation.get(key):
                    recommendation[key] = json.loads(recommendation[key])
        payload["recommendations"] = recommendations
        triggers = _rows(
            connection,
            "SELECT * FROM conclusion_triggers WHERE batch_id = ? "
            "ORDER BY severity, trigger_id",
            (batch_id,),
        )
        for trigger in triggers:
            if trigger.get("value_json"):
                trigger["value_json"] = json.loads(trigger["value_json"])
        payload["conclusion_triggers"] = triggers
        return payload
    finally:
        connection.close()


def count_batch_rows(db_path: str | Path, batch_id: str) -> dict[str, int]:
    """Diagnostic helper used to assert whole-batch replacement."""

    connection = connect(db_path)
    try:
        result: dict[str, int] = {}
        for table in (
            "sample_assignments",
            "unlayerable_records",
            "layer_evaluations",
            "dimension_coverage",
            "coverage_gaps",
            "resampling_recommendations",
            "conclusion_triggers",
        ):
            row = connection.execute(
                f"SELECT COUNT(*) AS count FROM {table} WHERE batch_id = ?",
                (batch_id,),
            ).fetchone()
            result[table] = int(row["count"])
        return result
    finally:
        connection.close()
