from __future__ import annotations

import json
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Any, Iterable

from .io_utils import canonical_rows, sha256_json


COMPARISON_FIELDS = (
    "seam_id",
    "position_x",
    "left_segment",
    "right_segment",
    "brightness_diff",
    "variance_diff",
    "brightness_exceeded",
    "variance_exceeded",
    "issue_codes",
    "local_truth_pixels",
    "local_predicted_pixels",
    "local_tp",
    "local_fp",
    "local_fn",
    "conclusion",
)


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    return connection


def _initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS pipeline_runs (
            run_id TEXT PRIMARY KEY,
            section_id TEXT NOT NULL,
            batch_id TEXT NOT NULL,
            seed INTEGER NOT NULL,
            config_fingerprint TEXT NOT NULL,
            config_json TEXT NOT NULL,
            run_fingerprint TEXT NOT NULL,
            width INTEGER NOT NULL,
            height INTEGER NOT NULL,
            seam_count INTEGER NOT NULL,
            qualified_count INTEGER NOT NULL,
            unqualified_count INTEGER NOT NULL,
            mask_iou REAL NOT NULL,
            mask_recall REAL NOT NULL,
            mask_precision REAL NOT NULL,
            mask_false_discovery_rate REAL NOT NULL,
            mask_false_positive_rate REAL NOT NULL,
            brightness_tolerance REAL NOT NULL,
            variance_tolerance REAL NOT NULL,
            mask_sha256 TEXT NOT NULL,
            mosaic_sha256 TEXT NOT NULL,
            conclusion_sha256 TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS seam_conclusions (
            run_id TEXT NOT NULL,
            section_id TEXT NOT NULL,
            seam_id INTEGER NOT NULL,
            position_x INTEGER NOT NULL,
            left_block_id INTEGER NOT NULL,
            right_block_id INTEGER NOT NULL,
            left_segment TEXT NOT NULL,
            right_segment TEXT NOT NULL,
            segment_id TEXT NOT NULL,
            brightness_diff REAL NOT NULL,
            brightness_signed_diff REAL NOT NULL,
            brightness_tolerance REAL NOT NULL,
            brightness_exceeded INTEGER NOT NULL,
            variance_diff REAL NOT NULL,
            variance_signed_diff REAL NOT NULL,
            variance_tolerance REAL NOT NULL,
            variance_exceeded INTEGER NOT NULL,
            local_truth_pixels INTEGER NOT NULL,
            local_predicted_pixels INTEGER NOT NULL,
            local_tp INTEGER NOT NULL,
            local_fp INTEGER NOT NULL,
            local_fn INTEGER NOT NULL,
            local_recall REAL NOT NULL,
            local_precision REAL NOT NULL,
            local_false_discovery_rate REAL NOT NULL,
            local_iou REAL NOT NULL,
            damage_check_qualified INTEGER NOT NULL,
            issue_codes TEXT NOT NULL,
            issue_type TEXT NOT NULL,
            issue_label TEXT NOT NULL,
            conclusion TEXT NOT NULL,
            conclusion_label TEXT NOT NULL,
            reason_json TEXT NOT NULL,
            PRIMARY KEY (run_id, seam_id),
            FOREIGN KEY (run_id) REFERENCES pipeline_runs(run_id) ON DELETE CASCADE
        );

        CREATE TABLE IF NOT EXISTS artifact_outliers (
            run_id TEXT NOT NULL,
            boundary_id INTEGER NOT NULL,
            x INTEGER NOT NULL,
            y INTEGER NOT NULL,
            segment_id TEXT NOT NULL,
            block_id INTEGER NOT NULL,
            fused_gradient REAL NOT NULL,
            original_gradient REAL NOT NULL,
            gradient_difference REAL NOT NULL,
            absolute_difference REAL NOT NULL,
            threshold REAL NOT NULL,
            PRIMARY KEY (run_id, boundary_id),
            FOREIGN KEY (run_id) REFERENCES pipeline_runs(run_id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_runs_section ON pipeline_runs(section_id);
        CREATE INDEX IF NOT EXISTS idx_seams_run ON seam_conclusions(run_id);
        """
    )
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(seam_conclusions)").fetchall()
    }
    if "issue_label" not in columns:
        connection.execute(
            "ALTER TABLE seam_conclusions ADD COLUMN issue_label TEXT NOT NULL DEFAULT ''"
        )
    if "conclusion_label" not in columns:
        connection.execute(
            "ALTER TABLE seam_conclusions ADD COLUMN conclusion_label TEXT NOT NULL DEFAULT ''"
        )


def _run_id(section_id: str, seed: int, config_fingerprint: str) -> str:
    return sha256_json(
        {"section_id": section_id, "seed": int(seed), "config": config_fingerprint}
    )[:20]


def _reason_json(row: dict[str, Any]) -> str:
    keys = (
        "brightness_diff",
        "brightness_tolerance",
        "variance_diff",
        "variance_tolerance",
        "local_x0",
        "local_x1",
        "local_truth_pixels",
        "local_predicted_pixels",
        "local_tp",
        "local_fp",
        "local_fn",
        "local_recall",
        "local_precision",
        "local_false_discovery_rate",
        "local_iou",
        "damage_check_qualified",
        "issue_codes",
    )
    return json.dumps({key: row.get(key) for key in keys}, sort_keys=True, ensure_ascii=False)


def conclusion_fingerprint(seam_rows: Iterable[dict[str, Any]]) -> str:
    canonical = canonical_rows(seam_rows, COMPARISON_FIELDS)
    return sha256_json(canonical)


def store_run(
    db_path: str | Path,
    *,
    section_id: str,
    batch_id: str,
    seed: int,
    config_fingerprint: str,
    config: dict[str, Any],
    run_fingerprint: str,
    width: int,
    height: int,
    mask_metrics: dict[str, Any],
    brightness_tolerance: float,
    variance_tolerance: float,
    mask_sha256: str,
    mosaic_sha256: str,
    seam_rows: list[dict[str, Any]],
    outliers: list[dict[str, Any]],
) -> dict[str, Any]:
    run_id = _run_id(section_id, seed, config_fingerprint)
    qualified_count = sum(1 for row in seam_rows if row["conclusion"] == "qualified")
    unqualified_count = len(seam_rows) - qualified_count
    conclusion_sha256 = conclusion_fingerprint(seam_rows)

    with closing(_connect(db_path)) as connection:
        _initialize(connection)
        previous_rows = _read_run_rows(connection, run_id)
        previous_run = connection.execute(
            "SELECT * FROM pipeline_runs WHERE run_id = ?", (run_id,)
        ).fetchone()

        connection.execute("DELETE FROM artifact_outliers WHERE run_id = ?", (run_id,))
        connection.execute("DELETE FROM seam_conclusions WHERE run_id = ?", (run_id,))
        connection.execute(
            """
            INSERT OR REPLACE INTO pipeline_runs (
                run_id, section_id, batch_id, seed, config_fingerprint, config_json,
                run_fingerprint, width, height, seam_count, qualified_count,
                unqualified_count, mask_iou, mask_recall, mask_precision,
                mask_false_discovery_rate, mask_false_positive_rate,
                brightness_tolerance, variance_tolerance, mask_sha256,
                mosaic_sha256, conclusion_sha256
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                section_id,
                batch_id,
                int(seed),
                config_fingerprint,
                json.dumps(config, sort_keys=True, ensure_ascii=False),
                run_fingerprint,
                int(width),
                int(height),
                len(seam_rows),
                int(qualified_count),
                int(unqualified_count),
                float(mask_metrics["iou"]),
                float(mask_metrics["recall"]),
                float(mask_metrics["precision"]),
                float(mask_metrics["false_discovery_rate"]),
                float(mask_metrics["false_positive_rate"]),
                float(brightness_tolerance),
                float(variance_tolerance),
                mask_sha256,
                mosaic_sha256,
                conclusion_sha256,
            ),
        )
        for row in seam_rows:
            connection.execute(
                """
                INSERT INTO seam_conclusions (
                    run_id, section_id, seam_id, position_x, left_block_id,
                    right_block_id, left_segment, right_segment, segment_id,
                    brightness_diff, brightness_signed_diff, brightness_tolerance,
                    brightness_exceeded, variance_diff, variance_signed_diff,
                    variance_tolerance, variance_exceeded, local_truth_pixels,
                    local_predicted_pixels, local_tp, local_fp, local_fn,
                    local_recall, local_precision, local_false_discovery_rate,
                    local_iou, damage_check_qualified, issue_codes, issue_type,
                    issue_label, conclusion, conclusion_label, reason_json
                ) VALUES (
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                    ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                )
                """,
                (
                    run_id,
                    section_id,
                    int(row["seam_id"]),
                    int(row["position_x"]),
                    int(row["left_block_id"]),
                    int(row["right_block_id"]),
                    str(row["left_segment"]),
                    str(row["right_segment"]),
                    str(row["segment_id"]),
                    float(row["brightness_diff"]),
                    float(row["brightness_signed_diff"]),
                    float(row["brightness_tolerance"]),
                    1 if row["brightness_exceeded"] else 0,
                    float(row["variance_diff"]),
                    float(row["variance_signed_diff"]),
                    float(row["variance_tolerance"]),
                    1 if row["variance_exceeded"] else 0,
                    int(row["local_truth_pixels"]),
                    int(row["local_predicted_pixels"]),
                    int(row["local_tp"]),
                    int(row["local_fp"]),
                    int(row["local_fn"]),
                    float(row["local_recall"]),
                    float(row["local_precision"]),
                    float(row["local_false_discovery_rate"]),
                    float(row["local_iou"]),
                    1 if row["damage_check_qualified"] else 0,
                    str(row["issue_codes"]),
                    str(row["issue_type"]),
                    str(row["issue_label"]),
                    str(row["conclusion"]),
                    str(row["conclusion_label"]),
                    _reason_json(row),
                ),
            )

        for outlier in outliers:
            connection.execute(
                """
                INSERT INTO artifact_outliers (
                    run_id, boundary_id, x, y, segment_id, block_id,
                    fused_gradient, original_gradient, gradient_difference,
                    absolute_difference, threshold
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    int(outlier["boundary_id"]),
                    int(outlier["x"]),
                    int(outlier["y"]),
                    str(outlier["segment_id"]),
                    int(outlier["block_id"]),
                    float(outlier["fused_gradient"]),
                    float(outlier["original_gradient"]),
                    float(outlier["gradient_difference"]),
                    float(outlier["absolute_difference"]),
                    float(outlier["threshold"]),
                ),
            )
        connection.commit()

        comparison = {
            "run_id": run_id,
            "previous_run_found": previous_run is not None,
            "previous_identical": None,
            "previous_mismatches": 0,
        }
        if previous_run is not None:
            previous = compare_seam_rows(previous_rows, seam_rows)
            comparison["previous_identical"] = previous["identical"]
            comparison["previous_mismatches"] = previous["mismatch_count"]
        return comparison


def _read_run_rows(connection: sqlite3.Connection, run_id: str) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT * FROM seam_conclusions
        WHERE run_id = ?
        ORDER BY seam_id
        """,
        (run_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def read_section_conclusions(
    db_path: str | Path,
    section_id: str,
    *,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    with closing(_connect(db_path)) as connection:
        _initialize(connection)
        if run_id is None:
            rows = connection.execute(
                """
                SELECT s.*, r.seed, r.batch_id, r.config_fingerprint, r.run_fingerprint,
                       r.mask_iou, r.mask_recall, r.mask_precision,
                       r.mask_false_discovery_rate, r.mask_false_positive_rate,
                       r.mask_sha256, r.mosaic_sha256, r.conclusion_sha256
                FROM seam_conclusions s
                JOIN pipeline_runs r ON r.run_id = s.run_id
                WHERE s.section_id = ?
                ORDER BY r.run_id, s.seam_id
                """,
                (section_id,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT s.*, r.seed, r.batch_id, r.config_fingerprint, r.run_fingerprint,
                       r.mask_iou, r.mask_recall, r.mask_precision,
                       r.mask_false_discovery_rate, r.mask_false_positive_rate,
                       r.mask_sha256, r.mosaic_sha256, r.conclusion_sha256
                FROM seam_conclusions s
                JOIN pipeline_runs r ON r.run_id = s.run_id
                WHERE s.section_id = ? AND s.run_id = ?
                ORDER BY s.seam_id
                """,
                (section_id, run_id),
            ).fetchall()
    return [dict(row) for row in rows]


def read_section_runs(db_path: str | Path, section_id: str) -> list[dict[str, Any]]:
    with closing(_connect(db_path)) as connection:
        _initialize(connection)
        rows = connection.execute(
            "SELECT * FROM pipeline_runs WHERE section_id = ? ORDER BY run_id",
            (section_id,),
        ).fetchall()
    return [dict(row) for row in rows]


def read_section_artifact_outliers(
    db_path: str | Path,
    section_id: str,
    *,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    with closing(_connect(db_path)) as connection:
        _initialize(connection)
        if run_id is None:
            rows = connection.execute(
                """
                SELECT a.* FROM artifact_outliers a
                JOIN pipeline_runs r ON r.run_id = a.run_id
                WHERE r.section_id = ?
                ORDER BY a.run_id, a.absolute_difference DESC, a.y, a.x
                """,
                (section_id,),
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT a.* FROM artifact_outliers a
                JOIN pipeline_runs r ON r.run_id = a.run_id
                WHERE r.section_id = ? AND a.run_id = ?
                ORDER BY a.absolute_difference DESC, a.y, a.x
                """,
                (section_id, run_id),
            ).fetchall()
    return [dict(row) for row in rows]


def compare_seam_rows(
    previous: Iterable[dict[str, Any]],
    current: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    old = canonical_rows(previous, COMPARISON_FIELDS)
    new = canonical_rows(current, COMPARISON_FIELDS)
    old_by_seam = {int(row["seam_id"]): row for row in old}
    new_by_seam = {int(row["seam_id"]): row for row in new}
    mismatch_count = 0
    differences: list[dict[str, Any]] = []
    for seam_id in sorted(set(old_by_seam) | set(new_by_seam)):
        old_row = old_by_seam.get(seam_id)
        new_row = new_by_seam.get(seam_id)
        if old_row == new_row:
            continue
        mismatch_count += 1
        changed_fields = []
        if old_row is None or new_row is None:
            changed_fields = ["missing_row"]
        else:
            changed_fields = [
                key for key in COMPARISON_FIELDS if old_row[key] != new_row[key]
            ]
        differences.append(
            {
                "seam_id": seam_id,
                "changed_fields": changed_fields,
            }
        )
    return {
        "identical": mismatch_count == 0,
        "mismatch_count": mismatch_count,
        "differences": differences,
        "compared_fields": list(COMPARISON_FIELDS),
    }
