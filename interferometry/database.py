from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Mapping, Sequence

from .constants import HISTORY_READBACK_AT
from .features import FEATURE_NAMES
from .util import canonical_json, sha256_json, write_json
from .versions import CalibrationRegistry, load_registry


SCHEMA_VERSION = "1.0"


def connect(db_path: str | Path) -> sqlite3.Connection:
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    return connection


def initialize_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS runs (
            run_id TEXT PRIMARY KEY,
            batch_id TEXT NOT NULL,
            seed INTEGER NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            created_at TEXT NOT NULL,
            analysis_at TEXT NOT NULL,
            source_data_hash TEXT NOT NULL,
            version_set_hash TEXT NOT NULL,
            summary_json TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS table_versions (
            run_id TEXT NOT NULL,
            table_name TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            calibration_version_set_hash TEXT NOT NULL,
            written_at TEXT NOT NULL,
            row_count INTEGER NOT NULL,
            content_hash TEXT NOT NULL,
            PRIMARY KEY (run_id, table_name)
        );

        CREATE TABLE IF NOT EXISTS calibration_versions (
            run_id TEXT NOT NULL,
            version_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            effective_at TEXT NOT NULL,
            order_no INTEGER NOT NULL,
            scope_mode TEXT NOT NULL,
            scope_workpiece_ids_json TEXT NOT NULL,
            feature_specs_json TEXT NOT NULL,
            spec_hash TEXT NOT NULL,
            note TEXT NOT NULL,
            PRIMARY KEY (run_id, version_id)
        );

        CREATE TABLE IF NOT EXISTS samples (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            measurement_id TEXT NOT NULL,
            measurement_at TEXT NOT NULL,
            label INTEGER NOT NULL,
            label_measured_at TEXT NOT NULL,
            phase_signature TEXT NOT NULL,
            fringe_density REAL NOT NULL,
            phase_point_count INTEGER NOT NULL,
            sequence_no INTEGER NOT NULL,
            exact_duplicate_suffix_count INTEGER NOT NULL,
            measurement_status TEXT NOT NULL,
            label_after_snapshot INTEGER NOT NULL,
            PRIMARY KEY (run_id, sample_id)
        );

        CREATE TABLE IF NOT EXISTS dedup_decisions (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            decision_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            measurement_id TEXT NOT NULL,
            measured_at TEXT NOT NULL,
            status TEXT NOT NULL,
            phase_signature TEXT NOT NULL,
            fringe_density REAL NOT NULL,
            decision TEXT NOT NULL,
            retained_measurement_id TEXT NOT NULL,
            duplicate_of TEXT NOT NULL,
            final_retained_measurement_id TEXT NOT NULL,
            reason TEXT NOT NULL,
            record_purpose TEXT NOT NULL,
            PRIMARY KEY (run_id, decision_id)
        );

        CREATE TABLE IF NOT EXISTS feature_bindings (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            dataset_mode TEXT NOT NULL,
            binding_id TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            measurement_id TEXT NOT NULL,
            phase_signature TEXT NOT NULL,
            feature_name TEXT NOT NULL,
            value REAL NOT NULL,
            calibration_version TEXT NOT NULL,
            method TEXT NOT NULL,
            params_json TEXT NOT NULL,
            dependency_inputs TEXT NOT NULL,
            snapshot_at TEXT NOT NULL,
            revision INTEGER NOT NULL,
            active INTEGER NOT NULL,
            recomputed INTEGER NOT NULL,
            reused_from_binding_id TEXT NOT NULL,
            supersedes_binding_id TEXT NOT NULL,
            PRIMARY KEY (run_id, dataset_mode, binding_id)
        );
        CREATE INDEX IF NOT EXISTS feature_bindings_sample_idx
            ON feature_bindings (run_id, dataset_mode, sample_id, feature_name);

        CREATE TABLE IF NOT EXISTS recompute_diffs (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            feature_name TEXT NOT NULL,
            old_value REAL NOT NULL,
            new_value REAL NOT NULL,
            delta REAL NOT NULL,
            absolute_delta REAL NOT NULL,
            relative_delta REAL NOT NULL,
            old_calibration_version TEXT NOT NULL,
            new_calibration_version TEXT NOT NULL,
            dependency_inputs TEXT NOT NULL,
            recomputed_at TEXT NOT NULL,
            base_binding_id TEXT NOT NULL,
            new_binding_id TEXT NOT NULL,
            PRIMARY KEY (run_id, sample_id, feature_name)
        );

        CREATE TABLE IF NOT EXISTS affected_samples (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            measurement_id TEXT NOT NULL,
            base_version TEXT NOT NULL,
            candidate_version TEXT NOT NULL,
            affected_features_json TEXT NOT NULL,
            recomputed_features_json TEXT NOT NULL,
            preserved_features_json TEXT NOT NULL,
            reason TEXT NOT NULL,
            details_json TEXT NOT NULL,
            PRIMARY KEY (run_id, sample_id)
        );

        CREATE TABLE IF NOT EXISTS workpiece_versions (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            sample_count INTEGER NOT NULL,
            base_calibration_version TEXT NOT NULL,
            candidate_version_at_analysis TEXT NOT NULL,
            applied_version TEXT NOT NULL,
            in_upgrade_scope INTEGER NOT NULL,
            changed_features TEXT NOT NULL,
            affected_sample_count INTEGER NOT NULL,
            unchanged_reason TEXT NOT NULL,
            analysis_at TEXT NOT NULL,
            PRIMARY KEY (run_id, workpiece_id)
        );

        CREATE TABLE IF NOT EXISTS evaluations (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            mode TEXT NOT NULL,
            dataset_mode TEXT NOT NULL,
            analysis_at TEXT NOT NULL,
            accuracy REAL NOT NULL,
            precision REAL NOT NULL,
            recall REAL NOT NULL,
            f1 REAL NOT NULL,
            test_sample_count INTEGER NOT NULL,
            metrics_json TEXT NOT NULL,
            model_json TEXT NOT NULL,
            misclassified_workpieces_json TEXT NOT NULL,
            evaluation_hash TEXT NOT NULL,
            PRIMARY KEY (run_id, mode)
        );

        CREATE TABLE IF NOT EXISTS evaluation_scores (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            mode TEXT NOT NULL,
            dataset_mode TEXT NOT NULL,
            sample_id TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            split TEXT NOT NULL,
            label INTEGER NOT NULL,
            prediction INTEGER NOT NULL,
            correct INTEGER NOT NULL,
            logit REAL NOT NULL,
            probability REAL NOT NULL,
            intercept REAL NOT NULL,
            contributions_json TEXT NOT NULL,
            feature_values_json TEXT NOT NULL,
            standardized_values_json TEXT NOT NULL,
            PRIMARY KEY (run_id, mode, sample_id)
        );

        CREATE TABLE IF NOT EXISTS conclusions (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            conclusion_id TEXT NOT NULL,
            kind TEXT NOT NULL,
            conclusion_json TEXT NOT NULL,
            depends_on_version_ids_json TEXT NOT NULL,
            PRIMARY KEY (run_id, conclusion_id)
        );

        CREATE TABLE IF NOT EXISTS anomalies (
            run_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            anomaly_id TEXT NOT NULL,
            anomaly_type TEXT NOT NULL,
            source TEXT NOT NULL,
            workpiece_id TEXT NOT NULL,
            process_stage TEXT NOT NULL,
            sample_ids TEXT NOT NULL,
            measurement_ids TEXT NOT NULL,
            calibration_versions TEXT NOT NULL,
            severity TEXT NOT NULL,
            details_json TEXT NOT NULL,
            recommendation TEXT NOT NULL,
            PRIMARY KEY (run_id, anomaly_id)
        );

        CREATE TABLE IF NOT EXISTS batch_readbacks (
            readback_id TEXT PRIMARY KEY,
            run_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            schema_version TEXT NOT NULL,
            write_batch_id TEXT NOT NULL,
            read_at TEXT NOT NULL,
            batch_version_set_hash TEXT NOT NULL,
            current_version_set_hash TEXT NOT NULL,
            calibration_table_updated INTEGER NOT NULL,
            stale_binding_count INTEGER NOT NULL,
            stale_evaluation_count INTEGER NOT NULL,
            summary_json TEXT NOT NULL
        );
        """
    )
    connection.commit()


def _delete_run(connection: sqlite3.Connection, run_id: str) -> None:
    tables = [
        "runs",
        "table_versions",
        "calibration_versions",
        "samples",
        "dedup_decisions",
        "feature_bindings",
        "recompute_diffs",
        "affected_samples",
        "workpiece_versions",
        "evaluations",
        "evaluation_scores",
        "conclusions",
        "anomalies",
    ]
    for table in tables:
        connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))


def _record_table_version(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    batch_id: str,
    table_name: str,
    rows: Sequence[Mapping[str, Any]],
    written_at: str,
    version_set_hash: str,
) -> None:
    content_hash = sha256_json([dict(row) for row in rows])
    connection.execute(
        """
        INSERT OR REPLACE INTO table_versions
        (run_id, table_name, batch_id, schema_version, write_batch_id,
         calibration_version_set_hash, written_at, row_count, content_hash)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            table_name,
            batch_id,
            SCHEMA_VERSION,
            batch_id,
            version_set_hash,
            written_at,
            len(rows),
            content_hash,
        ),
    )


def _bool_int(value: Any) -> int:
    return 1 if bool(value) else 0


def write_run(
    *,
    db_path: str | Path,
    run_id: str,
    batch_id: str,
    seed: int,
    analysis_at: str,
    source_data_hash: str,
    calibration_versions: Sequence[Mapping[str, Any]],
    version_set_hash: str,
    samples: Sequence[Mapping[str, Any]],
    decisions: Sequence[Mapping[str, Any]],
    base_bindings: Sequence[Mapping[str, Any]],
    new_bindings: Sequence[Mapping[str, Any]],
    recompute_diffs: Sequence[Mapping[str, Any]],
    affected_samples: Sequence[Mapping[str, Any]],
    workpiece_versions: Sequence[Mapping[str, Any]],
    old_evaluation: Mapping[str, Any],
    new_evaluation: Mapping[str, Any],
    alignment: Mapping[str, Any],
    anomalies: Sequence[Mapping[str, Any]],
    summary: Mapping[str, Any],
) -> None:
    connection = connect(db_path)
    try:
        initialize_schema(connection)
        _delete_run(connection, run_id)
        with connection:
            connection.execute(
                """
                INSERT INTO runs
                (run_id, batch_id, seed, schema_version, write_batch_id, created_at,
                 analysis_at, source_data_hash, version_set_hash, summary_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    batch_id,
                    seed,
                    SCHEMA_VERSION,
                    batch_id,
                    analysis_at,
                    analysis_at,
                    source_data_hash,
                    version_set_hash,
                    canonical_json(summary),
                ),
            )

            calibration_rows = [
                {
                    "run_id": run_id,
                    "version_id": row["version_id"],
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "effective_at": row["effective_at"],
                    "order_no": row["order"],
                    "scope_mode": row["scope_mode"],
                    "scope_workpiece_ids_json": canonical_json(row["scope_workpiece_ids"]),
                    "feature_specs_json": canonical_json(row["feature_specs"]),
                    "spec_hash": row["spec_hash"],
                    "note": row["note"],
                }
                for row in calibration_versions
            ]
            connection.executemany(
                """
                INSERT INTO calibration_versions
                (run_id, version_id, schema_version, write_batch_id, effective_at,
                 order_no, scope_mode, scope_workpiece_ids_json, feature_specs_json,
                 spec_hash, note)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    tuple(row[key] for key in (
                        "run_id",
                        "version_id",
                        "schema_version",
                        "write_batch_id",
                        "effective_at",
                        "order_no",
                        "scope_mode",
                        "scope_workpiece_ids_json",
                        "feature_specs_json",
                        "spec_hash",
                        "note",
                    ))
                    for row in calibration_rows
                ],
            )
            _record_table_version(
                connection,
                run_id=run_id,
                batch_id=batch_id,
                table_name="calibration_versions",
                rows=calibration_rows,
                written_at=analysis_at,
                version_set_hash=version_set_hash,
            )

            sample_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    **{key: value for key, value in row.items() if key != "label_after_snapshot"},
                    "label_after_snapshot": _bool_int(row["label_after_snapshot"]),
                }
                for row in samples
            ]
            connection.executemany(
                """
                INSERT INTO samples
                (run_id, schema_version, write_batch_id, sample_id, workpiece_id,
                 process_stage, measurement_id, measurement_at, label,
                 label_measured_at, phase_signature, fringe_density, phase_point_count,
                 sequence_no, exact_duplicate_suffix_count, measurement_status,
                 label_after_snapshot)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    tuple(row[key] for key in (
                        "run_id",
                        "schema_version",
                        "write_batch_id",
                        "sample_id",
                        "workpiece_id",
                        "process_stage",
                        "measurement_id",
                        "measurement_at",
                        "label",
                        "label_measured_at",
                        "phase_signature",
                        "fringe_density",
                        "phase_point_count",
                        "sequence_no",
                        "exact_duplicate_suffix_count",
                        "measurement_status",
                        "label_after_snapshot",
                    ))
                    for row in sample_rows
                ],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="samples", rows=samples, written_at=analysis_at, version_set_hash=version_set_hash)

            decision_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    **dict(row),
                }
                for row in decisions
            ]
            connection.executemany(
                """
                INSERT INTO dedup_decisions
                (run_id, schema_version, write_batch_id, decision_id, workpiece_id,
                 process_stage, measurement_id, measured_at, status, phase_signature,
                 fringe_density, decision, retained_measurement_id, duplicate_of,
                 final_retained_measurement_id, reason, record_purpose)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    tuple(row[key] for key in (
                        "run_id",
                        "schema_version",
                        "write_batch_id",
                        "decision_id",
                        "workpiece_id",
                        "process_stage",
                        "measurement_id",
                        "measured_at",
                        "status",
                        "phase_signature",
                        "fringe_density",
                        "decision",
                        "retained_measurement_id",
                        "duplicate_of",
                        "final_retained_measurement_id",
                        "reason",
                        "record_purpose",
                    ))
                    for row in decision_rows
                ],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="dedup_decisions", rows=decisions, written_at=analysis_at, version_set_hash=version_set_hash)

            binding_rows: list[dict[str, Any]] = []
            for row in list(base_bindings) + list(new_bindings):
                binding_rows.append(
                    {
                        "run_id": run_id,
                        "schema_version": SCHEMA_VERSION,
                        "write_batch_id": batch_id,
                        **dict(row),
                        "active": _bool_int(row["active"]),
                        "recomputed": _bool_int(row["recomputed"]),
                    }
                )
            binding_columns = (
                "run_id",
                "schema_version",
                "write_batch_id",
                "dataset_mode",
                "binding_id",
                "sample_id",
                "workpiece_id",
                "process_stage",
                "measurement_id",
                "phase_signature",
                "feature_name",
                "value",
                "calibration_version",
                "method",
                "params_json",
                "dependency_inputs",
                "snapshot_at",
                "revision",
                "active",
                "recomputed",
                "reused_from_binding_id",
                "supersedes_binding_id",
            )
            connection.executemany(
                f"INSERT INTO feature_bindings ({', '.join(binding_columns)}) VALUES ({', '.join('?' for _ in binding_columns)})",
                [tuple(row[key] for key in binding_columns) for row in binding_rows],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="feature_bindings", rows=list(base_bindings)+list(new_bindings), written_at=analysis_at, version_set_hash=version_set_hash)

            diff_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    **dict(row),
                }
                for row in recompute_diffs
            ]
            diff_columns = (
                "run_id",
                "schema_version",
                "write_batch_id",
                "sample_id",
                "workpiece_id",
                "process_stage",
                "feature_name",
                "old_value",
                "new_value",
                "delta",
                "absolute_delta",
                "relative_delta",
                "old_calibration_version",
                "new_calibration_version",
                "dependency_inputs",
                "recomputed_at",
                "base_binding_id",
                "new_binding_id",
            )
            connection.executemany(
                f"INSERT INTO recompute_diffs ({', '.join(diff_columns)}) VALUES ({', '.join('?' for _ in diff_columns)})",
                [tuple(row[key] for key in diff_columns) for row in diff_rows],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="recompute_diffs", rows=recompute_diffs, written_at=analysis_at, version_set_hash=version_set_hash)

            affected_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "sample_id": row["sample_id"],
                    "workpiece_id": row["workpiece_id"],
                    "process_stage": row["process_stage"],
                    "measurement_id": row["measurement_id"],
                    "base_version": row["base_version"],
                    "candidate_version": row["candidate_version"],
                    "affected_features_json": canonical_json(row["affected_features"]),
                    "recomputed_features_json": canonical_json(row["recomputed_features"]),
                    "preserved_features_json": canonical_json(row["preserved_features"]),
                    "reason": row["reason"],
                    "details_json": canonical_json(row),
                }
                for row in affected_samples
            ]
            connection.executemany(
                """
                INSERT INTO affected_samples
                (run_id, schema_version, write_batch_id, sample_id, workpiece_id,
                 process_stage, measurement_id, base_version, candidate_version,
                 affected_features_json, recomputed_features_json, preserved_features_json,
                 reason, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    tuple(row[key] for key in (
                        "run_id",
                        "schema_version",
                        "write_batch_id",
                        "sample_id",
                        "workpiece_id",
                        "process_stage",
                        "measurement_id",
                        "base_version",
                        "candidate_version",
                        "affected_features_json",
                        "recomputed_features_json",
                        "preserved_features_json",
                        "reason",
                        "details_json",
                    ))
                    for row in affected_rows
                ],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="affected_samples", rows=affected_samples, written_at=analysis_at, version_set_hash=version_set_hash)

            workpiece_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    **dict(row),
                    "in_upgrade_scope": _bool_int(row["in_upgrade_scope"]),
                }
                for row in workpiece_versions
            ]
            workpiece_columns = (
                "run_id",
                "schema_version",
                "write_batch_id",
                "workpiece_id",
                "sample_count",
                "base_calibration_version",
                "candidate_version_at_analysis",
                "applied_version",
                "in_upgrade_scope",
                "changed_features",
                "affected_sample_count",
                "unchanged_reason",
                "analysis_at",
            )
            connection.executemany(
                f"INSERT INTO workpiece_versions ({', '.join(workpiece_columns)}) VALUES ({', '.join('?' for _ in workpiece_columns)})",
                [tuple(row[key] for key in workpiece_columns) for row in workpiece_rows],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="workpiece_versions", rows=workpiece_versions, written_at=analysis_at, version_set_hash=version_set_hash)

            evaluation_rows: list[dict[str, Any]] = []
            score_rows: list[dict[str, Any]] = []
            for evaluation in (old_evaluation, new_evaluation):
                evaluation_rows.append(
                    {
                        "run_id": run_id,
                        "schema_version": SCHEMA_VERSION,
                        "write_batch_id": batch_id,
                        "mode": evaluation["mode"],
                        "dataset_mode": evaluation["dataset_mode"],
                        "analysis_at": evaluation["analysis_at"],
                        "accuracy": evaluation["metrics"]["accuracy"],
                        "precision": evaluation["metrics"]["precision"],
                        "recall": evaluation["metrics"]["recall"],
                        "f1": evaluation["metrics"]["f1"],
                        "test_sample_count": evaluation["metrics"]["test_sample_count"],
                        "metrics_json": canonical_json(evaluation["metrics"]),
                        "model_json": canonical_json(evaluation["model"]),
                        "misclassified_workpieces_json": canonical_json(evaluation["misclassified_workpieces"]),
                        "evaluation_hash": evaluation["evaluation_hash"],
                    }
                )
                for score in evaluation["scores"]:
                    score_rows.append(
                        {
                            "run_id": run_id,
                            "schema_version": SCHEMA_VERSION,
                            "write_batch_id": batch_id,
                            "mode": evaluation["mode"],
                            "dataset_mode": evaluation["dataset_mode"],
                            "sample_id": score["sample_id"],
                            "workpiece_id": score["workpiece_id"],
                            "process_stage": score["process_stage"],
                            "split": score["split"],
                            "label": score["label"],
                            "prediction": score["prediction"],
                            "correct": _bool_int(score["correct"]),
                            "logit": score["logit"],
                            "probability": score["probability"],
                            "intercept": score["intercept"],
                            "contributions_json": canonical_json(score["contributions"]),
                            "feature_values_json": canonical_json(score["feature_values"]),
                            "standardized_values_json": canonical_json(score["standardized_values"]),
                        }
                    )
            connection.executemany(
                """
                INSERT INTO evaluations
                (run_id, schema_version, write_batch_id, mode, dataset_mode, analysis_at,
                 accuracy, precision, recall, f1, test_sample_count, metrics_json,
                 model_json, misclassified_workpieces_json, evaluation_hash)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                [
                    tuple(row[key] for key in (
                        "run_id",
                        "schema_version",
                        "write_batch_id",
                        "mode",
                        "dataset_mode",
                        "analysis_at",
                        "accuracy",
                        "precision",
                        "recall",
                        "f1",
                        "test_sample_count",
                        "metrics_json",
                        "model_json",
                        "misclassified_workpieces_json",
                        "evaluation_hash",
                    ))
                    for row in evaluation_rows
                ],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="evaluations", rows=evaluation_rows, written_at=analysis_at, version_set_hash=version_set_hash)
            score_columns = (
                "run_id",
                "schema_version",
                "write_batch_id",
                "mode",
                "dataset_mode",
                "sample_id",
                "workpiece_id",
                "process_stage",
                "split",
                "label",
                "prediction",
                "correct",
                "logit",
                "probability",
                "intercept",
                "contributions_json",
                "feature_values_json",
                "standardized_values_json",
            )
            connection.executemany(
                f"INSERT INTO evaluation_scores ({', '.join(score_columns)}) VALUES ({', '.join('?' for _ in score_columns)})",
                [tuple(row[key] for key in score_columns) for row in score_rows],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="evaluation_scores", rows=score_rows, written_at=analysis_at, version_set_hash=version_set_hash)

            anomaly_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    **{key: value for key, value in row.items() if key != "details"},
                    "details_json": canonical_json(row["details"]),
                }
                for row in anomalies
            ]
            anomaly_columns = (
                "run_id",
                "schema_version",
                "write_batch_id",
                "anomaly_id",
                "anomaly_type",
                "source",
                "workpiece_id",
                "process_stage",
                "sample_ids",
                "measurement_ids",
                "calibration_versions",
                "severity",
                "details_json",
                "recommendation",
            )
            connection.executemany(
                f"INSERT INTO anomalies ({', '.join(anomaly_columns)}) VALUES ({', '.join('?' for _ in anomaly_columns)})",
                [tuple(row[key] for key in anomaly_columns) for row in anomaly_rows],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="anomalies", rows=anomalies, written_at=analysis_at, version_set_hash=version_set_hash)

            conclusion_rows = [
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "conclusion_id": "CON-DEDUP",
                    "kind": "dedup",
                    "conclusion_json": canonical_json(summary["dedup_summary"]),
                    "depends_on_version_ids_json": canonical_json([]),
                },
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "conclusion_id": "CON-AFFECTED-SCOPE",
                    "kind": "affected_scope",
                    "conclusion_json": canonical_json(
                        {
                            "affected_sample_count": summary["affected_sample_count"],
                            "recompute_diff_count": summary["recompute_diff_count"],
                        }
                    ),
                    "depends_on_version_ids_json": canonical_json(sorted({row["new_calibration_version"] for row in recompute_diffs})),
                },
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "conclusion_id": "CON-OLD-EVAL",
                    "kind": "evaluation",
                    "conclusion_json": canonical_json(old_evaluation["metrics"]),
                    "depends_on_version_ids_json": canonical_json(
                        sorted({str(row["calibration_version"]) for row in base_bindings})
                    ),
                },
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "conclusion_id": "CON-NEW-EVAL",
                    "kind": "evaluation",
                    "conclusion_json": canonical_json(new_evaluation["metrics"]),
                    "depends_on_version_ids_json": canonical_json(
                        sorted({str(row["calibration_version"]) for row in new_bindings})
                    ),
                },
                {
                    "run_id": run_id,
                    "schema_version": SCHEMA_VERSION,
                    "write_batch_id": batch_id,
                    "conclusion_id": "CON-ALIGNMENT",
                    "kind": "evaluation_alignment",
                    "conclusion_json": canonical_json(alignment),
                    "depends_on_version_ids_json": canonical_json(
                        sorted(
                            {str(row["calibration_version"]) for row in base_bindings}
                            | {str(row["calibration_version"]) for row in new_bindings}
                        )
                    ),
                },
            ]
            conclusion_columns = (
                "run_id",
                "schema_version",
                "write_batch_id",
                "conclusion_id",
                "kind",
                "conclusion_json",
                "depends_on_version_ids_json",
            )
            connection.executemany(
                f"INSERT INTO conclusions ({', '.join(conclusion_columns)}) VALUES ({', '.join('?' for _ in conclusion_columns)})",
                [tuple(row[key] for key in conclusion_columns) for row in conclusion_rows],
            )
            _record_table_version(connection, run_id=run_id, batch_id=batch_id, table_name="conclusions", rows=conclusion_rows, written_at=analysis_at, version_set_hash=version_set_hash)
    finally:
        connection.close()


def latest_run_id(db_path: str | Path) -> str:
    connection = connect(db_path)
    try:
        initialize_schema(connection)
        row = connection.execute("SELECT run_id FROM runs ORDER BY created_at DESC, run_id DESC LIMIT 1").fetchone()
        if row is None:
            raise ValueError("no runs exist in the database")
        return str(row["run_id"])
    finally:
        connection.close()


def _row_to_version(row: Mapping[str, Any]) -> dict[str, Any]:
    return {
        "version_id": row["version_id"],
        "effective_at": row["effective_at"],
        "order": row["order_no"],
        "scope": {
            "mode": row["scope_mode"],
            "workpiece_ids": json.loads(row["scope_workpiece_ids_json"]),
        },
        "feature_specs": json.loads(row["feature_specs_json"]),
        "note": row["note"],
    }


def read_batch(
    *,
    db_path: str | Path,
    current_versions_path: str | Path,
    run_id: str | None = None,
    read_at: str = HISTORY_READBACK_AT,
    output_path: str | Path | None = None,
) -> dict[str, Any]:
    connection = connect(db_path)
    try:
        initialize_schema(connection)
        if run_id is None:
            run_id = latest_run_id(db_path)
        run_row = connection.execute("SELECT * FROM runs WHERE run_id = ?", (run_id,)).fetchone()
        if run_row is None:
            raise KeyError(f"unknown run_id: {run_id}")

        calibration_rows = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM calibration_versions WHERE run_id = ? ORDER BY order_no",
                (run_id,),
            ).fetchall()
        ]
        batch_registry = CalibrationRegistry([_row_to_version(row) for row in calibration_rows])
        current_registry = load_registry(current_versions_path)
        batch_hash = str(run_row["version_set_hash"])
        current_hash = current_registry.version_set_hash()
        calibration_table_updated = batch_hash != current_hash

        binding_rows = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM feature_bindings WHERE run_id = ? ORDER BY dataset_mode, sample_id, feature_name",
                (run_id,),
            ).fetchall()
        ]

        stale_bindings: list[dict[str, Any]] = []
        stale_by_dataset: dict[str, set[str]] = {"base": set(), "new": set()}
        expired_versions: set[str] = set()
        if calibration_table_updated:
            for binding in binding_rows:
                if not int(binding["active"]):
                    continue
                workpiece_id = str(binding["workpiece_id"])
                feature_name = str(binding["feature_name"])
                current_active = current_registry.latest(workpiece_id, read_at)
                batch_active = batch_registry.latest(workpiece_id, str(run_row["analysis_at"]))
                binding_version = batch_registry.get(str(binding["calibration_version"]))
                old_spec_hash = binding_version.dependency_hash(feature_name)
                new_spec_hash = current_active.dependency_hash(feature_name)
                batch_active_spec_hash = batch_active.dependency_hash(feature_name)
                update_changed_dependency = batch_active_spec_hash != new_spec_hash
                if update_changed_dependency and old_spec_hash != new_spec_hash:
                    stale = {
                        "dataset_mode": binding["dataset_mode"],
                        "binding_id": binding["binding_id"],
                        "sample_id": binding["sample_id"],
                        "workpiece_id": workpiece_id,
                        "process_stage": binding["process_stage"],
                        "feature_name": feature_name,
                        "binding_version": binding["calibration_version"],
                        "current_active_version": current_active.version_id,
                        "old_spec_hash": old_spec_hash,
                        "current_spec_hash": new_spec_hash,
                    }
                    stale_bindings.append(stale)
                    stale_by_dataset.setdefault(str(binding["dataset_mode"]), set()).add(str(binding["sample_id"]))
                    expired_versions.add(str(binding["calibration_version"]))

        evaluations = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM evaluations WHERE run_id = ? ORDER BY mode", (run_id,)
            ).fetchall()
        ]
        score_rows = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM evaluation_scores WHERE run_id = ?", (run_id,)
            ).fetchall()
        ]
        stale_evaluations: list[dict[str, Any]] = []
        for evaluation in evaluations:
            dataset_mode = str(evaluation["dataset_mode"])
            sample_ids = {
                str(row["sample_id"])
                for row in score_rows
                if row["mode"] == evaluation["mode"]
            }
            intersecting = sorted(sample_ids & stale_by_dataset.get(dataset_mode, set()))
            stale = bool(intersecting)
            stale_evaluations.append(
                {
                    "mode": evaluation["mode"],
                    "dataset_mode": dataset_mode,
                    "stale": stale,
                    "stale_sample_count": len(intersecting),
                    "stale_sample_ids": intersecting,
                    "batch_conclusion_id": f"CON-{evaluation['mode'].upper()}-EVAL",
                    "reason": (
                        "one or more scored samples use a feature snapshot whose active calibration "
                        "spec changed after the batch was written"
                        if stale
                        else "all scored feature specs match the current active calibration"
                    ),
                }
            )

        workpiece_rows = [
            dict(row)
            for row in connection.execute(
                "SELECT * FROM workpiece_versions WHERE run_id = ? ORDER BY workpiece_id",
                (run_id,),
            ).fetchall()
        ]
        stale_workpiece_versions: list[dict[str, Any]] = []
        if calibration_table_updated:
            for row in workpiece_rows:
                workpiece_id = str(row["workpiece_id"])
                current_active = current_registry.latest(workpiece_id, read_at)
                batch_active = batch_registry.latest(workpiece_id, str(run_row["analysis_at"]))
                batch_version = batch_registry.get(str(row["applied_version"]))
                changed = sorted(
                    feature
                    for feature in FEATURE_NAMES
                    if batch_version.dependency_hash(feature) != current_active.dependency_hash(feature)
                    and batch_active.dependency_hash(feature) != current_active.dependency_hash(feature)
                )
                if changed:
                    stale_workpiece_versions.append(
                        {
                            "workpiece_id": workpiece_id,
                            "batch_applied_version": row["applied_version"],
                            "current_active_version": current_active.version_id,
                            "changed_features": changed,
                        }
                    )
                    expired_versions.add(str(row["applied_version"]))

        alignment_stale = any(item["stale"] for item in stale_evaluations)
        stale_conclusions = []
        for evaluation in stale_evaluations:
            if evaluation["stale"]:
                stale_conclusions.append(
                    {
                        "conclusion_id": f"CON-{evaluation['mode'].upper()}-EVAL",
                        "kind": "evaluation",
                        "stale_sample_ids": evaluation["stale_sample_ids"],
                        "reason": evaluation["reason"],
                    }
                )
        if alignment_stale:
            stale_conclusions.append(
                {
                    "conclusion_id": "CON-ALIGNMENT",
                    "kind": "evaluation_alignment",
                    "stale_sample_ids": sorted(
                        {
                            sample_id
                            for evaluation in stale_evaluations
                            for sample_id in evaluation["stale_sample_ids"]
                        }
                    ),
                    "reason": "alignment depends on at least one stale old/new evaluation",
                }
            )
        if stale_workpiece_versions:
            stale_conclusions.append(
                {
                    "conclusion_id": "CON-AFFECTED-SCOPE",
                    "kind": "affected_scope",
                    "stale_workpiece_ids": [
                        row["workpiece_id"] for row in stale_workpiece_versions
                    ],
                    "reason": (
                        "one or more workpieces now resolve to a different active calibration "
                        "spec, so the historical affected-sample scope is no longer current"
                    ),
                }
            )

        report = {
            "schema_version": SCHEMA_VERSION,
            "run_id": run_id,
            "batch_id": run_row["batch_id"],
            "batch_created_at": run_row["created_at"],
            "read_at": read_at,
            "batch_version_set_hash": batch_hash,
            "current_version_set_hash": current_hash,
            "calibration_table_updated": calibration_table_updated,
            "expired_calibration_versions": sorted(expired_versions),
            "stale_binding_count": len(stale_bindings),
            "stale_evaluations": stale_evaluations,
            "stale_evaluation_count": sum(1 for item in stale_evaluations if item["stale"]),
            "stale_workpiece_version_count": len(stale_workpiece_versions),
            "stale_workpiece_versions": stale_workpiece_versions,
            "stale_conclusions": stale_conclusions,
            "stale_bindings": stale_bindings,
            "warning": (
                "Calibration version table changed after this batch; do not treat stale conclusions "
                "as evidence under the current feature calibration."
                if calibration_table_updated or stale_bindings
                else "No calibration change detected; the historical batch remains aligned."
            ),
        }
        readback_id = f"READBACK-{sha256_json({'run_id': run_id, 'current': current_hash, 'read_at': read_at})[:12].upper()}"
        report["readback_id"] = readback_id

        with connection:
            connection.execute(
                """
                INSERT OR REPLACE INTO batch_readbacks
                (readback_id, run_id, batch_id, schema_version, write_batch_id, read_at,
                 batch_version_set_hash, current_version_set_hash, calibration_table_updated,
                 stale_binding_count, stale_evaluation_count, summary_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    readback_id,
                    run_id,
                    run_row["batch_id"],
                    SCHEMA_VERSION,
                    readback_id,
                    read_at,
                    batch_hash,
                    current_hash,
                    _bool_int(calibration_table_updated),
                    len(stale_bindings),
                    report["stale_evaluation_count"],
                    canonical_json({key: report[key] for key in (
                        "calibration_table_updated",
                        "expired_calibration_versions",
                        "stale_binding_count",
                        "stale_evaluation_count",
                        "stale_workpiece_version_count",
                        "stale_conclusions",
                    )}),
                ),
            )
        if output_path:
            write_json(output_path, report)
        return report
    finally:
        connection.close()


def database_inventory(db_path: str | Path) -> dict[str, Any]:
    connection = connect(db_path)
    try:
        initialize_schema(connection)
        tables = [
            "runs",
            "table_versions",
            "calibration_versions",
            "samples",
            "dedup_decisions",
            "feature_bindings",
            "recompute_diffs",
            "affected_samples",
            "workpiece_versions",
            "evaluations",
            "evaluation_scores",
            "conclusions",
            "anomalies",
            "batch_readbacks",
        ]
        counts = {}
        for table in tables:
            counts[table] = connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
        return {"tables": counts}
    finally:
        connection.close()

