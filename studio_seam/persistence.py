"""SQLite persistence for frames, seam lists, attribution and block versions."""

from __future__ import annotations

import io
import json
import hashlib
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
from PIL import Image

from .curves import normalize_curve_params, params_hash
from .io_utils import canonical_json_bytes

SCHEMA_STATEMENTS = [
    """
    CREATE TABLE IF NOT EXISTS runs (
        run_id TEXT PRIMARY KEY,
        seed INTEGER NOT NULL,
        scope TEXT NOT NULL,
        label TEXT,
        description_sha256 TEXT,
        output_dir TEXT,
        status TEXT NOT NULL,
        correction_passed INTEGER,
        truth_review_accuracy REAL,
        created_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS frames (
        run_id TEXT NOT NULL,
        kind TEXT NOT NULL,
        format TEXT,
        width INTEGER,
        height INTEGER,
        dtype TEXT,
        sha256 TEXT,
        blob BLOB NOT NULL,
        PRIMARY KEY (run_id, kind),
        FOREIGN KEY (run_id) REFERENCES runs(run_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS block_mapping_records (
        run_id TEXT NOT NULL,
        block_id TEXT NOT NULL,
        parameter_version INTEGER,
        curve_family TEXT,
        gamma REAL,
        attenuation REAL,
        offset REAL,
        params_hash TEXT,
        rect TEXT,
        pixel_count INTEGER,
        input_mean REAL,
        output_mean REAL,
        PRIMARY KEY (run_id, block_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS boundary_seams (
        run_id TEXT NOT NULL,
        boundary_id TEXT NOT NULL,
        block_a TEXT,
        block_b TEXT,
        orientation TEXT,
        coordinate INTEGER,
        length_px INTEGER,
        sample_width_px INTEGER,
        sample_pixels_per_side INTEGER,
        flat_delta REAL,
        mapped_delta REAL,
        abs_mapped_delta REAL,
        threshold REAL,
        flagged INTEGER,
        predicted_chain_delta REAL,
        chain_prediction_error REAL,
        curve_common_delta REAL,
        input_contribution REAL,
        gamma_term REAL,
        attenuation_term REAL,
        offset_term REAL,
        analytic_interval_low REAL,
        analytic_interval_high REAL,
        analytic_delta_mean REAL,
        analytic_delta_mid REAL,
        analytic_abs_mean REAL,
        analytic_max_abs REAL,
        gamma_a REAL,
        gamma_b REAL,
        attenuation_a REAL,
        attenuation_b REAL,
        offset_a REAL,
        offset_b REAL,
        injected_cause TEXT,
        PRIMARY KEY (run_id, boundary_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS attribution_reviews (
        run_id TEXT NOT NULL,
        boundary_id TEXT NOT NULL,
        initial_cause TEXT,
        reviewed_cause TEXT,
        ground_truth_cause TEXT,
        initial_truth_match INTEGER,
        review_truth_match INTEGER,
        review_passed INTEGER,
        sign_consistent INTEGER,
        curve_fit_error REAL,
        analytic_magnitude_error REAL,
        curve_explained_ratio REAL,
        classification_reason TEXT,
        analytic_review_basis TEXT,
        evidence TEXT,
        review_checks_json TEXT,
        PRIMARY KEY (run_id, boundary_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS block_parameter_versions (
        block_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        params_json TEXT NOT NULL,
        params_hash TEXT NOT NULL,
        source TEXT,
        run_id TEXT,
        created_at TEXT NOT NULL,
        PRIMARY KEY (block_id, version)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS block_state (
        block_id TEXT PRIMARY KEY,
        current_version INTEGER NOT NULL,
        params_json TEXT NOT NULL,
        params_hash TEXT NOT NULL,
        status TEXT NOT NULL CHECK (status IN ('committed', 'pending_recompute')),
        last_run_id TEXT,
        updated_at TEXT NOT NULL
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS recompute_events (
        event_id TEXT PRIMARY KEY,
        target_block TEXT NOT NULL,
        old_version INTEGER,
        new_version INTEGER,
        changed_param TEXT,
        old_value REAL,
        new_value REAL,
        scope_boundary_ids TEXT,
        recomputed_block_ids TEXT,
        consistent INTEGER NOT NULL,
        pixel_exact_match INTEGER,
        boundary_exact_match INTEGER,
        first_divergent_boundary_id TEXT,
        comparison_json TEXT,
        run_id TEXT,
        created_at TEXT NOT NULL
    )
    """,
]


def utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def initialize_database(connection: sqlite3.Connection) -> None:
    for statement in SCHEMA_STATEMENTS:
        connection.execute(statement)
    connection.commit()


def _png_bytes(rgb: np.ndarray) -> bytes:
    array = np.clip(np.rint(np.asarray(rgb, dtype=np.float64) * 255.0),
                    0, 255).astype(np.uint8)
    buffer = io.BytesIO()
    Image.fromarray(array, mode="RGB").save(buffer, format="PNG")
    return buffer.getvalue()


def _npy_bytes(array: np.ndarray) -> bytes:
    buffer = io.BytesIO()
    np.save(buffer, np.asarray(array, dtype=np.float32))
    return buffer.getvalue()


def persist_run(result: Any, db_path: str | Path, *, fresh: bool = False,
                scope: str = "full", label: str | None = None) -> Path:
    path = Path(db_path)
    if fresh and path.exists():
        path.unlink()
    connection = connect(path)
    try:
        initialize_database(connection)
        description_hash = hashlib.sha256(
            canonical_json_bytes(result.description)
        ).hexdigest()
        correction_passed = int(result.correction_summary["all_blocks_passed"])
        accuracy = float(result.truth_score.get("reviewed_accuracy", 0.0))
        connection.execute(
            """
            INSERT OR REPLACE INTO runs
              (run_id, seed, scope, label, description_sha256, output_dir,
               status, correction_passed, truth_review_accuracy, created_at)
            VALUES (?, ?, ?, ?, ?, ?, 'completed', ?, ?, ?)
            """,
            (result.run_id, int(result.seed), scope, label, description_hash,
             str(result.output_dir) if result.output_dir else None,
             correction_passed, accuracy, utc_now()),
        )

        corrected_png = result.output_dir / "corrected_frame.png" if result.output_dir else None
        corrected_blob = corrected_png.read_bytes() if corrected_png and corrected_png.exists() else _png_bytes(result.corrected_rgb)
        mapped_blob = _npy_bytes(result.mapped_luma)
        connection.execute(
            """
            INSERT OR REPLACE INTO frames
              (run_id, kind, format, width, height, dtype, sha256, blob)
            VALUES (?, 'corrected_frame', 'PNG', ?, ?, 'uint8', ?, ?)
            """,
            (result.run_id, result.raw_rgb.shape[1], result.raw_rgb.shape[0],
             hashlib.sha256(corrected_blob).hexdigest(), corrected_blob),
        )
        connection.execute(
            """
            INSERT OR REPLACE INTO frames
              (run_id, kind, format, width, height, dtype, sha256, blob)
            VALUES (?, 'mapped_luminance', 'NPY', ?, ?, 'float32', ?, ?)
            """,
            (result.run_id, result.mapped_luma.shape[1], result.mapped_luma.shape[0],
             hashlib.sha256(mapped_blob).hexdigest(), mapped_blob),
        )

        for record in result.mapping_records:
            connection.execute(
                """
                INSERT OR REPLACE INTO block_mapping_records
                  (run_id, block_id, parameter_version, curve_family, gamma,
                   attenuation, offset, params_hash, rect, pixel_count,
                   input_mean, output_mean)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (result.run_id, record["block_id"], record["parameter_version"],
                 record["curve_family"], record["gamma"], record["attenuation"],
                 record["offset"], record["params_hash"], record["rect"],
                 record["pixel_count"], record["input_mean"], record["output_mean"]),
            )

        seam_columns = [
            "boundary_id", "block_a", "block_b", "orientation", "coordinate",
            "length_px", "sample_width_px", "sample_pixels_per_side", "flat_delta",
            "mapped_delta", "abs_mapped_delta", "threshold", "flagged",
            "predicted_chain_delta", "chain_prediction_error", "curve_common_delta",
            "input_contribution", "gamma_term", "attenuation_term", "offset_term",
            "analytic_interval_low", "analytic_interval_high",
            "analytic_delta_mean", "analytic_delta_mid", "analytic_abs_mean",
            "analytic_max_abs", "gamma_a", "gamma_b", "attenuation_a",
            "attenuation_b", "offset_a", "offset_b", "injected_cause",
        ]
        seam_key_map = {
            "flat_delta": "flat_delta_a_minus_b",
            "mapped_delta": "mapped_delta_a_minus_b",
            "flat_delta_a_minus_b": "flat_delta_a_minus_b",
            "mapped_delta_a_minus_b": "mapped_delta_a_minus_b",
            "gamma_term": "gamma_term_a_minus_b",
            "attenuation_term": "attenuation_term_a_minus_b",
            "offset_term": "offset_term_a_minus_b",
            "analytic_interval_low": "analytic_interval_low",
            "analytic_interval_high": "analytic_interval_high",
            "analytic_delta_mean": "analytic_delta_mean_a_minus_b",
            "analytic_delta_mid": "analytic_delta_mid_a_minus_b",
        }
        for seam in result.seam_records:
            values = [result.run_id]
            for column in seam_columns:
                key = seam_key_map.get(column, column)
                value = seam.get(key)
                if column == "flagged":
                    value = int(bool(value))
                values.append(value)
            placeholders = ",".join("?" for _ in values)
            connection.execute(
                f"INSERT OR REPLACE INTO boundary_seams ({', '.join(['run_id'] + seam_columns)}) "
                f"VALUES ({placeholders})",
                values,
            )

        for review in result.attribution_records:
            connection.execute(
                """
                INSERT OR REPLACE INTO attribution_reviews
                  (run_id, boundary_id, initial_cause, reviewed_cause,
                   ground_truth_cause, initial_truth_match, review_truth_match,
                   review_passed, sign_consistent, curve_fit_error,
                   analytic_magnitude_error, curve_explained_ratio,
                   classification_reason, analytic_review_basis, evidence,
                   review_checks_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (result.run_id, review["boundary_id"], review["initial_cause"],
                 review["reviewed_cause"], review["ground_truth_cause"],
                 int(review["initial_truth_match"]), int(review["review_truth_match"]),
                 int(review["review_passed"]), int(review["sign_consistent"]),
                 review["curve_fit_error"], review["analytic_magnitude_error"],
                 review["curve_explained_ratio"], review["classification_reason"],
                 review["analytic_review_basis"], review["evidence"],
                 json.dumps(review["review_checks"], ensure_ascii=False, sort_keys=True),
                 ),
            )

        _ensure_block_states(connection, result)
        connection.commit()
        return path
    finally:
        connection.close()


def _ensure_block_states(connection: sqlite3.Connection, result: Any) -> None:
    now = utc_now()
    for block in result.geometry["legal_blocks"]:
        params = normalize_curve_params(block["curve"])
        params_json = json.dumps(params, ensure_ascii=False, sort_keys=True)
        digest = params_hash(params)
        version = int(block.get("parameter_version", 1))
        connection.execute(
            """
            INSERT OR IGNORE INTO block_parameter_versions
              (block_id, version, params_json, params_hash, source, run_id, created_at)
            VALUES (?, ?, ?, ?, 'fixture_description', ?, ?)
            """,
            (block["block_id"], version, params_json, digest, result.run_id, now),
        )
        connection.execute(
            """
            INSERT OR IGNORE INTO block_state
              (block_id, current_version, params_json, params_hash, status,
               last_run_id, updated_at)
            VALUES (?, ?, ?, ?, 'committed', ?, ?)
            """,
            (block["block_id"], version, params_json, digest, result.run_id, now),
        )


def record_parameter_adjustment(db_path: str | Path, block_id: str,
                                parameter_name: str, new_value: float,
                                *, source: str = "parameter_adjustment",
                                run_id: str | None = None) -> dict[str, Any]:
    connection = connect(db_path)
    try:
        initialize_database(connection)
        row = connection.execute(
            "SELECT * FROM block_state WHERE block_id = ?", (block_id,)
        ).fetchone()
        if row is None:
            raise KeyError(
                f"block {block_id} has no committed parameter state; run baseline first"
            )
        params = json.loads(row["params_json"])
        old_value = float(params.get(parameter_name, 0.0))
        params[parameter_name] = float(new_value)
        params = normalize_curve_params(params)
        new_version = int(row["current_version"]) + 1
        digest = params_hash(params)
        params_json = json.dumps(params, ensure_ascii=False, sort_keys=True)
        now = utc_now()
        connection.execute(
            """
            INSERT INTO block_parameter_versions
              (block_id, version, params_json, params_hash, source, run_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (block_id, new_version, params_json, digest, source, run_id, now),
        )
        connection.execute(
            """
            UPDATE block_state
               SET current_version = ?, params_json = ?, params_hash = ?,
                   status = 'pending_recompute', updated_at = ?
             WHERE block_id = ?
            """,
            (new_version, params_json, digest, now, block_id),
        )
        connection.commit()
        return {
            "block_id": block_id,
            "parameter_name": parameter_name,
            "old_version": int(row["current_version"]),
            "new_version": new_version,
            "old_value": old_value,
            "new_value": float(new_value),
            "params": params,
            "params_hash": digest,
            "status": "pending_recompute",
        }
    finally:
        connection.close()


def mark_block_committed(db_path: str | Path, block_id: str, run_id: str) -> None:
    connection = connect(db_path)
    try:
        connection.execute(
            """
            UPDATE block_state SET status = 'committed', last_run_id = ?,
                   updated_at = ?
             WHERE block_id = ?
            """,
            (run_id, utc_now(), block_id),
        )
        connection.commit()
    finally:
        connection.close()


def record_recompute_event(db_path: str | Path, event: dict[str, Any]) -> None:
    connection = connect(db_path)
    try:
        initialize_database(connection)
        connection.execute(
            """
            INSERT OR REPLACE INTO recompute_events
              (event_id, target_block, old_version, new_version, changed_param,
               old_value, new_value, scope_boundary_ids, recomputed_block_ids,
               consistent, pixel_exact_match, boundary_exact_match,
               first_divergent_boundary_id, comparison_json, run_id, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event["event_id"], event["target_block"], event["old_version"],
                event["new_version"], event["changed_param"], event["old_value"],
                event["new_value"], json.dumps(event["scope_boundary_ids"],
                                               ensure_ascii=False),
                json.dumps(event["recomputed_block_ids"], ensure_ascii=False),
                int(event["consistent"]), int(event["pixel_exact_match"]),
                int(event["boundary_exact_match"]),
                event.get("first_divergent_boundary_id"),
                json.dumps(event["comparison"], ensure_ascii=False, sort_keys=True,
                           default=str),
                event.get("run_id"), utc_now(),
            ),
        )
        connection.commit()
    finally:
        connection.close()


def list_block_states(db_path: str | Path) -> list[dict[str, Any]]:
    connection = connect(db_path)
    try:
        rows = connection.execute(
            "SELECT block_id, current_version, params_json, params_hash, status, "
            "last_run_id, updated_at FROM block_state ORDER BY block_id"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        connection.close()


def table_counts(db_path: str | Path) -> dict[str, int]:
    connection = connect(db_path)
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' ORDER BY name"
        ).fetchall()]
        return {table: int(connection.execute(
            f"SELECT COUNT(*) FROM {table}"
        ).fetchone()[0]) for table in tables}
    finally:
        connection.close()
