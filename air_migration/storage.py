from __future__ import annotations

import csv
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable, Sequence


def write_json(path: Path | str, payload: Any) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
    return target


def write_csv(path: Path | str, rows: Iterable[dict[str, Any]], fieldnames: Sequence[str] | None = None) -> Path:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    rows_list = list(rows)
    if fieldnames is None:
        fieldnames = []
        for row in rows_list:
            for key in row:
                if key not in fieldnames:
                    fieldnames.append(key)
    with target.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(fieldnames), extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows_list)
    return target


class ModelRegistry:
    def __init__(self, path: Path | str) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(self.path)
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS models (
                model_version TEXT PRIMARY KEY,
                station_id TEXT NOT NULL,
                model_kind TEXT NOT NULL,
                model_path TEXT NOT NULL,
                parent_version TEXT,
                protocol_version TEXT,
                feature_columns_json TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                status TEXT NOT NULL
            )
            """
        )
        self.conn.execute(
            """
            CREATE TABLE IF NOT EXISTS evaluations (
                evaluation_id INTEGER PRIMARY KEY AUTOINCREMENT,
                model_version TEXT NOT NULL,
                station_id TEXT NOT NULL,
                regime TEXT NOT NULL,
                split_name TEXT NOT NULL,
                metrics_json TEXT NOT NULL,
                confusion_json TEXT NOT NULL,
                created_at_utc TEXT NOT NULL,
                FOREIGN KEY(model_version) REFERENCES models(model_version)
            )
            """
        )
        self.conn.commit()

    def record_model(
        self,
        *,
        model_version: str,
        station_id: str,
        model_kind: str,
        model_path: str,
        feature_columns: Sequence[str],
        metrics: dict[str, Any],
        created_at_utc: str,
        status: str = "candidate",
        parent_version: str | None = None,
        protocol_version: str = "air-migration-2026-12-v1",
    ) -> None:
        self.conn.execute(
            """
            INSERT OR REPLACE INTO models
            (model_version, station_id, model_kind, model_path, parent_version, protocol_version,
             feature_columns_json, metrics_json, created_at_utc, status)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                model_version,
                station_id,
                model_kind,
                model_path,
                parent_version,
                protocol_version,
                json.dumps(list(feature_columns), ensure_ascii=False),
                json.dumps(metrics, ensure_ascii=False),
                created_at_utc,
                status,
            ),
        )
        self.conn.commit()

    def record_evaluation(
        self,
        *,
        model_version: str,
        station_id: str,
        regime: str,
        split_name: str,
        metrics: dict[str, Any],
        created_at_utc: str,
    ) -> int:
        cursor = self.conn.execute(
            """
            INSERT INTO evaluations
            (model_version, station_id, regime, split_name, metrics_json, confusion_json, created_at_utc)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                model_version,
                station_id,
                regime,
                split_name,
                json.dumps(metrics, ensure_ascii=False),
                json.dumps(metrics.get("confusion", []), ensure_ascii=False),
                created_at_utc,
            ),
        )
        self.conn.commit()
        return int(cursor.lastrowid)

    def versions_for_station(self, station_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT model_version, station_id, model_kind, model_path, parent_version, created_at_utc, status, metrics_json FROM models WHERE station_id=? ORDER BY created_at_utc",
            (station_id,),
        ).fetchall()
        return [
            {
                "model_version": row[0],
                "station_id": row[1],
                "model_kind": row[2],
                "model_path": row[3],
                "parent_version": row[4],
                "created_at_utc": row[5],
                "status": row[6],
                "metrics": json.loads(row[7]),
            }
            for row in rows
        ]

    def all_versions(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT model_version, station_id, model_kind, model_path, parent_version, created_at_utc, status, metrics_json FROM models ORDER BY station_id, created_at_utc"
        ).fetchall()
        return [
            {
                "model_version": row[0],
                "station_id": row[1],
                "model_kind": row[2],
                "model_path": row[3],
                "parent_version": row[4],
                "created_at_utc": row[5],
                "status": row[6],
                "metrics": json.loads(row[7]),
            }
            for row in rows
        ]

    def close(self) -> None:
        self.conn.close()
