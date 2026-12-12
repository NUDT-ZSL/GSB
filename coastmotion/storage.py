from __future__ import annotations

import json
import os
import re
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any, Iterable


def utc_now() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def new_run_id() -> str:
    return time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + uuid.uuid4().hex[:8]


def safe_name(value: object) -> str:
    text = str(value).strip() or "unknown"
    text = re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "_", text)
    return text[:96]


def json_text(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), sort_keys=True)


_SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    input_path TEXT NOT NULL,
    output_root TEXT NOT NULL,
    sequence_count INTEGER NOT NULL,
    frame_count INTEGER NOT NULL,
    elapsed_sec REAL NOT NULL,
    peak_rss_mib REAL NOT NULL,
    status TEXT NOT NULL,
    metadata_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sequences (
    run_id TEXT NOT NULL,
    sequence_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    year TEXT NOT NULL,
    source_image TEXT NOT NULL,
    output_dir TEXT NOT NULL,
    manifest_path TEXT NOT NULL,
    frame_count INTEGER NOT NULL,
    fps REAL NOT NULL,
    cumulative_pan_px REAL NOT NULL,
    requested_pan_px REAL NOT NULL,
    pitch_sign INTEGER NOT NULL,
    pitch_start_deg REAL NOT NULL,
    pitch_end_deg REAL NOT NULL,
    status TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    provenance_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sequence_id)
);
CREATE TABLE IF NOT EXISTS frames (
    run_id TEXT NOT NULL,
    sequence_id TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    image_path TEXT NOT NULL,
    crop_x INTEGER NOT NULL,
    crop_y INTEGER NOT NULL,
    cumulative_translation_px REAL NOT NULL,
    yaw_deg REAL NOT NULL,
    pitch_deg REAL NOT NULL,
    source_bbox_json TEXT NOT NULL,
    extension_regions_json TEXT NOT NULL,
    seams_json TEXT NOT NULL,
    shoreline_json TEXT NOT NULL,
    class_zones_json TEXT NOT NULL,
    adjacent_shift_median_px REAL NOT NULL,
    adjacent_shift_max_px REAL NOT NULL,
    sea_preserved_ratio REAL NOT NULL,
    class_swap_count INTEGER NOT NULL,
    max_seam_brightness_delta REAL NOT NULL,
    max_seam_shoreline_offset REAL NOT NULL,
    status TEXT NOT NULL,
    reasons_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sequence_id, frame_index)
);
CREATE TABLE IF NOT EXISTS low_confidence (
    run_id TEXT NOT NULL,
    sequence_id TEXT NOT NULL,
    segment_id TEXT NOT NULL,
    year TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    reason_key TEXT NOT NULL,
    reason_zh TEXT NOT NULL,
    detail TEXT NOT NULL,
    metrics_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sequence_id, frame_index, reason_key)
);
CREATE INDEX IF NOT EXISTS idx_sequences_segment_year
    ON sequences (segment_id, year, run_id);
CREATE INDEX IF NOT EXISTS idx_frames_lookup
    ON frames (run_id, sequence_id, frame_index);
CREATE INDEX IF NOT EXISTS idx_low_confidence_lookup
    ON low_confidence (run_id, sequence_id, frame_index);
"""


def open_database(path: str | Path) -> sqlite3.Connection:
    database_path = Path(path)
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(database_path)
    connection.executescript(_SCHEMA)
    connection.commit()
    return connection


def insert_batch(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    created_at: str,
    input_path: str,
    output_root: str,
    sequence_count: int,
    frame_count: int,
    elapsed_sec: float,
    peak_rss_mib: float,
    status: str,
    metadata: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO batches
        (run_id, created_at, input_path, output_root, sequence_count, frame_count,
         elapsed_sec, peak_rss_mib, status, metadata_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            created_at,
            input_path,
            output_root,
            sequence_count,
            frame_count,
            elapsed_sec,
            peak_rss_mib,
            status,
            json_text(metadata),
        ),
    )


def insert_sequence(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    sequence_id: str,
    segment_id: str,
    year: str,
    source_image: str,
    output_dir: str,
    manifest_path: str,
    frame_count: int,
    fps: float,
    cumulative_pan_px: float,
    requested_pan_px: float,
    pitch_sign: int,
    pitch_start_deg: float,
    pitch_end_deg: float,
    status: str,
    metrics: dict[str, Any],
    provenance: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO sequences
        (run_id, sequence_id, segment_id, year, source_image, output_dir, manifest_path,
         frame_count, fps, cumulative_pan_px, requested_pan_px, pitch_sign,
         pitch_start_deg, pitch_end_deg, status, metrics_json, provenance_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            sequence_id,
            segment_id,
            str(year),
            source_image,
            output_dir,
            manifest_path,
            frame_count,
            fps,
            cumulative_pan_px,
            requested_pan_px,
            pitch_sign,
            pitch_start_deg,
            pitch_end_deg,
            status,
            json_text(metrics),
            json_text(provenance),
        ),
    )


def insert_frame(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    sequence_id: str,
    record: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO frames
        (run_id, sequence_id, frame_index, image_path, crop_x, crop_y,
         cumulative_translation_px, yaw_deg, pitch_deg, source_bbox_json,
         extension_regions_json, seams_json, shoreline_json, class_zones_json,
         adjacent_shift_median_px, adjacent_shift_max_px, sea_preserved_ratio,
         class_swap_count, max_seam_brightness_delta, max_seam_shoreline_offset,
         status, reasons_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            sequence_id,
            int(record["frame_index"]),
            str(record["image_path"]),
            int(record["crop_origin_px"][0]),
            int(record["crop_origin_px"][1]),
            float(record["cumulative_translation_px"]),
            float(record["yaw_deg"]),
            float(record["pitch_deg"]),
            json_text(record["source_bbox_px"]),
            json_text(record["extension_regions"]),
            json_text(record["seams"]),
            json_text(record["shoreline_points_px"]),
            json_text(record["class_zones"]),
            float(record["adjacent_shift_median_px"]),
            float(record["adjacent_shift_max_px"]),
            float(record["sea_preserved_ratio"]),
            int(record["class_swap_sample_count"]),
            float(record["max_seam_brightness_delta"]),
            float(record["max_seam_shoreline_offset"]),
            str(record["status"]),
            json_text(record["reasons"]),
        ),
    )


def insert_low_confidence(
    connection: sqlite3.Connection,
    *,
    run_id: str,
    sequence_id: str,
    segment_id: str,
    year: str,
    frame_index: int,
    reason_key: str,
    reason_zh: str,
    detail: str,
    metrics: dict[str, Any],
) -> None:
    connection.execute(
        """
        INSERT OR REPLACE INTO low_confidence
        (run_id, sequence_id, segment_id, year, frame_index, reason_key,
         reason_zh, detail, metrics_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_id,
            sequence_id,
            segment_id,
            str(year),
            int(frame_index),
            reason_key,
            reason_zh,
            detail,
            json_text(metrics),
        ),
    )


def _atomic_write(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with temporary.open("w", encoding="utf-8") as handle:
        json.dump(payload, handle, ensure_ascii=False, indent=2, sort_keys=True)
        handle.write("\n")
    os.replace(temporary, path)


def update_catalog(
    output_root: str | Path,
    *,
    run_id: str,
    created_at: str,
    sequence_entries: Iterable[dict[str, Any]],
) -> dict[str, Any]:
    root = Path(output_root)
    root.mkdir(parents=True, exist_ok=True)
    catalog_path = root / "catalog.json"
    catalog: dict[str, Any] = {"schema_version": "coastmotion-catalog/1.0", "segments": {}}
    if catalog_path.exists():
        try:
            with catalog_path.open("r", encoding="utf-8") as handle:
                loaded = json.load(handle)
            if isinstance(loaded, dict) and isinstance(loaded.get("segments"), dict):
                catalog = loaded
        except (json.JSONDecodeError, OSError):
            pass
    for entry in sequence_entries:
        segment = str(entry["segment_id"])
        year = str(entry["year"])
        segment_entry = catalog["segments"].setdefault(segment, {"segment_id": segment, "years": {}})
        year_entry = segment_entry["years"].setdefault(year, {"year": year, "runs": []})
        runs = [
            item
            for item in year_entry["runs"]
            if not (item.get("run_id") == run_id and item.get("sequence_id") == entry["sequence_id"])
        ]
        runs.append(dict(entry))
        runs.sort(key=lambda item: (item.get("created_at", ""), item.get("run_id", "")))
        year_entry["runs"] = runs
        year_entry["latest"] = runs[-1]
    _atomic_write(catalog_path, catalog)

    # A small per-segment/year index keeps trend review local and readable.
    for segment, segment_entry in catalog["segments"].items():
        for year, year_entry in segment_entry["years"].items():
            path = root / "segments" / safe_name(segment) / safe_name(year) / "index.json"
            _atomic_write(
                path,
                {
                    "segment_id": segment,
                    "year": year,
                    "runs": year_entry["runs"],
                    "latest": year_entry.get("latest"),
                },
            )
    return catalog


def frame_lookup(
    database: str | Path,
    *,
    segment_id: str,
    year: str | int,
    frame_index: int,
    run_id: str | None = None,
    sequence_id: str | None = None,
) -> dict[str, Any] | None:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    try:
        params: list[Any] = [str(segment_id), str(year), int(frame_index)]
        query = """
            SELECT f.*, s.segment_id, s.year, s.source_image, s.provenance_json,
                   s.frame_count, s.fps, s.metrics_json
            FROM frames f JOIN sequences s
              ON f.run_id = s.run_id AND f.sequence_id = s.sequence_id
            WHERE s.segment_id = ? AND s.year = ? AND f.frame_index = ?
        """
        if run_id:
            query += " AND f.run_id = ?"
            params.append(run_id)
        if sequence_id:
            query += " AND f.sequence_id = ?"
            params.append(sequence_id)
        query += " ORDER BY s.rowid DESC LIMIT 1"
        row = connection.execute(query, params).fetchone()
        if row is None:
            return None
        result = dict(row)
        for key in (
            "source_bbox_json",
            "extension_regions_json",
            "seams_json",
            "shoreline_json",
            "class_zones_json",
            "reasons_json",
            "provenance_json",
            "metrics_json",
        ):
            if key in result:
                try:
                    result[key.removesuffix("_json")] = json.loads(result.pop(key))
                except json.JSONDecodeError:
                    result[key.removesuffix("_json")] = None
        return result
    finally:
        connection.close()


def compare_segment(database: str | Path, segment_id: str) -> dict[str, Any]:
    connection = sqlite3.connect(str(database))
    connection.row_factory = sqlite3.Row
    try:
        rows = connection.execute(
            """
            SELECT run_id, sequence_id, segment_id, year, frame_count, fps,
                   cumulative_pan_px, requested_pan_px, pitch_sign,
                   pitch_start_deg, pitch_end_deg, status, metrics_json,
                   provenance_json, output_dir, manifest_path
            FROM sequences
            WHERE segment_id = ?
            ORDER BY CAST(year AS INTEGER), run_id, sequence_id
            """,
            (str(segment_id),),
        ).fetchall()
        years: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            record = dict(row)
            try:
                record["metrics"] = json.loads(record.pop("metrics_json"))
            except json.JSONDecodeError:
                record["metrics"] = None
            try:
                record["provenance"] = json.loads(record.pop("provenance_json"))
            except json.JSONDecodeError:
                record["provenance"] = None
            years.setdefault(str(record["year"]), []).append(record)
        trend: list[dict[str, Any]] = []
        for year in sorted(years, key=lambda value: (not value.isdigit(), int(value) if value.isdigit() else value)):
            for record in years[year]:
                metrics = record.get("metrics") or {}
                trend.append(
                    {
                        "year": year,
                        "sequence_id": record["sequence_id"],
                        "cumulative_pan_px": record["cumulative_pan_px"],
                        "pitch_sign": record["pitch_sign"],
                        "shoreline_reference": metrics.get("shoreline_reference"),
                        "extension_bbox_px": metrics.get("extension_bbox_px"),
                        "status": record["status"],
                    }
                )
        return {
            "segment_id": segment_id,
            "years": years,
            "year_count": len(years),
            "trend": trend,
        }
    finally:
        connection.close()
