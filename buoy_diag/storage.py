"""SQLite persistence and previous-run comparison."""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .utils import json_safe


SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL UNIQUE,
    buoy_id TEXT NOT NULL,
    scenario TEXT,
    seed INTEGER,
    created_at TEXT NOT NULL,
    overall_trend TEXT,
    alert_count INTEGER NOT NULL DEFAULT 0,
    dataset_path TEXT,
    result_path TEXT,
    result_json TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_batches_buoy_created ON batches(buoy_id, id);

CREATE TABLE IF NOT EXISTS poses (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    frame INTEGER NOT NULL,
    tracking_status TEXT NOT NULL,
    roll_est_deg REAL,
    pitch_est_deg REAL,
    yaw_est_deg REAL,
    roll_truth_deg REAL,
    pitch_truth_deg REAL,
    yaw_truth_deg REAL,
    trend_label TEXT,
    alert_eligible INTEGER NOT NULL DEFAULT 0,
    interpolated INTEGER NOT NULL DEFAULT 0,
    UNIQUE(batch_id, frame)
);

CREATE TABLE IF NOT EXISTS alerts (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    alert_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    frame INTEGER NOT NULL,
    channel TEXT NOT NULL,
    value_deg REAL,
    limit_deg REAL,
    attribution TEXT,
    evidence_json TEXT,
    UNIQUE(batch_id, alert_id)
);

CREATE TABLE IF NOT EXISTS trend_frames (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    frame INTEGER NOT NULL,
    label TEXT NOT NULL,
    slope_roll_deg_per_frame REAL,
    slope_pitch_deg_per_frame REAL,
    amplitude_roll_deg REAL,
    amplitude_pitch_deg REAL,
    checks_json TEXT,
    UNIQUE(batch_id, frame)
);

CREATE TABLE IF NOT EXISTS comparisons (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    previous_batch_id TEXT,
    changed_count INTEGER NOT NULL DEFAULT 0,
    details_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    UNIQUE(batch_id)
);
"""


class BatchStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.connection = sqlite3.connect(str(self.path))
        self.connection.row_factory = sqlite3.Row
        self.connection.executescript(SCHEMA)
        self.connection.commit()

    def close(self) -> None:
        self.connection.close()

    def __enter__(self) -> "BatchStore":
        return self

    def __exit__(self, *_: Any) -> None:
        self.close()

    def list_batches(self, buoy_id: str | None = None) -> list[dict[str, Any]]:
        query = "SELECT id, batch_id, buoy_id, scenario, seed, created_at, overall_trend, alert_count, dataset_path, result_path FROM batches"
        params: tuple[Any, ...] = ()
        if buoy_id:
            query += " WHERE buoy_id = ?"
            params = (buoy_id,)
        query += " ORDER BY id DESC"
        rows = self.connection.execute(query, params).fetchall()
        return [dict(row) for row in rows]

    def get_previous_batch(self, buoy_id: str, *, exclude_batch_id: str) -> dict[str, Any] | None:
        existing = self.connection.execute(
            "SELECT id FROM batches WHERE batch_id = ?",
            (exclude_batch_id,),
        ).fetchone()
        if existing is not None:
            row = self.connection.execute(
                "SELECT * FROM batches WHERE buoy_id = ? AND id < ? ORDER BY id DESC LIMIT 1",
                (buoy_id, int(existing["id"])),
            ).fetchone()
        else:
            row = self.connection.execute(
                "SELECT * FROM batches WHERE buoy_id = ? AND batch_id <> ? ORDER BY id DESC LIMIT 1",
                (buoy_id, exclude_batch_id),
            ).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["result"] = json.loads(result.pop("result_json"))
        return result

    def get_batch(self, batch_id: str) -> dict[str, Any] | None:
        row = self.connection.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
        if row is None:
            return None
        result = dict(row)
        result["result"] = json.loads(result.pop("result_json"))
        return result

    def compare(self, current: dict[str, Any], previous: dict[str, Any] | None) -> dict[str, Any]:
        if previous is None:
            return {
                "has_previous": False,
                "previous_batch_id": None,
                "current_batch_id": current["batch_id"],
                "overall_previous": None,
                "overall_current": current.get("trend_analysis", {}).get("overall", {}).get("label"),
                "trend_changed_frames": [],
                "trend_changed_count": 0,
                "summary": "该浮标尚无上轮批次，本轮作为首轮基准保存。",
            }

        previous_result = previous["result"]
        previous_labels = {
            int(item["frame"]): item
            for item in previous_result.get("trend_analysis", {}).get("frame_labels", [])
        }
        current_labels = {
            int(item["frame"]): item
            for item in current.get("trend_analysis", {}).get("frame_labels", [])
        }
        changed = []
        for frame in sorted(set(previous_labels) | set(current_labels)):
            prev = previous_labels.get(frame)
            curr = current_labels.get(frame)
            prev_label = prev.get("label") if prev else None
            curr_label = curr.get("label") if curr else None
            if prev_label == curr_label:
                continue
            prev_roll = (prev or {}).get("channels", {}).get("roll", {})
            curr_roll = (curr or {}).get("channels", {}).get("roll", {})
            prev_pitch = (prev or {}).get("channels", {}).get("pitch", {})
            curr_pitch = (curr or {}).get("channels", {}).get("pitch", {})
            explanation = (
                f"帧 {frame} 趋势由 {prev_label or '无记录'} 变为 {curr_label or '无记录'}；"
                f"上轮横摇斜率 {prev_roll.get('slope_deg_per_frame')}°/帧、"
                f"本轮 {curr_roll.get('slope_deg_per_frame')}°/帧；"
                f"上轮横摇幅度 {prev_roll.get('detrended_amplitude_deg')}°、"
                f"本轮 {curr_roll.get('detrended_amplitude_deg')}°；"
                f"纵摇斜率 {prev_pitch.get('slope_deg_per_frame')}→{curr_pitch.get('slope_deg_per_frame')}°/帧。"
            )
            changed.append(
                {
                    "frame": frame,
                    "previous_label": prev_label,
                    "current_label": curr_label,
                    "previous_window": {
                        "start": (prev or {}).get("window_start"),
                        "end": (prev or {}).get("window_end"),
                    },
                    "current_window": {
                        "start": (curr or {}).get("window_start"),
                        "end": (curr or {}).get("window_end"),
                    },
                    "previous_statistics": {"roll": prev_roll, "pitch": prev_pitch},
                    "current_statistics": {"roll": curr_roll, "pitch": curr_pitch},
                    "explanation": explanation,
                }
            )
        prev_overall = previous_result.get("trend_analysis", {}).get("overall", {}).get("label")
        curr_overall = current.get("trend_analysis", {}).get("overall", {}).get("label")
        return {
            "has_previous": True,
            "previous_batch_id": previous["batch_id"],
            "current_batch_id": current["batch_id"],
            "comparison_scope": "overall trend, per-frame trend labels, alerts and batch metadata",
            "overall_previous": prev_overall,
            "overall_current": curr_overall,
            "overall_changed": prev_overall != curr_overall,
            "batch_metadata_comparison": {
                "previous": {
                    "scenario": previous.get("scenario"),
                    "seed": previous.get("seed"),
                    "frame_count": previous_result.get("frame_count"),
                    "created_at": previous.get("created_at"),
                },
                "current": {
                    "scenario": current.get("scenario"),
                    "seed": current.get("seed"),
                    "frame_count": current.get("frame_count"),
                },
            },
            "alert_comparison": {
                "previous_count": previous.get("alert_count"),
                "current_count": len(current.get("alerts", {}).get("alerts", [])),
                "changed": previous.get("alert_count") != len(current.get("alerts", {}).get("alerts", [])),
            },
            "trend_changed_frames": changed,
            "trend_changed_count": len(changed),
            "summary": (
                f"与上轮 {previous['batch_id']} 对照：趋势判定变化 {len(changed)} 帧；"
                f"整段趋势 {prev_overall} → {curr_overall}。"
            ),
        }

    def save(self, result: dict[str, Any], *, dataset_path: str | None = None, result_path: str | None = None) -> dict[str, Any]:
        current_batch = result["batch_id"]
        buoy_id = result["buoy_id"]
        previous = self.get_previous_batch(buoy_id, exclude_batch_id=current_batch)
        comparison = self.compare(result, previous)
        result["persistence"] = comparison
        now = datetime.now(timezone.utc).isoformat()
        payload = json.dumps(json_safe(result), ensure_ascii=False, sort_keys=True)
        overall = result.get("trend_analysis", {}).get("overall", {}).get("label")
        alert_count = len(result.get("alerts", {}).get("alerts", []))
        with self.connection:
            self.connection.execute(
                """
                INSERT INTO batches(batch_id, buoy_id, scenario, seed, created_at, overall_trend, alert_count, dataset_path, result_path, result_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    buoy_id=excluded.buoy_id,
                    scenario=excluded.scenario,
                    seed=excluded.seed,
                    created_at=excluded.created_at,
                    overall_trend=excluded.overall_trend,
                    alert_count=excluded.alert_count,
                    dataset_path=excluded.dataset_path,
                    result_path=excluded.result_path,
                    result_json=excluded.result_json
                """,
                (
                    current_batch,
                    buoy_id,
                    result.get("scenario"),
                    result.get("seed"),
                    now,
                    overall,
                    alert_count,
                    dataset_path,
                    result_path,
                    payload,
                ),
            )
            poses = result.get("pose_series", [])
            trend_labels = {
                int(item["frame"]): item
                for item in result.get("trend_analysis", {}).get("frame_labels", [])
            }
            participation = {
                int(item["frame"]): item
                for item in result.get("trend_analysis", {}).get("participation", [])
            }
            self.connection.execute("DELETE FROM poses WHERE batch_id = ?", (current_batch,))
            for item in poses:
                frame = int(item["frame"])
                truth = item.get("truth_pose") or {}
                trend = trend_labels.get(frame, {})
                part = participation.get(frame, {})
                self.connection.execute(
                    """
                    INSERT INTO poses(batch_id, frame, tracking_status, roll_est_deg, pitch_est_deg, yaw_est_deg,
                        roll_truth_deg, pitch_truth_deg, yaw_truth_deg, trend_label, alert_eligible, interpolated)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        current_batch,
                        frame,
                        item.get("tracking_status"),
                        item.get("roll_deg"),
                        item.get("pitch_deg"),
                        item.get("yaw_deg"),
                        truth.get("roll_deg"),
                        truth.get("pitch_deg"),
                        truth.get("yaw_deg"),
                        trend.get("label"),
                        1 if part.get("alert_eligible") else 0,
                        1 if part.get("interpolated") else 0,
                    ),
                )
            self.connection.execute("DELETE FROM alerts WHERE batch_id = ?", (current_batch,))
            for alert in result.get("alerts", {}).get("alerts", []):
                self.connection.execute(
                    """
                    INSERT INTO alerts(alert_id, batch_id, frame, channel, value_deg, limit_deg, attribution, evidence_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alert["alert_id"],
                        current_batch,
                        alert["frame"],
                        alert["channel"],
                        alert["value_deg"],
                        alert["limit_deg"],
                        alert.get("attribution", {}).get("label"),
                        json.dumps(json_safe(alert.get("attribution", {})), ensure_ascii=False, sort_keys=True),
                    ),
                )
            self.connection.execute("DELETE FROM trend_frames WHERE batch_id = ?", (current_batch,))
            for item in result.get("trend_analysis", {}).get("frame_labels", []):
                channels = item.get("channels", {})
                roll = channels.get("roll", {})
                pitch = channels.get("pitch", {})
                self.connection.execute(
                    """
                    INSERT INTO trend_frames(batch_id, frame, label, slope_roll_deg_per_frame, slope_pitch_deg_per_frame,
                        amplitude_roll_deg, amplitude_pitch_deg, checks_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        current_batch,
                        item["frame"],
                        item["label"],
                        roll.get("slope_deg_per_frame"),
                        pitch.get("slope_deg_per_frame"),
                        roll.get("detrended_amplitude_deg"),
                        pitch.get("detrended_amplitude_deg"),
                        json.dumps(json_safe(item.get("evidence", [])), ensure_ascii=False, sort_keys=True),
                    ),
                )
            self.connection.execute(
                """
                INSERT INTO comparisons(batch_id, previous_batch_id, changed_count, details_json, created_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(batch_id) DO UPDATE SET
                    previous_batch_id=excluded.previous_batch_id,
                    changed_count=excluded.changed_count,
                    details_json=excluded.details_json,
                    created_at=excluded.created_at
                """,
                (
                    current_batch,
                    comparison.get("previous_batch_id"),
                    comparison.get("trend_changed_count", 0),
                    json.dumps(json_safe(comparison), ensure_ascii=False, sort_keys=True),
                    now,
                ),
            )
        return comparison


def default_database_path() -> Path:
    return Path("var") / "buoy_monitor.sqlite3"
