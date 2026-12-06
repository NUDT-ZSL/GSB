"""SQLite 持久化：掩码摘要、逐峰参数、事件区间、重测建议与运行配置版本。"""

from __future__ import annotations

import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

SCHEMA = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    batch_dir TEXT,
    config_version TEXT,
    pipeline_config_sha256 TEXT,
    batch_config_sha256 TEXT,
    tool_version TEXT,
    run_timestamp_utc TEXT NOT NULL,
    input_sample_rates TEXT,
    status TEXT,
    notes TEXT
);
CREATE TABLE IF NOT EXISTS mask_summary (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    batch_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    n_frames INTEGER,
    n_freq_bins INTEGER,
    noise_rank INTEGER,
    signal_rank INTEGER,
    interference_energy_ratio REAL,
    mask_mean REAL,
    reconstruction_error REAL,
    nmf_iterations INTEGER,
    mask_npz_path TEXT,
    features_csv_path TEXT
);
CREATE TABLE IF NOT EXISTS peaks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    batch_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    stage TEXT NOT NULL,
    peak_index INTEGER,
    time_s REAL,
    height REAL,
    amplitude_above_baseline REAL,
    width_valley_s REAL,
    width_fwhm_s REAL,
    left_valley_s REAL,
    right_valley_s REAL,
    valley_depth REAL,
    valley_depth_ratio REAL,
    resolution_prev REAL,
    prominence REAL,
    confidence REAL
);
CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    batch_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    event_index INTEGER,
    start_frame INTEGER,
    end_frame INTEGER,
    start_s REAL,
    end_s REAL,
    duration_s REAL,
    trigger_type TEXT,
    energy_peak REAL,
    flatness_peak REAL,
    candidate_frames INTEGER
);
CREATE TABLE IF NOT EXISTS retest_suggestions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    batch_id TEXT NOT NULL,
    channel TEXT NOT NULL,
    needs_retest INTEGER NOT NULL,
    reason_codes TEXT,
    reason_details TEXT,
    snr_pre_db REAL,
    snr_post_db REAL,
    snr_gain_db REAL,
    peak_pos_drift_max_s REAL,
    peak_height_drift_max REAL,
    n_peaks_pre INTEGER,
    n_peaks_post INTEGER,
    unmatched_pre INTEGER,
    unmatched_post INTEGER,
    interference_ratio REAL,
    created_at_utc TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_peaks_batch ON peaks(batch_id, run_id);
CREATE INDEX IF NOT EXISTS idx_events_batch ON events(batch_id, run_id);
CREATE INDEX IF NOT EXISTS idx_retest_batch ON retest_suggestions(batch_id, run_id);
CREATE INDEX IF NOT EXISTS idx_mask_batch ON mask_summary(batch_id, run_id);
"""


def now_utc_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%fZ")


def connect_db(db_path: str | Path) -> sqlite3.Connection:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def record_run(
    db_path: str | Path,
    *,
    batch_id: str,
    batch_dir: str | Path,
    config_version: str,
    tool_version: str,
    pipeline_sha: str | None,
    batch_sha: str | None,
    input_sample_rates: dict[str, Any],
    mask_summaries: list[dict[str, Any]],
    pre_peaks: dict[str, list[dict[str, Any]]],
    post_peaks: dict[str, list[dict[str, Any]]],
    events: dict[str, list[dict[str, Any]]],
    qualities: dict[str, dict[str, Any]],
    status: str = "completed",
    notes: str = "",
) -> str:
    """写入一次完整运行的全部结果，返回 run_id。"""

    run_id = f"RUN-{batch_id}-{datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S')}-{uuid.uuid4().hex[:8]}"
    timestamp = now_utc_iso()
    conn = connect_db(db_path)
    try:
        conn.execute(
            "INSERT INTO runs(run_id, batch_id, batch_dir, config_version, "
            "pipeline_config_sha256, batch_config_sha256, tool_version, "
            "run_timestamp_utc, input_sample_rates, status, notes) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (run_id, batch_id, str(batch_dir), config_version, pipeline_sha, batch_sha,
             tool_version, timestamp, json.dumps(input_sample_rates, ensure_ascii=False),
             status, notes),
        )
        for summary in mask_summaries:
            conn.execute(
                "INSERT INTO mask_summary(run_id, batch_id, channel, n_frames, n_freq_bins, "
                "noise_rank, signal_rank, interference_energy_ratio, mask_mean, "
                "reconstruction_error, nmf_iterations, mask_npz_path, features_csv_path) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, batch_id, summary["channel"], summary["n_frames"],
                 summary["n_freq_bins"], summary["noise_rank"], summary["signal_rank"],
                 summary["interference_energy_ratio"], summary["mask_mean"],
                 summary["reconstruction_error"], summary["nmf_iterations"],
                 summary.get("mask_npz_path", ""), summary.get("features_csv_path", "")),
            )

        def insert_peaks(stage: str, records: dict[str, list[dict[str, Any]]]) -> None:
            for channel, peaks in records.items():
                for peak in peaks:
                    conn.execute(
                        "INSERT INTO peaks(run_id, batch_id, channel, stage, peak_index, "
                        "time_s, height, amplitude_above_baseline, width_valley_s, width_fwhm_s, "
                        "left_valley_s, right_valley_s, valley_depth, valley_depth_ratio, "
                        "resolution_prev, prominence, confidence) "
                        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                        (run_id, batch_id, channel, stage, peak.get("peak_index"),
                         peak.get("time_s"), peak.get("height"),
                         peak.get("amplitude_above_baseline"), peak.get("width_valley_s"),
                         peak.get("width_fwhm_s"), peak.get("left_valley_s"),
                         peak.get("right_valley_s"), peak.get("valley_depth"),
                         peak.get("valley_depth_ratio"), peak.get("resolution_prev"),
                         peak.get("prominence"), peak.get("confidence")),
                    )

        insert_peaks("pre", pre_peaks)
        insert_peaks("post", post_peaks)

        for channel, channel_events in events.items():
            for event in channel_events:
                conn.execute(
                    "INSERT INTO events(run_id, batch_id, channel, event_index, start_frame, "
                    "end_frame, start_s, end_s, duration_s, trigger_type, energy_peak, "
                    "flatness_peak, candidate_frames) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                    (run_id, batch_id, channel, event.get("event_index"),
                     event.get("start_frame"), event.get("end_frame"),
                     event.get("start_s"), event.get("end_s"), event.get("duration_s"),
                     event.get("trigger_type"), event.get("energy_peak"),
                     event.get("flatness_peak"), event.get("candidate_frames")),
                )

        for channel, quality in qualities.items():
            conn.execute(
                "INSERT INTO retest_suggestions(run_id, batch_id, channel, needs_retest, "
                "reason_codes, reason_details, snr_pre_db, snr_post_db, snr_gain_db, "
                "peak_pos_drift_max_s, peak_height_drift_max, n_peaks_pre, n_peaks_post, "
                "unmatched_pre, unmatched_post, interference_ratio, created_at_utc) "
                "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (run_id, batch_id, channel, 1 if quality["needs_retest"] else 0,
                 quality["reason_codes"], quality["reason_details"],
                 quality["snr_pre_db"], quality["snr_post_db"], quality["snr_gain_db"],
                 quality["max_pos_drift_s"], quality["max_height_drift_ratio"],
                 quality["n_peaks_pre"], quality["n_peaks_post"],
                 quality["unmatched_pre"], quality["unmatched_post"],
                 quality["interference_ratio"], now_utc_iso()),
            )
        conn.commit()
        return run_id
    finally:
        conn.close()


def latest_run_id(conn: sqlite3.Connection, batch_id: str) -> str | None:
    row = conn.execute(
        "SELECT run_id FROM runs WHERE batch_id=? ORDER BY run_timestamp_utc DESC, rowid DESC LIMIT 1",
        (batch_id,),
    ).fetchone()
    return row["run_id"] if row else None


def query_batch(db_path: str | Path, batch_id: str, *, all_runs: bool = False) -> dict[str, Any]:
    """按批次号回看最近一次（或全部）运行的读数与重测理由。"""

    conn = connect_db(db_path)
    try:
        runs = conn.execute(
            "SELECT * FROM runs WHERE batch_id=? ORDER BY run_timestamp_utc DESC",
            (batch_id,),
        ).fetchall()
        if not runs:
            return {"batch_id": batch_id, "runs": []}
        selected_runs = [dict(r) for r in runs] if all_runs else [dict(runs[0])]
        result: dict[str, Any] = {"batch_id": batch_id, "runs": []}
        for run in selected_runs:
            run_id = run["run_id"]
            run["mask_summary"] = [dict(r) for r in conn.execute(
                "SELECT * FROM mask_summary WHERE run_id=? ORDER BY channel", (run_id,))]
            run["peaks_post"] = [dict(r) for r in conn.execute(
                "SELECT * FROM peaks WHERE run_id=? AND stage='post' ORDER BY channel, peak_index",
                (run_id,))]
            run["peaks_pre"] = [dict(r) for r in conn.execute(
                "SELECT * FROM peaks WHERE run_id=? AND stage='pre' ORDER BY channel, peak_index",
                (run_id,))]
            run["events"] = [dict(r) for r in conn.execute(
                "SELECT * FROM events WHERE run_id=? ORDER BY channel, event_index", (run_id,))]
            run["retest"] = [dict(r) for r in conn.execute(
                "SELECT * FROM retest_suggestions WHERE run_id=? ORDER BY channel", (run_id,))]
            result["runs"].append(run)
        return result
    finally:
        conn.close()


def list_batches(db_path: str | Path) -> list[dict[str, Any]]:
    conn = connect_db(db_path)
    try:
        rows = conn.execute(
            "SELECT runs.batch_id AS batch_id, COUNT(DISTINCT runs.run_id) AS run_count, "
            "MAX(runs.run_timestamp_utc) AS last_run, "
            "SUM(CASE WHEN needs_retest=1 THEN 1 ELSE 0 END) AS retest_channels "
            "FROM runs JOIN retest_suggestions USING(run_id) "
            "GROUP BY runs.batch_id ORDER BY last_run DESC"
        ).fetchall()
        return [dict(row) for row in rows]
    finally:
        conn.close()
