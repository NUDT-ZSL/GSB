from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .constants import CLASSES, SCHEMA_VERSION
from .util import BusinessError, canonical_json, ensure_dir, fingerprint, read_json, write_json


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initialize(connection: sqlite3.Connection) -> None:
    connection.executescript(
        """
        CREATE TABLE IF NOT EXISTS segment_snapshots (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            voyage TEXT NOT NULL,
            segment TEXT NOT NULL,
            params_version TEXT NOT NULL,
            review_version TEXT NOT NULL,
            snapshot_fingerprint TEXT NOT NULL,
            payload_version INTEGER NOT NULL,
            previous_snapshot_id INTEGER,
            is_current INTEGER NOT NULL DEFAULT 1,
            reuse_count INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL,
            last_reused_at TEXT
        );
        CREATE INDEX IF NOT EXISTS segment_snapshots_key
            ON segment_snapshots (voyage, segment, is_current);
        CREATE INDEX IF NOT EXISTS segment_snapshots_segment
            ON segment_snapshots (segment, voyage, id);

        CREATE TABLE IF NOT EXISTS calibration_params (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_id INTEGER NOT NULL,
            voyage TEXT NOT NULL,
            segment TEXT NOT NULL,
            params_version TEXT NOT NULL,
            class TEXT NOT NULL,
            temperature REAL NOT NULL,
            status TEXT NOT NULL,
            reason_code TEXT,
            reason TEXT,
            payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS calibration_params_key
            ON calibration_params (voyage, segment, class);

        CREATE TABLE IF NOT EXISTS location_params (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_id INTEGER NOT NULL,
            voyage TEXT NOT NULL,
            segment TEXT NOT NULL,
            params_version TEXT NOT NULL,
            class TEXT NOT NULL,
            center_dx REAL NOT NULL,
            center_dy REAL NOT NULL,
            scale_w REAL NOT NULL,
            scale_h REAL NOT NULL,
            status TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS location_params_key
            ON location_params (voyage, segment, class);

        CREATE TABLE IF NOT EXISTS review_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            snapshot_id INTEGER NOT NULL,
            voyage TEXT NOT NULL,
            segment TEXT NOT NULL,
            review_version TEXT NOT NULL,
            candidate_id TEXT NOT NULL,
            image_id TEXT NOT NULL,
            class TEXT NOT NULL,
            x1 REAL NOT NULL,
            y1 REAL NOT NULL,
            x2 REAL NOT NULL,
            y2 REAL NOT NULL,
            calibrated_confidence REAL NOT NULL,
            position_error REAL NOT NULL,
            displacement_px REAL NOT NULL,
            review_priority INTEGER NOT NULL,
            trigger_codes TEXT NOT NULL,
            payload_json TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS review_items_key
            ON review_items (voyage, segment, review_version, review_priority);
        """
    )


def _segment_review_items(
    review_payload: dict[str, Any], voyage: str, segment: str
) -> list[dict[str, Any]]:
    selected = []
    for item in review_payload.get("items", []):
        item_voyage = item.get("voyage")
        item_segment = item.get("segment")
        if item_segment == segment and (item_voyage in (None, voyage)):
            selected.append(item)
    return selected


def _snapshot_fingerprint(
    calibration: dict[str, Any],
    localization: dict[str, Any],
    review_items: list[dict[str, Any]],
    params_version: str,
    review_version: str,
) -> str:
    return fingerprint(
        {
            "params_version": params_version,
            "review_version": review_version,
            "temperature": {
                class_name: calibration.get("class_parameters", {}).get(class_name)
                for class_name in CLASSES
            },
            "localization": {
                class_name: localization.get("class_parameters", {}).get(class_name)
                for class_name in CLASSES
            },
            "review_items": [
                {
                    "candidate_id": item["candidate_id"],
                    "bbox_corrected": item["bbox_corrected"],
                    "calibrated_confidence": item["calibrated_confidence"],
                    "position_error": item["position_error"],
                    "trigger_codes": item["trigger_codes"],
                }
                for item in review_items
            ],
        }
    )


def _read_snapshot(
    connection: sqlite3.Connection, snapshot_id: int
) -> dict[str, Any]:
    row = connection.execute(
        "SELECT * FROM segment_snapshots WHERE id = ?", (snapshot_id,)
    ).fetchone()
    if row is None:
        raise BusinessError(f"数据库快照不存在: {snapshot_id}")
    calibration_rows = connection.execute(
        "SELECT class, payload_json FROM calibration_params WHERE snapshot_id = ?",
        (snapshot_id,),
    ).fetchall()
    location_rows = connection.execute(
        "SELECT class, payload_json FROM location_params WHERE snapshot_id = ?",
        (snapshot_id,),
    ).fetchall()
    review_rows = connection.execute(
        "SELECT payload_json FROM review_items WHERE snapshot_id = ? "
        "ORDER BY review_priority",
        (snapshot_id,),
    ).fetchall()
    return {
        "snapshot_id": row["id"],
        "voyage": row["voyage"],
        "segment": row["segment"],
        "params_version": row["params_version"],
        "review_version": row["review_version"],
        "payload_version": row["payload_version"],
        "previous_snapshot_id": row["previous_snapshot_id"],
        "is_current": bool(row["is_current"]),
        "reuse_count": row["reuse_count"],
        "created_at": row["created_at"],
        "last_reused_at": row["last_reused_at"],
        "calibration": {
            item["class"]: json.loads(item["payload_json"])
            for item in calibration_rows
        },
        "localization": {
            item["class"]: json.loads(item["payload_json"])
            for item in location_rows
        },
        "review_items": [json.loads(item["payload_json"]) for item in review_rows],
    }


def persist_snapshot(
    db_path: str | Path,
    voyage: str,
    segment: str,
    calibration_path: str | Path,
    localization_path: str | Path,
    review_path: str | Path,
    force_new: bool = False,
) -> dict[str, Any]:
    if not voyage or not segment:
        raise BusinessError("航次与分段编号不能为空")
    calibration = read_json(calibration_path, "温度校准参数")
    localization = read_json(localization_path, "位置回归参数")
    review_payload = read_json(review_path, "复核清单")
    review_items = _segment_review_items(review_payload, voyage, segment)
    params_version = str(localization.get("parameters_version"))
    review_version = str(review_payload.get("review_version"))
    snapshot_fingerprint = _snapshot_fingerprint(
        calibration, localization, review_items, params_version, review_version
    )
    if params_version in ("", "None") or review_version in ("", "None"):
        raise BusinessError("参数或复核清单缺少版本号")

    database = Path(db_path)
    ensure_dir(database.parent)
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        _initialize(connection)
        connection.execute("BEGIN IMMEDIATE")
        current = connection.execute(
            "SELECT * FROM segment_snapshots WHERE voyage = ? AND segment = ? "
            "AND is_current = 1 ORDER BY id DESC LIMIT 1",
            (voyage, segment),
        ).fetchone()
        if (
            current is not None
            and not force_new
            and current["snapshot_fingerprint"] == snapshot_fingerprint
        ):
            reused_at = _utc_now()
            connection.execute(
                "UPDATE segment_snapshots SET reuse_count = reuse_count + 1, "
                "last_reused_at = ? WHERE id = ?",
                (reused_at, current["id"]),
            )
            connection.commit()
            result = _read_snapshot(connection, int(current["id"]))
            result["reused"] = True
            result["reuse_reason"] = "航次/分段的参数与复核清单版本未变化"
            result["read_back"] = True
            return result

        previous_id = int(current["id"]) if current is not None else None
        previous_payload_version = (
            int(current["payload_version"]) if current is not None else 0
        )
        if current is not None:
            connection.execute(
                "UPDATE segment_snapshots SET is_current = 0 "
                "WHERE voyage = ? AND segment = ? AND is_current = 1",
                (voyage, segment),
            )
        created_at = _utc_now()
        cursor = connection.execute(
            "INSERT INTO segment_snapshots "
            "(voyage, segment, params_version, review_version, snapshot_fingerprint, "
            "payload_version, previous_snapshot_id, is_current, reuse_count, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 1, 0, ?)",
            (
                voyage,
                segment,
                params_version,
                review_version,
                snapshot_fingerprint,
                previous_payload_version + 1,
                previous_id,
                created_at,
            ),
        )
        snapshot_id = int(cursor.lastrowid)
        for class_name in CLASSES:
            class_calibration = calibration.get("class_parameters", {}).get(
                class_name, {}
            )
            connection.execute(
                "INSERT INTO calibration_params "
                "(snapshot_id, voyage, segment, params_version, class, temperature, "
                "status, reason_code, reason, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot_id,
                    voyage,
                    segment,
                    params_version,
                    class_name,
                    float(class_calibration.get("temperature", 1.0)),
                    str(class_calibration.get("status", "fallback")),
                    class_calibration.get("reason_code"),
                    class_calibration.get("reason"),
                    canonical_json(class_calibration),
                ),
            )
            class_location = localization.get("class_parameters", {}).get(
                class_name, {}
            )
            params = class_location.get("parameters", {})
            connection.execute(
                "INSERT INTO location_params "
                "(snapshot_id, voyage, segment, params_version, class, center_dx, "
                "center_dy, scale_w, scale_h, status, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot_id,
                    voyage,
                    segment,
                    params_version,
                    class_name,
                    float(params.get("center_dx", 0.0)),
                    float(params.get("center_dy", 0.0)),
                    float(params.get("scale_w", 1.0)),
                    float(params.get("scale_h", 1.0)),
                    str(class_location.get("status", "fallback")),
                    canonical_json(class_location),
                ),
            )
        for item in review_items:
            x1, y1, x2, y2 = (float(value) for value in item["bbox_corrected"])
            connection.execute(
                "INSERT INTO review_items "
                "(snapshot_id, voyage, segment, review_version, candidate_id, image_id, "
                "class, x1, y1, x2, y2, calibrated_confidence, position_error, "
                "displacement_px, review_priority, trigger_codes, payload_json) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    snapshot_id,
                    voyage,
                    segment,
                    review_version,
                    item["candidate_id"],
                    item["image_id"],
                    item["class"],
                    x1,
                    y1,
                    x2,
                    y2,
                    float(item["calibrated_confidence"]),
                    float(item["position_error"]),
                    float(item["displacement_px"]),
                    int(item["review_priority"]),
                    canonical_json(item["trigger_codes"]),
                    canonical_json(item),
                ),
            )
        connection.commit()
        result = _read_snapshot(connection, snapshot_id)
        result["reused"] = False
        result["reuse_reason"] = None
        result["read_back"] = True
        return result
    except sqlite3.Error as exc:
        connection.rollback()
        raise BusinessError(f"SQLite 持久化失败: {exc}") from exc
    finally:
        connection.close()


def persist_all_segments(
    db_path: str | Path,
    manifest_path: str | Path,
    calibration_path: str | Path,
    localization_path: str | Path,
    review_path: str | Path,
    test_image_ids: Iterable[str],
    voyage_filter: str | None = None,
    segment_filter: str | None = None,
    force_new: bool = False,
    result_path: str | Path | None = None,
) -> dict[str, Any]:
    manifest = read_json(manifest_path, "合成数据 manifest")
    records = {
        record["image_id"]: record for record in manifest.get("images", [])
    }
    test_ids = set(test_image_ids)
    keyed_segments: dict[tuple[str, str], list[str]] = {}
    for image_id in sorted(test_ids):
        record = records.get(image_id)
        if record is None:
            raise BusinessError(f"manifest 中缺少测试图像: {image_id}")
        voyage = str(record.get("voyage"))
        segment = str(record.get("segment"))
        if voyage_filter and voyage != voyage_filter:
            continue
        if segment_filter and segment != segment_filter:
            continue
        keyed_segments.setdefault((voyage, segment), []).append(image_id)
    if not keyed_segments:
        raise BusinessError("没有匹配航次/分段筛选条件的测试图像")
    results = []
    for (voyage, segment), image_ids in sorted(keyed_segments.items()):
        result = persist_snapshot(
            db_path,
            voyage,
            segment,
            calibration_path,
            localization_path,
            review_path,
            force_new=force_new,
        )
        result["test_image_ids"] = image_ids
        results.append(result)
    payload = {
        "schema_version": SCHEMA_VERSION,
        "artifact": "sqlite_persistence_result",
        "created_at": _utc_now(),
        "database": str(Path(db_path).resolve()),
        "snapshot_count": len(results),
        "reused_count": sum(1 for result in results if result["reused"]),
        "new_count": sum(1 for result in results if not result["reused"]),
        "snapshots": results,
    }
    if result_path is not None:
        write_json(result_path, payload)
    return payload


def history(
    db_path: str | Path,
    voyage: str | None = None,
    segment: str | None = None,
) -> dict[str, Any]:
    database = Path(db_path)
    if not database.is_file():
        raise BusinessError(f"数据库不存在: {database}")
    connection = sqlite3.connect(database)
    connection.row_factory = sqlite3.Row
    try:
        _initialize(connection)
        clauses = []
        parameters: list[Any] = []
        if voyage is not None:
            clauses.append("voyage = ?")
            parameters.append(voyage)
        if segment is not None:
            clauses.append("segment = ?")
            parameters.append(segment)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        rows = connection.execute(
            "SELECT id, voyage, segment, params_version, review_version, "
            "payload_version, previous_snapshot_id, is_current, reuse_count, "
            "created_at, last_reused_at FROM segment_snapshots "
            f"{where} ORDER BY segment, voyage, payload_version",
            parameters,
        ).fetchall()
        return {
            "schema_version": SCHEMA_VERSION,
            "artifact": "segment_parameter_history",
            "database": str(database.resolve()),
            "snapshot_count": len(rows),
            "snapshots": [dict(row) for row in rows],
        }
    finally:
        connection.close()
