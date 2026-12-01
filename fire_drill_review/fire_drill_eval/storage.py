from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .util import ensure_dir


SCHEMA_SQL = """
PRAGMA foreign_keys = ON;
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    sample_id TEXT,
    seed INTEGER,
    sample_rate INTEGER,
    channels INTEGER,
    duration_s REAL,
    sample_config_path TEXT,
    plan_config_path TEXT,
    output_dir TEXT,
    numpy_version TEXT,
    python_version TEXT,
    created_utc TEXT,
    sample_config_sha256 TEXT,
    plan_config_sha256 TEXT,
    recording_sha256 TEXT,
    ground_truth_sha256 TEXT
);
CREATE TABLE IF NOT EXISTS truth_events (
    truth_event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    config_event_id TEXT,
    event_type TEXT,
    source_kind TEXT,
    start_s REAL,
    end_s REAL,
    start_sample INTEGER,
    end_sample INTEGER,
    duration_s REAL,
    azimuth_deg REAL,
    source_x_m REAL,
    source_y_m REAL,
    source_range_m REAL,
    snr_db REAL,
    planned_step_id TEXT,
    expected_match TEXT,
    overlaps_json TEXT,
    raw_json TEXT
);
CREATE TABLE IF NOT EXISTS detected_events (
    event_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    event_type TEXT,
    start_s REAL,
    end_s REAL,
    start_sample INTEGER,
    end_sample INTEGER,
    duration_s REAL,
    peak_band_label TEXT,
    peak_band_low_hz REAL,
    peak_band_high_hz REAL,
    peak_frequency_hz REAL,
    mean_flatness REAL,
    mean_zcr REAL,
    mean_rms_db REAL,
    peak_frame_rms_db REAL,
    peak_amplitude REAL,
    detection_confidence REAL,
    envelope_prominence_db REAL,
    strong_onset_frames INTEGER,
    evidence_json TEXT
);
CREATE TABLE IF NOT EXISTS localization (
    event_id TEXT PRIMARY KEY REFERENCES detected_events(event_id),
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    method TEXT,
    selected_method TEXT,
    selected_chunk TEXT,
    band_low_hz REAL,
    band_high_hz REAL,
    solver_azimuth_deg REAL,
    gcc_phat_azimuth_deg REAL,
    independent_azimuth_deg REAL,
    independent_source_x_m REAL,
    independent_source_y_m REAL,
    geometry_cross_check_diff_deg REAL,
    azimuth_confidence REAL,
    low_confidence INTEGER,
    tdoa_residual_rms_ms REAL,
    gcc_quality REAL,
    valid_pairs INTEGER,
    pair_count INTEGER,
    ambiguity_second_cost_ratio REAL,
    candidates_json TEXT,
    tdoa_pairs_json TEXT,
    array_heading_deg REAL,
    global_azimuth_deg REAL
);
CREATE TABLE IF NOT EXISTS plan_steps (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    step_id TEXT NOT NULL,
    ordinal INTEGER,
    name TEXT,
    required_type TEXT,
    target_time_s REAL,
    tolerance_s REAL,
    window_start_s REAL,
    window_end_s REAL,
    point_id TEXT,
    point_name TEXT,
    x_m REAL,
    y_m REAL,
    radius_m REAL,
    expected_azimuth_deg REAL,
    azimuth_tolerance_deg REAL,
    PRIMARY KEY (run_id, step_id)
);
CREATE TABLE IF NOT EXISTS step_results (
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    step_id TEXT NOT NULL,
    completion_status TEXT,
    sequence_status TEXT,
    summary_status TEXT,
    matched_event_id TEXT,
    reason_code TEXT,
    reason TEXT,
    time_offset_s REAL,
    azimuth_hit INTEGER,
    azimuth_error_deg REAL,
    order_finding_ids_json TEXT,
    result_json TEXT,
    PRIMARY KEY (run_id, step_id)
);
CREATE TABLE IF NOT EXISTS mapping_candidates (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    step_id TEXT,
    step_order INTEGER,
    required_type TEXT,
    event_id TEXT,
    event_type TEXT,
    event_start_s REAL,
    target_time_s REAL,
    tolerance_s REAL,
    window_start_s REAL,
    window_end_s REAL,
    time_offset_s REAL,
    in_window INTEGER,
    assigned_before INTEGER,
    selected INTEGER,
    match_score REAL,
    reason TEXT
);
CREATE TABLE IF NOT EXISTS findings (
    finding_id TEXT PRIMARY KEY,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    kind TEXT,
    severity TEXT,
    step_id TEXT,
    step_name TEXT,
    event_id TEXT,
    related_step_id TEXT,
    related_event_id TEXT,
    pair_relation TEXT,
    delta_s REAL,
    reason_code TEXT,
    title TEXT,
    reason TEXT,
    evidence_json TEXT
);
CREATE TABLE IF NOT EXISTS truth_matches (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL REFERENCES runs(run_id),
    truth_event_id TEXT,
    event_id TEXT,
    event_type TEXT,
    start_error_s REAL,
    temporal_iou REAL,
    time_within_tolerance INTEGER,
    truth_azimuth_deg REAL,
    estimated_azimuth_deg REAL,
    azimuth_error_deg REAL,
    azimuth_within_tolerance INTEGER
);
CREATE VIEW IF NOT EXISTS v_event_step_mapping AS
SELECT r.run_id, s.step_id, s.name AS step_name, s.required_type,
       sr.matched_event_id AS event_id, sr.summary_status,
       sr.completion_status, sr.sequence_status, sr.reason_code,
       sr.time_offset_s, sr.azimuth_hit, sr.azimuth_error_deg
FROM step_results sr
JOIN plan_steps s ON s.run_id = sr.run_id AND s.step_id = sr.step_id
JOIN runs r ON r.run_id = sr.run_id;
CREATE VIEW IF NOT EXISTS v_findings_review AS
SELECT finding_id, run_id, kind, severity, step_id, event_id,
       related_step_id, related_event_id, delta_s, reason_code,
       title, reason, evidence_json
FROM findings;
"""


def _bool(value: Any) -> int | None:
    if value is None:
        return None
    return 1 if bool(value) else 0


def persist_sqlite(db_path: str | Path, context: dict[str, Any]) -> Path:
    path = Path(db_path)
    ensure_dir(path.parent)
    if path.exists():
        path.unlink()
    connection = sqlite3.connect(str(path))
    try:
        connection.executescript(SCHEMA_SQL)
        run = context["run"]
        connection.execute(
            """INSERT INTO runs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
            (
                run["run_id"], run.get("sample_id"), run.get("seed"), run.get("sample_rate"),
                run.get("channels"), run.get("duration_s"), run.get("sample_config_path"),
                run.get("plan_config_path"), run.get("output_dir"), run.get("numpy_version"),
                run.get("python_version"), run.get("created_utc"), run.get("sample_config_sha256"),
                run.get("plan_config_sha256"), run.get("recording_sha256"),
                run.get("ground_truth_sha256"),
            ),
        )

        annotation = context["annotation"]
        overlap_by_event: dict[str, list[dict[str, Any]]] = {}
        for overlap in annotation.get("overlaps", []):
            overlap_by_event.setdefault(overlap["event_a"], []).append(overlap)
            overlap_by_event.setdefault(overlap["event_b"], []).append(overlap)
        for truth in annotation.get("events", []):
            connection.execute(
                """INSERT INTO truth_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    truth["truth_event_id"], run["run_id"], truth.get("config_event_id"),
                    truth["event_type"], truth.get("source_kind"), truth["start_s"], truth["end_s"],
                    truth["start_sample"], truth["end_sample"], truth["duration_s"],
                    truth["azimuth_deg"], truth.get("source_x_m"), truth.get("source_y_m"),
                    truth.get("source_range_m"), truth.get("snr_db"), truth.get("planned_step_id"),
                    json.dumps(truth.get("expected_match"), ensure_ascii=False),
                    json.dumps(overlap_by_event.get(truth["truth_event_id"], []), ensure_ascii=False, sort_keys=True),
                    json.dumps(truth, ensure_ascii=False, sort_keys=True),
                ),
            )

        for event in context["events"]:
            evidence = {
                key: event.get(key) for key in [
                    "score_mean", "score_peak", "detection_confidence", "review_reason",
                    "refined_from_type", "peak_band_label", "mean_centroid_hz",
                    "mean_narrow_ratio", "mean_harmonicity", "segment_rms",
                ]
            }
            connection.execute(
                """INSERT INTO detected_events VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    event["event_id"], run["run_id"], event["event_type"], event["start_s"],
                    event["end_s"], event["start_sample"], event["end_sample"], event["duration_s"],
                    event.get("peak_band_label"), event.get("peak_band_low_hz"),
                    event.get("peak_band_high_hz"), event.get("peak_frequency_hz"),
                    event.get("mean_flatness"), event.get("mean_zcr"), event.get("mean_rms_db"),
                    event.get("peak_frame_rms_db"), event.get("peak_amplitude"),
                    event.get("detection_confidence"), event.get("envelope_prominence_db"),
                    event.get("strong_onset_frames"), json.dumps(evidence, ensure_ascii=False, sort_keys=True),
                ),
            )
            loc = event.get("localization")
            if loc:
                connection.execute(
                    """INSERT INTO localization VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        event["event_id"], run["run_id"], loc.get("method"), loc.get("selected_method"),
                        loc.get("selected_chunk"), loc.get("band_low_hz"), loc.get("band_high_hz"),
                        loc.get("solver_azimuth_deg"), loc.get("gcc_phat_azimuth_deg"),
                        loc.get("independent_azimuth_deg"), loc.get("independent_source_x_m"),
                        loc.get("independent_source_y_m"), loc.get("geometry_cross_check_diff_deg"),
                        loc.get("azimuth_confidence"), _bool(loc.get("low_confidence")),
                        loc.get("tdoa_residual_rms_ms"), loc.get("gcc_quality"),
                        loc.get("valid_pairs"), loc.get("pair_count"),
                        loc.get("ambiguity_second_cost_ratio"),
                        json.dumps(loc.get("candidates", []), ensure_ascii=False, sort_keys=True),
                        json.dumps(loc.get("tdoa_pairs", []), ensure_ascii=False, sort_keys=True),
                        loc.get("array_heading_deg"), loc.get("global_azimuth_deg"),
                    ),
                )

        plan = context["plan"]
        for step in plan["steps"]:
            point = step["work_point"]
            from .geometry import expected_bearing_deg
            origin = plan.get("array_origin_m", [0.0, 0.0])
            expected_az = expected_bearing_deg(point["x_m"], point["y_m"], origin)
            connection.execute(
                """INSERT INTO plan_steps VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run["run_id"], step["step_id"], step["order"], step["name"],
                    step["required_type"], step["target_time_s"], step["tolerance_s"],
                    step["window_start_s"], step["window_end_s"], point["point_id"],
                    point["name"], point["x_m"], point["y_m"], point["radius_m"],
                    round(expected_az, 3), point["azimuth_tolerance_deg"],
                ),
            )

        matching = context["matching"]
        for result in matching["step_results"]:
            az = result.get("azimuth_check") or {}
            connection.execute(
                """INSERT INTO step_results VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run["run_id"], result["step_id"], result["completion_status"],
                    result["sequence_status"], result["summary_status"], result.get("matched_event_id"),
                    result.get("reason_code"), result["reason"], result.get("time_offset_s"),
                    _bool(az.get("azimuth_hit")), az.get("azimuth_error_to_point_deg"),
                    json.dumps(result.get("order_finding_ids", []), ensure_ascii=False),
                    json.dumps(result, ensure_ascii=False, sort_keys=True),
                ),
            )

        for row in matching["candidate_rows"]:
            connection.execute(
                """INSERT INTO mapping_candidates
                (run_id,step_id,step_order,required_type,event_id,event_type,event_start_s,
                 target_time_s,tolerance_s,window_start_s,window_end_s,time_offset_s,
                 in_window,assigned_before,selected,match_score,reason)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run["run_id"], row["step_id"], row["step_order"], row["required_type"],
                    row["event_id"], row["event_type"], row["event_start_s"], row["target_time_s"],
                    row["tolerance_s"], row["window_start_s"], row["window_end_s"],
                    row["time_offset_s"], _bool(row["in_window"]), _bool(row["assigned_before"]),
                    _bool(row["selected"]), row["match_score"], row["reason"],
                ),
            )

        for finding in context["findings"]:
            connection.execute(
                """INSERT INTO findings VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    finding["finding_id"], run["run_id"], finding["kind"], finding["severity"],
                    finding.get("step_id"), finding.get("step_name"), finding.get("event_id"),
                    finding.get("related_step_id"), finding.get("related_event_id"),
                    finding.get("pair_relation"), finding.get("delta_s"),
                    finding.get("reason_code"), finding["title"], finding["reason"],
                    json.dumps(finding.get("evidence", {}), ensure_ascii=False, sort_keys=True),
                ),
            )

        truth_check = context.get("truth_check") or {}
        for match in truth_check.get("matches", []):
            connection.execute(
                """INSERT INTO truth_matches
                (run_id,truth_event_id,event_id,event_type,start_error_s,temporal_iou,
                 time_within_tolerance,truth_azimuth_deg,estimated_azimuth_deg,
                 azimuth_error_deg,azimuth_within_tolerance)
                VALUES (?,?,?,?,?,?,?,?,?,?,?)""",
                (
                    run["run_id"], match["truth_event_id"], match["event_id"], match["event_type"],
                    match["start_error_s"], match["temporal_iou"],
                    _bool(match["time_within_tolerance"]), match["truth_azimuth_deg"],
                    match["estimated_azimuth_deg"], match["azimuth_error_deg"],
                    _bool(match["azimuth_within_tolerance"]),
                ),
            )
        connection.commit()
    finally:
        connection.close()
    return path


def sqlite_counts(db_path: str | Path) -> dict[str, int]:
    connection = sqlite3.connect(str(db_path))
    try:
        tables = [row[0] for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )]
        return {table: int(connection.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0]) for table in tables}
    finally:
        connection.close()
