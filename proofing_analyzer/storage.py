"""SQLite persistence and decision playback for the proofing analyzer."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA = """
CREATE TABLE IF NOT EXISTS analysis_runs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    detector_version TEXT NOT NULL,
    environment_version TEXT,
    source_path TEXT NOT NULL,
    config_json TEXT NOT NULL,
    frame_count INTEGER NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_runs_batch ON analysis_runs(batch_id, id DESC);

CREATE TABLE IF NOT EXISTS frame_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    frame_index INTEGER,
    grid_index INTEGER NOT NULL,
    timestamp TEXT NOT NULL,
    alignment TEXT NOT NULL,
    stage TEXT NOT NULL,
    stage_confidence REAL NOT NULL,
    area_ratio REAL NOT NULL,
    bbox_expansion_rate REAL NOT NULL,
    texture_roughness REAL NOT NULL,
    edge_fragmentation REAL NOT NULL,
    dry_crack_score REAL NOT NULL,
    wet_reflection_score REAL NOT NULL,
    collapse_score REAL NOT NULL,
    primary_surface_state TEXT NOT NULL,
    needs_review INTEGER NOT NULL,
    review_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    environment_json TEXT NOT NULL,
    environment_version TEXT,
    mask_path TEXT
);
CREATE INDEX IF NOT EXISTS idx_frames_lookup
    ON frame_results(run_id, batch_id, frame_index, grid_index);

CREATE TABLE IF NOT EXISTS stage_transitions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    frame_index INTEGER,
    grid_index INTEGER,
    timestamp TEXT NOT NULL,
    from_stage TEXT NOT NULL,
    to_stage TEXT NOT NULL,
    condition TEXT NOT NULL,
    confidence REAL NOT NULL,
    insufficient_evidence INTEGER NOT NULL,
    evidence_json TEXT NOT NULL,
    review_window_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_transitions_lookup
    ON stage_transitions(run_id, batch_id, frame_index);

CREATE TABLE IF NOT EXISTS reviews (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    frame_index INTEGER,
    grid_index INTEGER,
    timestamp TEXT NOT NULL,
    stage TEXT NOT NULL,
    confidence REAL NOT NULL,
    conflict_features_json TEXT NOT NULL,
    evidence_json TEXT NOT NULL,
    suggested_window_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_reviews_lookup
    ON reviews(run_id, batch_id, frame_index);

CREATE TABLE IF NOT EXISTS environment_readings (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id INTEGER NOT NULL REFERENCES analysis_runs(id) ON DELETE CASCADE,
    batch_id TEXT NOT NULL,
    frame_index INTEGER,
    timestamp TEXT NOT NULL,
    temperature_c REAL,
    humidity_pct REAL,
    version TEXT
);
CREATE INDEX IF NOT EXISTS idx_environment_lookup
    ON environment_readings(run_id, batch_id, frame_index);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def _run_key(batch: dict[str, Any], config: dict[str, Any], source_path: str) -> str:
    digest = hashlib.sha256()
    digest.update(source_path.encode("utf-8"))
    digest.update(_json(config).encode("utf-8"))
    digest.update(str(batch["batch_id"]).encode("utf-8"))
    for row in batch["frames"]:
        digest.update(
            (
                f"{row.get('frame_index')}|{row['timestamp']}|{row['stage']}|"
                f"{row['area_ratio']}|{row['bbox_expansion_rate']}|"
                f"{row['texture_roughness']}"
            ).encode("utf-8")
        )
    return digest.hexdigest()


class AnalysisStore:
    """Thin SQLite wrapper; all data stays in the local database file."""

    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.execute("PRAGMA foreign_keys = ON")
        self.connection.executescript(SCHEMA)

    def __enter__(self) -> "AnalysisStore":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        if exc_type is None:
            self.connection.commit()
        else:
            self.connection.rollback()
        self.connection.close()

    def save_analysis(self, result: dict[str, Any]) -> list[int]:
        run_ids: list[int] = []
        config = result.get("config") or {}
        created_at = datetime.now(timezone.utc).isoformat()
        for batch in result.get("batches", []):
            run_key = _run_key(batch, config, result.get("source_path", ""))
            cursor = self.connection.execute(
                """
                INSERT INTO analysis_runs
                    (run_key, batch_id, detector_version, environment_version,
                     source_path, config_json, frame_count, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_key,
                    batch["batch_id"],
                    config.get("detector_version", "unknown"),
                    batch.get("environment_version"),
                    result.get("source_path", ""),
                    _json(config),
                    len(batch["frames"]),
                    created_at,
                ),
            )
            run_id = int(cursor.lastrowid)
            run_ids.append(run_id)
            for row in batch["frames"]:
                self.connection.execute(
                    """
                    INSERT INTO frame_results
                        (run_id, batch_id, frame_index, grid_index, timestamp, alignment,
                         stage, stage_confidence, area_ratio, bbox_expansion_rate,
                         texture_roughness, edge_fragmentation, dry_crack_score,
                         wet_reflection_score, collapse_score, primary_surface_state,
                         needs_review, review_json, evidence_json, environment_json,
                         environment_version, mask_path)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch["batch_id"],
                        row.get("frame_index"),
                        row["grid_index"],
                        row["timestamp"],
                        row["alignment"],
                        row["stage"],
                        row["stage_confidence"],
                        row["area_ratio"],
                        row["bbox_expansion_rate"],
                        row["texture_roughness"],
                        row["edge_fragmentation"],
                        row["dry_crack_score"],
                        row["wet_reflection_score"],
                        row["collapse_score"],
                        row["primary_surface_state"],
                        int(bool(row["needs_review"])),
                        _json(
                            {
                                "conflict_features": row.get("conflict_features", []),
                                "review_reasons": row.get("review_reasons", []),
                            }
                        ),
                        _json(row.get("stage_evidence", {})),
                        _json(row.get("environment_reading", {})),
                        row.get("environment_version"),
                        row.get("mask_path"),
                    ),
                )
            for transition in batch.get("transitions", []):
                self.connection.execute(
                    """
                    INSERT INTO stage_transitions
                        (run_id, batch_id, frame_index, grid_index, timestamp,
                         from_stage, to_stage, condition, confidence,
                         insufficient_evidence, evidence_json, review_window_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch["batch_id"],
                        transition.get("frame_index"),
                        transition.get("grid_index"),
                        transition["timestamp"],
                        transition["from_stage"],
                        transition["to_stage"],
                        transition["condition"],
                        transition["confidence"],
                        int(bool(transition["insufficient_evidence"])),
                        _json(transition.get("evidence", {})),
                        _json(transition.get("review_window", {})),
                    ),
                )
            for review in batch.get("reviews", []):
                self.connection.execute(
                    """
                    INSERT INTO reviews
                        (run_id, batch_id, frame_index, grid_index, timestamp, stage,
                         confidence, conflict_features_json, evidence_json,
                         suggested_window_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch["batch_id"],
                        review.get("frame_index"),
                        review.get("grid_index"),
                        review["timestamp"],
                        review["stage"],
                        review["confidence"],
                        _json(review.get("conflict_features", [])),
                        _json(review.get("evidence", [])),
                        _json(review.get("suggested_manual_window", {})),
                    ),
                )
            for reading in batch.get("environment", []):
                self.connection.execute(
                    """
                    INSERT INTO environment_readings
                        (run_id, batch_id, frame_index, timestamp, temperature_c,
                         humidity_pct, version)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        batch["batch_id"],
                        reading.get("frame_index"),
                        str(reading.get("timestamp", "")),
                        reading.get("temperature_c"),
                        reading.get("humidity_pct"),
                        reading.get("version"),
                    ),
                )
        self.connection.commit()
        return run_ids

    def latest_run(self, batch_id: str, run_id: int | None = None) -> sqlite3.Row | None:
        if run_id is not None:
            return self.connection.execute(
                "SELECT * FROM analysis_runs WHERE id = ? AND batch_id = ?",
                (run_id, batch_id),
            ).fetchone()
        return self.connection.execute(
            "SELECT * FROM analysis_runs WHERE batch_id = ? ORDER BY id DESC LIMIT 1",
            (batch_id,),
        ).fetchone()

    def batches(
        self, current_environment_version: str | None = None
    ) -> list[dict[str, Any]]:
        rows = self.connection.execute(
            """
            SELECT batch_id, MAX(id) AS latest_run_id
            FROM analysis_runs
            GROUP BY batch_id
            ORDER BY batch_id
            """
        ).fetchall()
        result = []
        for row in rows:
            run = self.latest_run(row["batch_id"])
            versions = self.connection.execute(
                """
                SELECT DISTINCT version FROM environment_readings
                WHERE run_id = ? AND batch_id = ? AND version IS NOT NULL
                """,
                (run["id"], row["batch_id"]),
            ).fetchall()
            reading_versions = sorted(item["version"] for item in versions)
            if current_environment_version is not None:
                version_mismatch = (
                    current_environment_version != run["environment_version"]
                )
            else:
                version_mismatch = (
                    len(reading_versions) > 1
                    or (
                        bool(reading_versions)
                        and run["environment_version"] not in reading_versions
                    )
                )
            result.append(
                {
                    "batch_id": row["batch_id"],
                    "latest_run_id": row["latest_run_id"],
                    "environment_version_at_analysis": run["environment_version"],
                    "environment_reading_versions": reading_versions,
                    "environment_version_mismatch": bool(version_mismatch),
                }
            )
        return result

    def query_frame(
        self,
        batch_id: str,
        frame_index: int,
        *,
        run_id: int | None = None,
        grid_index: int | None = None,
        current_environment_version: str | None = None,
    ) -> dict[str, Any] | None:
        run = self.latest_run(batch_id, run_id)
        if run is None:
            return None
        if grid_index is None:
            row = self.connection.execute(
                """
                SELECT * FROM frame_results
                WHERE run_id = ? AND batch_id = ? AND frame_index = ?
                ORDER BY grid_index ASC LIMIT 1
                """,
                (run["id"], batch_id, frame_index),
            ).fetchone()
        else:
            row = self.connection.execute(
                """
                SELECT * FROM frame_results
                WHERE run_id = ? AND batch_id = ? AND frame_index = ? AND grid_index = ?
                ORDER BY grid_index ASC LIMIT 1
                """,
                (run["id"], batch_id, frame_index, grid_index),
            ).fetchone()
        if row is None:
            return None

        evidence = json.loads(row["evidence_json"])
        review = json.loads(row["review_json"])
        environment = json.loads(row["environment_json"])
        transitions = self.connection.execute(
            """
            SELECT frame_index, grid_index, timestamp, from_stage, to_stage, condition,
                   confidence, insufficient_evidence, evidence_json, review_window_json
            FROM stage_transitions
            WHERE run_id = ? AND batch_id = ?
            ORDER BY grid_index ASC
            """,
            (run["id"], batch_id),
        ).fetchall()
        transition_items = []
        for transition in transitions:
            transition_dict = {
                key: value
                for key, value in dict(transition).items()
                if key not in {"evidence_json", "review_window_json"}
            }
            transition_items.append(
                {
                    **transition_dict,
                    "insufficient_evidence": bool(transition["insufficient_evidence"]),
                    "evidence": json.loads(transition["evidence_json"]),
                    "review_window": json.loads(transition["review_window_json"]),
                }
            )
        nearest_transition = None
        for transition in transition_items:
            if transition["grid_index"] is not None:
                distance = abs(int(transition["grid_index"]) - int(row["grid_index"]))
                if nearest_transition is None or distance < nearest_transition[0]:
                    nearest_transition = (distance, transition)

        config = json.loads(run["config_json"])
        stage_config = config.get("stage", {})
        explanation_factors = []
        explanation_reasons: list[str] = []
        if row["stage"] == "overproof":
            area_slope = float(evidence.get("area_slope_per_s", 0.0))
            roughness_delta = float(evidence.get("roughness_delta", 0.0))
            crack_delta = float(evidence.get("crack_score_delta", 0.0))
            explanation_factors = [
                {
                    "feature": "area_ratio",
                    "value": row["area_ratio"],
                    "threshold_reference": stage_config.get("overproof_area"),
                    "comparison": ">=",
                },
                {
                    "feature": "bbox_expansion_rate",
                    "value": row["bbox_expansion_rate"],
                    "threshold_reference": stage_config.get("collapse_bbox_rate"),
                    "comparison": "<=",
                },
                {
                    "feature": "roughness_delta",
                    "value": roughness_delta,
                    "threshold_reference": stage_config.get("roughness_rise"),
                    "comparison": ">=",
                },
                {
                    "feature": "crack_score_delta",
                    "value": crack_delta,
                    "threshold_reference": 0.05,
                    "comparison": ">=",
                },
            ]
            if row["area_ratio"] >= float(stage_config.get("overproof_area", 0.0)):
                explanation_reasons.append("变化面积比例已达到过发面积区间")
            if row["bbox_expansion_rate"] <= float(
                stage_config.get("collapse_bbox_rate", 0.0)
            ) or area_slope < 0:
                explanation_reasons.append("外接框扩散或面积增长转为停滞/收缩")
            if roughness_delta >= float(stage_config.get("roughness_rise", 0.0)):
                explanation_reasons.append("表面粗糙度相对基线段明显上升")
            if crack_delta >= 0.05:
                explanation_reasons.append("干裂纹理分数相对基线段快速上升")
        else:
            explanation_factors = [
                {"feature": "area_ratio", "value": row["area_ratio"]},
                {
                    "feature": "bbox_expansion_rate",
                    "value": row["bbox_expansion_rate"],
                },
                {"feature": "texture_roughness", "value": row["texture_roughness"]},
            ]

        reading_rows = self.connection.execute(
            """
            SELECT DISTINCT version FROM environment_readings
            WHERE run_id = ? AND batch_id = ? AND version IS NOT NULL
            """,
            (run["id"], batch_id),
        ).fetchall()
        reading_versions = sorted(item["version"] for item in reading_rows)
        current_version = (
            current_environment_version
            if current_environment_version is not None
            else run["environment_version"]
        )
        if current_environment_version is not None:
            version_mismatch = current_version != run["environment_version"]
        else:
            version_mismatch = (
                len(reading_versions) > 1
                or (
                    bool(reading_versions)
                    and run["environment_version"] not in reading_versions
                )
            )
        return {
            "run_id": run["id"],
            "run_key": run["run_key"],
            "batch_id": batch_id,
            "frame_index": row["frame_index"],
            "grid_index": row["grid_index"],
            "timestamp": row["timestamp"],
            "alignment": row["alignment"],
            "stage": row["stage"],
            "confidence": row["stage_confidence"],
            "features": {
                "area_ratio": row["area_ratio"],
                "bbox_expansion_rate": row["bbox_expansion_rate"],
                "texture_roughness": row["texture_roughness"],
                "edge_fragmentation": row["edge_fragmentation"],
                "dry_crack_score": row["dry_crack_score"],
                "wet_reflection_score": row["wet_reflection_score"],
                "collapse_score": row["collapse_score"],
                "primary_surface_state": row["primary_surface_state"],
            },
            "decision_evidence": evidence,
            "decision_explanation": {
                "stage": row["stage"],
                "why": (
                    "过发：" + "；".join(explanation_reasons) + "。"
                    if row["stage"] == "overproof"
                    else f"判定为 {row['stage']}，依据见 decision_evidence。"
                ),
                "factors": explanation_factors,
                "nearest_transition": nearest_transition[1] if nearest_transition else None,
            },
            "review": {
                **review,
                "needs_review": bool(row["needs_review"]),
            },
            "environment": environment,
            "environment_version_at_analysis": run["environment_version"],
            "current_environment_version": current_version,
            "environment_version_mismatch": bool(version_mismatch),
        }


def query_frame(
    db_path: str | Path,
    batch_id: str,
    frame_index: int,
    *,
    grid_index: int | None = None,
    run_id: int | None = None,
    current_environment_version: str | None = None,
) -> dict[str, Any] | None:
    with AnalysisStore(db_path) as store:
        return store.query_frame(
            batch_id,
            frame_index,
            grid_index=grid_index,
            run_id=run_id,
            current_environment_version=current_environment_version,
        )
