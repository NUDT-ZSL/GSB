from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    input_path TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    status TEXT NOT NULL,
    elapsed_sec REAL,
    peak_rss_mib REAL,
    task_count INTEGER NOT NULL DEFAULT 0,
    direction_count INTEGER NOT NULL DEFAULT 0,
    alternative_count INTEGER NOT NULL DEFAULT 0,
    regenerated_count INTEGER NOT NULL DEFAULT 0,
    resources_ok INTEGER,
    target_rss_mib REAL
);

CREATE TABLE IF NOT EXISTS tasks (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    rescue_summary TEXT NOT NULL,
    rescue_lat REAL,
    rescue_lon REAL,
    rescue_elevation_m REAL,
    observer_lat REAL,
    observer_lon REAL,
    observer_elevation_m REAL,
    terrain_version TEXT NOT NULL,
    landmark_version TEXT NOT NULL,
    direction_count INTEGER NOT NULL,
    alternative_count INTEGER NOT NULL,
    manifest_path TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id),
    FOREIGN KEY (run_id) REFERENCES runs(run_id)
);

CREATE TABLE IF NOT EXISTS terrain_segments (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    azimuth_start_deg REAL NOT NULL,
    azimuth_end_deg REAL NOT NULL,
    pitch_min_deg REAL NOT NULL,
    pitch_max_deg REAL NOT NULL,
    version TEXT NOT NULL,
    heights_json TEXT NOT NULL,
    aspects_json TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id, segment_id),
    FOREIGN KEY (run_id, task_id) REFERENCES tasks(run_id, task_id)
);

CREATE TABLE IF NOT EXISTS landmarks (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    landmark_id TEXT NOT NULL,
    name TEXT NOT NULL,
    lat REAL,
    lon REAL,
    elevation_m REAL,
    visibility TEXT NOT NULL,
    version TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id, landmark_id),
    FOREIGN KEY (run_id, task_id) REFERENCES tasks(run_id, task_id)
);

CREATE TABLE IF NOT EXISTS directions (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    reported_index INTEGER NOT NULL,
    direction_id TEXT NOT NULL,
    nav_index INTEGER NOT NULL,
    azimuth_deg REAL NOT NULL,
    reported_azimuth_deg REAL NOT NULL,
    pitch_deg REAL NOT NULL,
    pitch_band TEXT NOT NULL,
    captured_at TEXT NOT NULL,
    crs TEXT NOT NULL,
    width_px INTEGER NOT NULL,
    height_px INTEGER NOT NULL,
    horizontal_fov_deg REAL NOT NULL,
    environment_text TEXT NOT NULL,
    terrain_version TEXT NOT NULL,
    landmark_version TEXT NOT NULL,
    terrain_segment_ids_json TEXT NOT NULL,
    status TEXT NOT NULL,
    reason_category TEXT,
    reason_category_label TEXT,
    reason_detail TEXT NOT NULL,
    reason_refs_json TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    substitute_source_json TEXT,
    review_points_json TEXT NOT NULL,
    text_entries_json TEXT NOT NULL,
    sequence_issue_json TEXT,
    landmark_projections_json TEXT NOT NULL,
    rescue_annotation_json TEXT NOT NULL,
    control_points_json TEXT NOT NULL,
    image_path TEXT NOT NULL,
    regenerated INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (run_id, task_id, reported_index),
    FOREIGN KEY (run_id, task_id) REFERENCES tasks(run_id, task_id)
);

CREATE TABLE IF NOT EXISTS text_entries (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    direction_id TEXT NOT NULL,
    reported_index INTEGER NOT NULL,
    entry_index INTEGER NOT NULL,
    text TEXT NOT NULL,
    char_start INTEGER NOT NULL,
    char_end INTEGER NOT NULL,
    azimuth_deg REAL NOT NULL,
    terrain_segment_id TEXT NOT NULL,
    text_kind TEXT NOT NULL,
    terrain_kind TEXT NOT NULL,
    is_contradiction INTEGER NOT NULL,
    detail TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id, reported_index, entry_index),
    FOREIGN KEY (run_id, task_id, reported_index)
        REFERENCES directions(run_id, task_id, reported_index)
);

CREATE TABLE IF NOT EXISTS navigation_frames (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    reported_index INTEGER NOT NULL,
    direction_id TEXT NOT NULL,
    azimuth_deg REAL NOT NULL,
    reported_azimuth_deg REAL NOT NULL,
    previous_delta_deg REAL,
    status TEXT NOT NULL,
    reason_category TEXT,
    substitute_source_json TEXT,
    image_path TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id, seq),
    FOREIGN KEY (run_id, task_id, reported_index)
        REFERENCES directions(run_id, task_id, reported_index)
);

CREATE TABLE IF NOT EXISTS reviews (
    run_id TEXT NOT NULL,
    task_id TEXT NOT NULL,
    reported_index INTEGER NOT NULL,
    direction_id TEXT NOT NULL,
    reason_category TEXT NOT NULL,
    reason_label TEXT NOT NULL,
    reason_detail TEXT NOT NULL,
    involved_refs_json TEXT NOT NULL,
    substitute_source_json TEXT,
    review_points_json TEXT NOT NULL,
    PRIMARY KEY (run_id, task_id, reported_index),
    FOREIGN KEY (run_id, task_id, reported_index)
        REFERENCES directions(run_id, task_id, reported_index)
);

CREATE INDEX IF NOT EXISTS idx_directions_task ON directions(run_id, task_id, nav_index);
CREATE INDEX IF NOT EXISTS idx_text_contradictions
    ON text_entries(run_id, task_id, is_contradiction);
CREATE INDEX IF NOT EXISTS idx_reviews_category ON reviews(run_id, task_id, reason_category);
"""


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


class ReviewStore:
    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(self.path)
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def start_run(
        self,
        run_id: str,
        created_at: str,
        input_path: str,
        output_dir: str,
    ) -> None:
        self.connection.execute(
            """
            INSERT INTO runs(run_id, created_at, input_path, output_dir, status)
            VALUES (?, ?, ?, ?, 'running')
            """,
            (run_id, created_at, input_path, output_dir),
        )
        self.connection.commit()

    def finish_run(
        self,
        run_id: str,
        status: str,
        elapsed_sec: float,
        peak_rss_mib: float,
        task_count: int,
        direction_count: int,
        alternative_count: int,
        regenerated_count: int,
        resources_ok: bool,
        target_rss_mib: float,
    ) -> None:
        self.connection.execute(
            """
            UPDATE runs SET status = ?, elapsed_sec = ?, peak_rss_mib = ?,
                task_count = ?, direction_count = ?, alternative_count = ?,
                regenerated_count = ?, resources_ok = ?, target_rss_mib = ?
            WHERE run_id = ?
            """,
            (
                status,
                elapsed_sec,
                peak_rss_mib,
                task_count,
                direction_count,
                alternative_count,
                regenerated_count,
                1 if resources_ok else 0,
                target_rss_mib,
                run_id,
            ),
        )
        self.connection.commit()

    def add_task(
        self,
        run_id: str,
        task: Any,
        manifest_path: str,
        metadata_frames: list[dict[str, Any]],
        alternatives: dict[str, dict[str, Any] | None],
        regenerated_indices: set[int],
    ) -> None:
        alternative_count = sum(1 for frame in metadata_frames if frame["status"] != "ok")
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO tasks(
                    run_id, task_id, rescue_summary, rescue_lat, rescue_lon,
                    rescue_elevation_m, observer_lat, observer_lon,
                    observer_elevation_m, terrain_version, landmark_version,
                    direction_count, alternative_count, manifest_path
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    task.task_id,
                    task.rescue_summary,
                    task.rescue_point.lat,
                    task.rescue_point.lon,
                    task.rescue_point.elevation_m,
                    task.observer.lat,
                    task.observer.lon,
                    task.observer.elevation_m,
                    task.terrain_version,
                    task.landmarks_version,
                    len(task.directions),
                    alternative_count,
                    manifest_path,
                ),
            )
            for segment in task.terrain_segments:
                self.connection.execute(
                    """
                    INSERT INTO terrain_segments(
                        run_id, task_id, segment_id, azimuth_start_deg,
                        azimuth_end_deg, pitch_min_deg, pitch_max_deg, version,
                        heights_json, aspects_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        task.task_id,
                        segment.segment_id,
                        segment.azimuth_start_deg,
                        segment.azimuth_end_deg,
                        segment.pitch_min_deg,
                        segment.pitch_max_deg,
                        segment.version,
                        _json(segment.heights_m),
                        _json(segment.slope_aspects),
                    ),
                )
            for landmark in task.landmarks:
                self.connection.execute(
                    """
                    INSERT INTO landmarks(
                        run_id, task_id, landmark_id, name, lat, lon,
                        elevation_m, visibility, version
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        task.task_id,
                        landmark.landmark_id,
                        landmark.name,
                        landmark.lat,
                        landmark.lon,
                        landmark.elevation_m,
                        landmark.visibility,
                        task.landmarks_version,
                    ),
                )
            for frame in metadata_frames:
                reported_index = int(frame["reported_index"])
                generated = 1 if reported_index in regenerated_indices else 0
                frame["regenerated"] = bool(generated)
                self.connection.execute(
                    """
                    INSERT INTO directions(
                        run_id, task_id, reported_index, direction_id, nav_index,
                        azimuth_deg, reported_azimuth_deg, pitch_deg, pitch_band,
                        captured_at, crs, width_px, height_px, horizontal_fov_deg,
                        environment_text, terrain_version, landmark_version,
                        terrain_segment_ids_json, status, reason_category,
                        reason_category_label, reason_detail, reason_refs_json,
                        findings_json, substitute_source_json, review_points_json,
                        text_entries_json, sequence_issue_json,
                        landmark_projections_json, rescue_annotation_json,
                        control_points_json, image_path, regenerated
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        run_id,
                        task.task_id,
                        reported_index,
                        frame["direction_id"],
                        frame["nav_index"],
                        frame["azimuth_deg"],
                        frame["reported_azimuth_deg"],
                        frame["pitch_deg"],
                        frame["pitch_band"],
                        frame["captured_at"],
                        frame["crs"],
                        frame["width_px"],
                        frame["height_px"],
                        frame["horizontal_fov_deg"],
                        frame["environment_text"],
                        frame["terrain_version"],
                        frame["landmark_version"],
                        _json(frame["terrain_segment_ids"]),
                        frame["status"],
                        frame["reason_category"],
                        frame["reason_category_label"],
                        frame["reason_detail"],
                        _json(frame["reason_refs"]),
                        _json(frame["audit_findings"]),
                        _json(frame["substitute_source"])
                        if frame["substitute_source"] is not None
                        else None,
                        _json(frame["review_points"]),
                        _json(frame["text_entries"]),
                        _json(frame["sequence_issue"])
                        if frame["sequence_issue"] is not None
                        else None,
                        _json(frame["landmark_projections"]),
                        _json(frame["rescue_annotation"]),
                        _json(frame["control_points"]),
                        frame["image_path"],
                        generated,
                    ),
                )
                for entry in frame["text_entries"]:
                    self.connection.execute(
                        """
                        INSERT INTO text_entries(
                            run_id, task_id, direction_id, reported_index,
                            entry_index, text, char_start, char_end, azimuth_deg,
                            terrain_segment_id, text_kind, terrain_kind,
                            is_contradiction, detail
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            task.task_id,
                            frame["direction_id"],
                            reported_index,
                            entry["entry_index"],
                            entry["text"],
                            entry["char_start"],
                            entry["char_end"],
                            entry["azimuth_deg"],
                            entry["terrain_segment_id"],
                            entry["text_kind"],
                            entry["terrain_kind"],
                            1 if entry["is_contradiction"] else 0,
                            entry["detail"],
                        ),
                    )
                if frame["status"] != "ok":
                    self.connection.execute(
                        """
                        INSERT INTO reviews(
                            run_id, task_id, reported_index, direction_id,
                            reason_category, reason_label, reason_detail,
                            involved_refs_json, substitute_source_json,
                            review_points_json
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            task.task_id,
                            reported_index,
                            frame["direction_id"],
                            frame["reason_category"],
                            frame["reason_category_label"],
                            frame["reason_detail"],
                            _json(frame["reason_refs"]),
                            _json(frame["substitute_source"])
                            if frame["substitute_source"] is not None
                            else None,
                            _json(frame["review_points"]),
                        ),
                    )
            previous_azimuth: float | None = None
            for seq, frame in enumerate(metadata_frames):
                delta = (
                    None
                    if previous_azimuth is None
                    else frame["azimuth_deg"] - previous_azimuth
                )
                self.connection.execute(
                    """
                    INSERT INTO navigation_frames(
                        run_id, task_id, seq, reported_index, direction_id,
                        azimuth_deg, reported_azimuth_deg, previous_delta_deg,
                        status, reason_category, substitute_source_json,
                        image_path
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        task.task_id,
                        seq,
                        frame["reported_index"],
                        frame["direction_id"],
                        frame["azimuth_deg"],
                        frame["reported_azimuth_deg"],
                        delta,
                        frame["status"],
                        frame["reason_category"],
                        _json(frame["substitute_source"])
                        if frame["substitute_source"] is not None
                        else None,
                        frame["image_path"],
                    ),
                )
                previous_azimuth = frame["azimuth_deg"]


def review_rows(
    db_path: str | Path,
    task_id: str | None = None,
    direction_id: str | None = None,
    run_id: str | None = None,
) -> list[dict[str, Any]]:
    connection = sqlite3.connect(Path(db_path))
    connection.row_factory = sqlite3.Row
    if run_id is None:
        latest = connection.execute(
            "SELECT run_id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        run_id = latest["run_id"] if latest else None
    clauses: list[str] = []
    parameters: list[Any] = []
    if run_id:
        clauses.append("run_id = ?")
        parameters.append(run_id)
    if task_id:
        clauses.append("task_id = ?")
        parameters.append(task_id)
    if direction_id:
        clauses.append("direction_id = ?")
        parameters.append(direction_id)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = connection.execute(
        f"""
        SELECT run_id, task_id, direction_id, reported_index, reason_category,
               reason_label, reason_detail, involved_refs_json,
               substitute_source_json, review_points_json
        FROM reviews
        {where}
        ORDER BY run_id, task_id, reported_index
        """,
        parameters,
    ).fetchall()
    connection.close()
    result: list[dict[str, Any]] = []
    for row in rows:
        item = dict(row)
        item["involved_refs"] = json.loads(item.pop("involved_refs_json"))
        substitute = item.pop("substitute_source_json")
        item["substitute_source"] = json.loads(substitute) if substitute else None
        item["review_points"] = json.loads(item.pop("review_points_json"))
        result.append(item)
    return result


def direction_record(
    db_path: str | Path,
    task_id: str,
    direction_id: str,
    run_id: str | None = None,
) -> dict[str, Any] | None:
    connection = sqlite3.connect(Path(db_path))
    connection.row_factory = sqlite3.Row
    if run_id is None:
        latest = connection.execute(
            "SELECT run_id FROM runs ORDER BY created_at DESC, rowid DESC LIMIT 1"
        ).fetchone()
        run_id = latest["run_id"] if latest else None
    if run_id:
        row = connection.execute(
            """
            SELECT * FROM directions
            WHERE run_id = ? AND task_id = ? AND direction_id = ?
            ORDER BY reported_index LIMIT 1
            """,
            (run_id, task_id, direction_id),
        ).fetchone()
    else:
        row = connection.execute(
            """
            SELECT * FROM directions
            WHERE task_id = ? AND direction_id = ?
            ORDER BY reported_index LIMIT 1
            """,
            (task_id, direction_id),
        ).fetchone()
    if row is None:
        connection.close()
        return None
    result = dict(row)
    for source, target in (
        ("terrain_segment_ids_json", "terrain_segment_ids"),
        ("reason_refs_json", "reason_refs"),
        ("findings_json", "findings"),
        ("substitute_source_json", "substitute_source"),
        ("review_points_json", "review_points"),
        ("text_entries_json", "text_entries"),
        ("sequence_issue_json", "sequence_issue"),
        ("landmark_projections_json", "landmark_projections"),
        ("rescue_annotation_json", "rescue_annotation"),
        ("control_points_json", "control_points"),
    ):
        raw = result.pop(source)
        result[target] = json.loads(raw) if raw else None
    entries = connection.execute(
        """
        SELECT * FROM text_entries
        WHERE task_id = ? AND direction_id = ?
        ORDER BY reported_index, entry_index
        """,
        (task_id, direction_id),
    ).fetchall()
    result["text_entries"] = [dict(entry) for entry in entries]
    connection.close()
    return result
