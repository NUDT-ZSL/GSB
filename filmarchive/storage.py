"""本地 SQLite 持久化与按底片/用途回查（含阈值版本标记）。"""

import json
import sqlite3
from pathlib import Path

from . import config as C

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    threshold_version TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS threshold_snapshots (
    run_id TEXT NOT NULL,
    version TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, version)
);
CREATE TABLE IF NOT EXISTS comparison (
    run_id TEXT NOT NULL,
    sample TEXT NOT NULL,
    combo_id TEXT NOT NULL,
    label TEXT NOT NULL,
    format TEXT NOT NULL,
    quality INTEGER NOT NULL,
    lossless INTEGER NOT NULL,
    payload_bytes INTEGER NOT NULL,
    global_psnr REAL NOT NULL,
    global_ssim REAL NOT NULL,
    mae REAL NOT NULL,
    rmse REAL NOT NULL,
    metrics_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sample, combo_id)
);
CREATE TABLE IF NOT EXISTS artifacts (
    run_id TEXT NOT NULL,
    sample TEXT NOT NULL,
    combo_id TEXT NOT NULL,
    y INTEGER NOT NULL,
    x INTEGER NOT NULL,
    zone INTEGER NOT NULL,
    zone_name TEXT NOT NULL,
    artifact_type TEXT NOT NULL,
    reason TEXT NOT NULL,
    strength REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS verdicts (
    run_id TEXT NOT NULL,
    sample TEXT NOT NULL,
    combo_id TEXT NOT NULL,
    purpose TEXT NOT NULL,
    threshold_version TEXT NOT NULL,
    passed INTEGER NOT NULL,
    rank TEXT NOT NULL,
    reject_reason TEXT,
    fallback_json TEXT NOT NULL,
    triggers_json TEXT NOT NULL,
    PRIMARY KEY (run_id, sample, combo_id, purpose)
);
"""


def connect(db_path):
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(db_path))
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def snapshot_thresholds(threshold_config):
    payload = {"version": threshold_config.version, "purposes": {}}
    for purpose, cfg in threshold_config.purposes.items():
        payload["purposes"][purpose] = {
            C.ZONE_NAMES[zone]: {
                "min_block_psnr": rule.min_block_psnr,
                "min_block_ssim": rule.min_block_ssim,
            }
            for zone, rule in cfg.rules.items()
        }
    return json.dumps(payload, ensure_ascii=False, sort_keys=True)


def persist_run(
    connection,
    run_id,
    created_at,
    threshold_config,
    comparison_rows,
    artifact_rows,
    verdict_rows,
):
    """在单事务内写入整次运行，失败回滚，杜绝部分写入。"""
    snapshot = snapshot_thresholds(threshold_config)
    try:
        with connection:
            connection.execute(
                "INSERT OR REPLACE INTO runs VALUES (?, ?, ?)",
                (run_id, created_at, threshold_config.version),
            )
            connection.execute(
                "INSERT OR REPLACE INTO threshold_snapshots VALUES (?, ?, ?)",
                (run_id, threshold_config.version, snapshot),
            )
            connection.executemany(
                """INSERT OR REPLACE INTO comparison
                   (run_id, sample, combo_id, label, format, quality, lossless,
                    payload_bytes, global_psnr, global_ssim, mae, rmse, metrics_json)
                   VALUES (:run_id, :sample, :combo_id, :label, :format, :quality,
                    :lossless, :payload_bytes, :global_psnr, :global_ssim, :mae,
                    :rmse, :metrics_json)""",
                comparison_rows,
            )
            connection.executemany(
                """INSERT OR REPLACE INTO artifacts
                   (run_id, sample, combo_id, y, x, zone, zone_name,
                    artifact_type, reason, strength)
                   VALUES (:run_id, :sample, :combo_id, :y, :x, :zone,
                    :zone_name, :artifact_type, :reason, :strength)""",
                artifact_rows,
            )
            connection.executemany(
                """INSERT OR REPLACE INTO verdicts
                   (run_id, sample, combo_id, purpose, threshold_version, passed,
                    rank, reject_reason, fallback_json, triggers_json)
                   VALUES (:run_id, :sample, :combo_id, :purpose,
                    :threshold_version, :passed, :rank, :reject_reason,
                    :fallback_json, :triggers_json)""",
                verdict_rows,
            )
    except Exception:
        connection.rollback()
        raise


def review(connection, sample=None, purpose=None, current_version=None):
    """按底片/用途回查；current_version 与结论版本不同时显式标记 stale。"""
    sql = "SELECT * FROM verdicts WHERE 1=1"
    params = []
    if sample is not None:
        sql += " AND sample = ?"
        params.append(sample)
    if purpose is not None:
        sql += " AND purpose = ?"
        params.append(purpose)
    sql += " ORDER BY sample, purpose, combo_id"
    rows = [dict(row) for row in connection.execute(sql, params).fetchall()]
    for row in rows:
        row["stale_threshold"] = (
            current_version is not None and row["threshold_version"] != current_version
        )
        row["fallback"] = json.loads(row.pop("fallback_json"))
        row["triggers"] = json.loads(row.pop("triggers_json"))
    return rows


def fetch_comparison(connection, run_id, sample=None):
    sql = "SELECT * FROM comparison WHERE run_id = ?"
    params = [run_id]
    if sample is not None:
        sql += " AND sample = ?"
        params.append(sample)
    sql += " ORDER BY sample, combo_id"
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def fetch_artifacts(connection, run_id, sample=None, artifact_type=None):
    sql = "SELECT * FROM artifacts WHERE run_id = ?"
    params = [run_id]
    if sample is not None:
        sql += " AND sample = ?"
        params.append(sample)
    if artifact_type is not None:
        sql += " AND artifact_type = ?"
        params.append(artifact_type)
    sql += " ORDER BY sample, combo_id, artifact_type, y, x"
    return [dict(row) for row in connection.execute(sql, params).fetchall()]


def latest_run_id(connection):
    row = connection.execute(
        "SELECT run_id FROM runs ORDER BY created_at DESC, run_id DESC LIMIT 1"
    ).fetchone()
    return None if row is None else row["run_id"]
