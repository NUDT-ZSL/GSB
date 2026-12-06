from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .imaging import decode_png_mask, encode_png_mask
from .models import EventRecord, PipelineResult


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS batch_versions (
    batch_version TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    frames INTEGER NOT NULL,
    bit_depth INTEGER NOT NULL,
    config_json TEXT NOT NULL,
    sample_dir TEXT,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS frames (
    batch_version TEXT NOT NULL REFERENCES batch_versions(batch_version),
    frame_index INTEGER NOT NULL,
    width INTEGER NOT NULL,
    height INTEGER NOT NULL,
    bright_path TEXT,
    fluorescence_path TEXT,
    background_stats_json TEXT,
    PRIMARY KEY (batch_version, frame_index)
);

CREATE TABLE IF NOT EXISTS instances (
    instance_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_version TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    instance_index INTEGER NOT NULL,
    track_id TEXT,
    class_label TEXT NOT NULL,
    confidence REAL NOT NULL,
    centroid_x REAL NOT NULL,
    centroid_y REAL NOT NULL,
    bbox_x0 INTEGER NOT NULL,
    bbox_y0 INTEGER NOT NULL,
    bbox_x1 INTEGER NOT NULL,
    bbox_y1 INTEGER NOT NULL,
    area INTEGER NOT NULL,
    circularity REAL NOT NULL,
    mean_brightfield REAL,
    mean_fluorescence REAL,
    descriptor_blob BLOB,
    descriptor_dim INTEGER,
    basis_json TEXT NOT NULL,
    features_json TEXT NOT NULL,
    mask_png BLOB NOT NULL,
    mask_width INTEGER NOT NULL,
    mask_height INTEGER NOT NULL,
    UNIQUE (batch_version, frame_index, instance_index)
);
CREATE INDEX IF NOT EXISTS idx_instances_version_track
    ON instances(batch_version, track_id);
CREATE INDEX IF NOT EXISTS idx_instances_version_frame
    ON instances(batch_version, frame_index);

CREATE TABLE IF NOT EXISTS tracks (
    batch_version TEXT NOT NULL REFERENCES batch_versions(batch_version),
    track_id TEXT NOT NULL,
    class_label TEXT NOT NULL,
    origin TEXT NOT NULL,
    parent_track_id TEXT,
    first_frame INTEGER NOT NULL,
    last_frame INTEGER NOT NULL,
    survived_frames INTEGER NOT NULL,
    observed_frame_count INTEGER NOT NULL,
    missing_frame_count INTEGER NOT NULL,
    division_count INTEGER NOT NULL,
    occlusion_count INTEGER NOT NULL,
    total_path_length REAL NOT NULL,
    mean_displacement REAL NOT NULL,
    event_ids_json TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    PRIMARY KEY (batch_version, track_id)
);

CREATE TABLE IF NOT EXISTS track_observations (
    batch_version TEXT NOT NULL,
    track_id TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    instance_id INTEGER,
    match_method TEXT NOT NULL,
    iou REAL NOT NULL,
    displacement REAL NOT NULL,
    area_change_ratio REAL NOT NULL,
    cost REAL NOT NULL,
    predicted_x REAL,
    predicted_y REAL,
    position_distance REAL,
    descriptor_distance REAL,
    recovery_gap_frames INTEGER NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (batch_version, track_id, frame_index),
    FOREIGN KEY (instance_id) REFERENCES instances(instance_id)
);
CREATE INDEX IF NOT EXISTS idx_observations_version_frame
    ON track_observations(batch_version, frame_index);

CREATE TABLE IF NOT EXISTS events (
    event_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_version TEXT NOT NULL,
    event_code TEXT NOT NULL,
    event_type TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    transition_frame INTEGER,
    key_frames_json TEXT NOT NULL,
    track_id TEXT,
    parent_track_id TEXT,
    child_track_ids_json TEXT NOT NULL,
    related_track_ids_json TEXT NOT NULL,
    confidence REAL NOT NULL,
    evidence_json TEXT NOT NULL,
    UNIQUE (batch_version, event_code)
);
CREATE INDEX IF NOT EXISTS idx_events_version_type_frame
    ON events(batch_version, event_type, frame_index);

CREATE TABLE IF NOT EXISTS event_evidence (
    evidence_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_version TEXT NOT NULL,
    event_code TEXT NOT NULL,
    evidence_type TEXT NOT NULL,
    frame_index INTEGER,
    track_id TEXT,
    mask_png BLOB,
    metadata_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS consistency_issues (
    issue_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_version TEXT NOT NULL,
    check_code TEXT NOT NULL,
    severity TEXT NOT NULL,
    frame_index INTEGER,
    track_id TEXT,
    instance_index INTEGER,
    message TEXT NOT NULL,
    suggested_action TEXT NOT NULL,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_issues_version_severity
    ON consistency_issues(batch_version, severity);

CREATE TABLE IF NOT EXISTS acceptance_reports (
    batch_version TEXT PRIMARY KEY
        REFERENCES batch_versions(batch_version),
    report_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);
"""


def json_dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, indent=2, default=str)


class BatchExistsError(RuntimeError):
    pass


class BatchRepository:
    def __init__(self, db_path: str | Path):
        self.db_path = Path(db_path)
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA_SQL)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "BatchRepository":
        return self

    def __exit__(self, exc_type: Any, exc: Any, traceback: Any) -> None:
        self.close()

    def get_batch(self, batch_version: str) -> sqlite3.Row | None:
        return self.conn.execute(
            "SELECT * FROM batch_versions WHERE batch_version = ?", (batch_version,)
        ).fetchone()

    def list_batches(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT b.*,
                   (SELECT COUNT(*) FROM instances i WHERE i.batch_version=b.batch_version) AS instance_count,
                   (SELECT COUNT(*) FROM tracks t WHERE t.batch_version=b.batch_version) AS track_count,
                   (SELECT COUNT(*) FROM events e WHERE e.batch_version=b.batch_version) AS event_count
            FROM batch_versions b
            ORDER BY b.created_at, b.batch_version
            """
        ).fetchall()
        return [dict(row) for row in rows]

    def save_pipeline(
        self,
        result: PipelineResult,
        summaries: list[dict[str, Any]],
        checklist_summary: dict[str, Any],
        sample_dir: str | Path,
        created_at: str,
    ) -> None:
        version = result.config.batch_version
        if self.get_batch(version) is not None:
            raise BatchExistsError(
                f"批次版本 {version} 已存在；请使用新的 --batch-version，数据库不会覆盖旧记录"
            )
        generator = result.config.generator
        sample_path = Path(sample_dir)
        instance_track: dict[tuple[int, int], str] = {}
        for track in result.tracks.values():
            for frame, observation in track.observations.items():
                instance_track[(frame, observation.instance.index)] = track.track_id

        with self.conn:
            self.conn.execute(
                """
                INSERT INTO batch_versions(
                    batch_version, created_at, seed, width, height, frames, bit_depth,
                    config_json, sample_dir, notes
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    version,
                    created_at,
                    generator.seed,
                    generator.width,
                    generator.height,
                    generator.frames,
                    generator.bit_depth,
                    json_dumps(result.config.to_dict()),
                    str(sample_path),
                    f"deterministic synthetic run; checklist={checklist_summary['total']} issues",
                ),
            )

            for frame in range(generator.frames):
                self.conn.execute(
                    """
                    INSERT INTO frames(
                        batch_version, frame_index, width, height, bright_path,
                        fluorescence_path, background_stats_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version,
                        frame,
                        generator.width,
                        generator.height,
                        str(sample_path / "brightfield" / f"frame_{frame:03d}.png"),
                        str(sample_path / "fluorescence" / f"frame_{frame:03d}.png"),
                        json_dumps({"background_sigma": result.config.segmentation.background_sigma}),
                    ),
                )

            instance_id_map: dict[tuple[int, int], int] = {}
            for frame, instances in result.instances_by_frame.items():
                for instance in instances:
                    x0, y0, x1, y1 = instance.bbox
                    mask_crop = instance.mask_crop
                    cursor = self.conn.execute(
                        """
                        INSERT INTO instances(
                            batch_version, frame_index, instance_index, track_id,
                            class_label, confidence, centroid_x, centroid_y,
                            bbox_x0, bbox_y0, bbox_x1, bbox_y1, area, circularity,
                            mean_brightfield, mean_fluorescence, descriptor_blob,
                            descriptor_dim, basis_json, features_json, mask_png,
                            mask_width, mask_height
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version,
                            frame,
                            instance.index,
                            instance_track.get((frame, instance.index)),
                            instance.class_label,
                            instance.confidence,
                            instance.centroid_x,
                            instance.centroid_y,
                            x0,
                            y0,
                            x1,
                            y1,
                            instance.area,
                            instance.circularity,
                            instance.features.get("mean_brightfield"),
                            instance.features.get("mean_fluorescence"),
                            np.asarray(instance.descriptor, dtype=np.float32).tobytes(),
                            int(instance.descriptor.shape[0]),
                            json_dumps(instance.basis),
                            json_dumps(instance.features),
                            encode_png_mask(mask_crop),
                            x1 - x0,
                            y1 - y0,
                        ),
                    )
                    instance_id_map[(frame, instance.index)] = int(cursor.lastrowid)

            summary_by_track = {item["track_id"]: item for item in summaries}
            for track in sorted(result.tracks.values(), key=lambda item: item.track_id):
                summary = summary_by_track[track.track_id]
                summary["batch_version"] = version
                self.conn.execute(
                    """
                    INSERT INTO tracks(
                        batch_version, track_id, class_label, origin, parent_track_id,
                        first_frame, last_frame, survived_frames, observed_frame_count,
                        missing_frame_count, division_count, occlusion_count,
                        total_path_length, mean_displacement, event_ids_json, summary_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version,
                        track.track_id,
                        summary["class_label"],
                        track.origin,
                        track.parent_track_id,
                        track.first_frame,
                        track.last_frame,
                        summary["survived_frames"],
                        summary["observed_frame_count"],
                        summary["missing_frame_count"],
                        track.division_count,
                        track.occlusion_count,
                        summary["total_path_length"],
                        summary["mean_displacement"],
                        json_dumps(track.event_ids),
                        json_dumps(summary),
                    ),
                )
                for frame, observation in sorted(track.observations.items()):
                    self.conn.execute(
                        """
                        INSERT INTO track_observations(
                            batch_version, track_id, frame_index, instance_id,
                            match_method, iou, displacement, area_change_ratio, cost,
                            predicted_x, predicted_y, position_distance,
                            descriptor_distance, recovery_gap_frames, evidence_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version,
                            track.track_id,
                            frame,
                            instance_id_map.get((frame, observation.instance.index)),
                            observation.match_method,
                            observation.iou,
                            observation.displacement,
                            observation.area_change_ratio,
                            observation.cost,
                            observation.predicted_x,
                            observation.predicted_y,
                            observation.position_distance,
                            observation.descriptor_distance,
                            observation.recovery_gap_frames,
                            json_dumps(observation.evidence),
                        ),
                    )

            for event in result.events:
                cursor = self.conn.execute(
                    """
                    INSERT INTO events(
                        batch_version, event_code, event_type, frame_index,
                        transition_frame, key_frames_json, track_id, parent_track_id,
                        child_track_ids_json, related_track_ids_json, confidence,
                        evidence_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version,
                        event.event_code,
                        event.event_type,
                        event.frame_index,
                        event.transition_frame,
                        json_dumps(event.key_frames),
                        event.track_id,
                        event.parent_track_id,
                        json_dumps(event.child_track_ids),
                        json_dumps(event.related_track_ids),
                        event.confidence,
                        json_dumps(event.evidence),
                    ),
                )
                event_id = int(cursor.lastrowid)
                for evidence_index, mask in enumerate(event.evidence_masks):
                    self.conn.execute(
                        """
                        INSERT INTO event_evidence(
                            batch_version, event_code, evidence_type, frame_index,
                            track_id, mask_png, metadata_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            version,
                            event.event_code,
                            "overlap_mask",
                            event.frame_index,
                            event.track_id,
                            encode_png_mask(mask),
                            json_dumps({"event_id": event_id, "evidence_index": evidence_index}),
                        ),
                    )

            for issue in result.issues:
                self.conn.execute(
                    """
                    INSERT INTO consistency_issues(
                        batch_version, check_code, severity, frame_index, track_id,
                        instance_index, message, suggested_action, details_json, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        version,
                        issue.check_code,
                        issue.severity,
                        issue.frame_index,
                        issue.track_id,
                        issue.instance_index,
                        issue.message,
                        issue.suggested_action,
                        json_dumps(issue.details),
                        created_at,
                    ),
                )

            self.conn.execute(
                """
                INSERT INTO acceptance_reports(batch_version, report_json, created_at)
                VALUES (?, ?, ?)
                """,
                (version, json_dumps(result.acceptance), created_at),
            )

    def query_events(self, batch_version: str, event_type: str | None = None) -> list[dict[str, Any]]:
        sql = "SELECT * FROM events WHERE batch_version = ?"
        params: list[Any] = [batch_version]
        if event_type:
            sql += " AND event_type = ?"
            params.append(event_type)
        sql += " ORDER BY frame_index, event_code"
        return [dict(row) for row in self.conn.execute(sql, params).fetchall()]

    def query_checklist(self, batch_version: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """
            SELECT * FROM consistency_issues
            WHERE batch_version = ?
            ORDER BY CASE severity WHEN 'critical' THEN 0 WHEN 'warning' THEN 1 ELSE 2 END,
                     frame_index, track_id, check_code
            """,
            (batch_version,),
        ).fetchall()
        return [dict(row) for row in rows]

    def query_track_summaries(self, batch_version: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM tracks WHERE batch_version = ? ORDER BY track_id",
            (batch_version,),
        ).fetchall()
        result = []
        for row in rows:
            item = dict(row)
            item["summary"] = json.loads(item.pop("summary_json"))
            item["event_ids"] = json.loads(item.pop("event_ids_json"))
            result.append(item)
        return result

    def query_track_sequence(
        self, batch_version: str, track_id: str
    ) -> dict[str, Any]:
        track_row = self.conn.execute(
            "SELECT * FROM tracks WHERE batch_version = ? AND track_id = ?",
            (batch_version, track_id),
        ).fetchone()
        if track_row is None:
            raise KeyError(f"track {track_id} not found in batch {batch_version}")
        batch = self.get_batch(batch_version)
        width = int(batch["width"])
        height = int(batch["height"])
        observation_rows = self.conn.execute(
            """
            SELECT o.*, i.mask_png, i.bbox_x0, i.bbox_y0, i.bbox_x1, i.bbox_y1,
                   i.mask_width, i.mask_height, i.class_label AS instance_class,
                   i.confidence AS instance_confidence
            FROM track_observations o
            LEFT JOIN instances i
              ON i.batch_version = o.batch_version AND i.instance_id = o.instance_id
            WHERE o.batch_version = ? AND o.track_id = ?
            ORDER BY o.frame_index
            """,
            (batch_version, track_id),
        ).fetchall()
        observations: list[dict[str, Any]] = []
        for row in observation_rows:
            item = dict(row)
            mask_full = np.zeros((height, width), dtype=bool)
            if item.get("mask_png"):
                crop = decode_png_mask(item["mask_png"])
                x0, y0, x1, y1 = (
                    item["bbox_x0"],
                    item["bbox_y0"],
                    item["bbox_x1"],
                    item["bbox_y1"],
                )
                mask_full[y0:y1, x0:x1] = crop
            item["mask_full"] = mask_full
            item["evidence_parsed"] = json.loads(item["evidence_json"])
            observations.append(item)
        return {"track": dict(track_row), "observations": observations}

    def get_acceptance_report(self, batch_version: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT report_json FROM acceptance_reports WHERE batch_version = ?",
            (batch_version,),
        ).fetchone()
        return json.loads(row["report_json"]) if row else None
