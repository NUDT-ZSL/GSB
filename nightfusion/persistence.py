from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Dict

from .io_utils import save_json


def persist_run(
    output_dir: str | Path,
    summary: Dict[str, Any],
    registration: Dict[str, Any],
    region_result: Dict[str, Any],
    config: Dict[str, Any],
) -> Path:
    output_dir = Path(output_dir)
    database_path = output_dir / "nightfusion.sqlite3"
    database_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(database_path))
    try:
        connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS runs (
                run_id TEXT PRIMARY KEY,
                dataset_id TEXT NOT NULL,
                created_at TEXT NOT NULL,
                mode TEXT NOT NULL,
                input_dir TEXT NOT NULL,
                config_json TEXT NOT NULL,
                summary_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS frame_diagnostics (
                run_id TEXT NOT NULL,
                frame_id TEXT NOT NULL,
                eligible INTEGER NOT NULL,
                registration_suspicious INTEGER NOT NULL,
                inlier_count INTEGER NOT NULL,
                residual_mean REAL NOT NULL,
                residual_p95 REAL NOT NULL,
                weight_share REAL NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, frame_id)
            );
            CREATE TABLE IF NOT EXISTS region_diagnostics (
                run_id TEXT NOT NULL,
                region_id TEXT NOT NULL,
                visibility_level TEXT NOT NULL,
                conclusion TEXT NOT NULL,
                local_contrast REAL NOT NULL,
                effective_snr REAL NOT NULL,
                ghost_confidence_mean REAL NOT NULL,
                payload_json TEXT NOT NULL,
                PRIMARY KEY (run_id, region_id)
            );
            """
        )
        run_id = str(summary["run_id"])
        connection.execute(
            "INSERT OR REPLACE INTO runs VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                run_id,
                summary["dataset_id"],
                summary["created_at"],
                summary["mode"],
                summary["input_dir"],
                json.dumps(config, ensure_ascii=False),
                json.dumps(summary, ensure_ascii=False),
            ),
        )
        for frame in registration["frames"]:
            residual = frame["overlap_residual"]
            connection.execute(
                "INSERT OR REPLACE INTO frame_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    frame["frame_id"],
                    int(bool(frame.get("eligible", False))),
                    int(bool(frame.get("registration_suspicious", False))),
                    int(frame.get("inlier_count", 0)),
                    float(residual.get("mean_abs", 0.0)),
                    float(residual.get("p95", 0.0)),
                    float(frame.get("weight_share", 0.0)),
                    json.dumps(frame, ensure_ascii=False),
                ),
            )
        for region in region_result["regions"]:
            connection.execute(
                "INSERT OR REPLACE INTO region_diagnostics VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    run_id,
                    region["id"],
                    region["visibility_level"],
                    region["conclusion"],
                    float(region["local_contrast"]),
                    float(region["effective_snr"]),
                    float(region["ghost_confidence_mean"]),
                    json.dumps(region, ensure_ascii=False),
                ),
            )
        connection.commit()
    finally:
        connection.close()
    save_json(output_dir / "config_used.json", config)
    return database_path
