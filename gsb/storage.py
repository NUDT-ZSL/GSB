import json
import sqlite3
from pathlib import Path

from .utils import canonical_json


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    case_id TEXT NOT NULL,
    template_id TEXT NOT NULL,
    algorithm_version TEXT NOT NULL,
    input_path TEXT NOT NULL,
    frame_count INTEGER NOT NULL,
    fps REAL NOT NULL,
    summary_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS stages (
    run_id TEXT NOT NULL,
    stage_index INTEGER NOT NULL,
    aligned_step_no INTEGER,
    start_frame INTEGER NOT NULL,
    end_frame INTEGER NOT NULL,
    start_time_sec REAL NOT NULL,
    end_time_sec REAL NOT NULL,
    dominant_tool TEXT,
    tool_visible_ratio_mean REAL,
    feature_summary_json TEXT NOT NULL,
    alignment_json TEXT,
    PRIMARY KEY (run_id, stage_index)
);
CREATE TABLE IF NOT EXISTS alignment_pairs (
    run_id TEXT NOT NULL,
    path_position INTEGER NOT NULL,
    stage_index INTEGER NOT NULL,
    step_no INTEGER NOT NULL,
    start_time_sec REAL NOT NULL,
    end_time_sec REAL NOT NULL,
    match_cost REAL NOT NULL,
    cumulative_cost REAL NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, path_position)
);
CREATE TABLE IF NOT EXISTS findings (
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    finding_id TEXT NOT NULL,
    status TEXT NOT NULL,
    confidence REAL NOT NULL,
    primary_step_no INTEGER,
    secondary_step_no INTEGER,
    start_time_sec REAL,
    end_time_sec REAL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, kind, finding_id)
);
CREATE TABLE IF NOT EXISTS finding_links (
    run_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    finding_id TEXT NOT NULL,
    step_no INTEGER,
    stage_index INTEGER,
    frame_index INTEGER,
    PRIMARY KEY (run_id, kind, finding_id, step_no, stage_index, frame_index)
);
CREATE TABLE IF NOT EXISTS frame_evidence (
    run_id TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    time_sec REAL NOT NULL,
    dominant_tool TEXT,
    tool_visible_ratio REAL,
    interactions_json TEXT NOT NULL,
    PRIMARY KEY (run_id, frame_index)
);
CREATE TABLE IF NOT EXISTS review_clips (
    run_id TEXT NOT NULL,
    clip_id TEXT NOT NULL,
    start_frame INTEGER NOT NULL,
    end_frame INTEGER NOT NULL,
    start_time_sec REAL NOT NULL,
    end_time_sec REAL NOT NULL,
    reason TEXT NOT NULL,
    severity REAL NOT NULL,
    steps_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, clip_id)
);
CREATE INDEX IF NOT EXISTS idx_stages_step ON stages(run_id, aligned_step_no);
CREATE INDEX IF NOT EXISTS idx_alignment_step ON alignment_pairs(run_id, step_no);
CREATE INDEX IF NOT EXISTS idx_findings_step ON findings(run_id, primary_step_no);
CREATE INDEX IF NOT EXISTS idx_links_step ON finding_links(run_id, step_no);
"""


def connect_database(path):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA_SQL)
    connection.commit()
    return connection


def _finding_storage(item, kind):
    secondary = None
    primary = item.get("step_no")
    start_time = item.get("start_time_sec")
    end_time = item.get("end_time_sec")
    if kind == "omission":
        bracket = item["bracketing_stages"]
        start_time = round(bracket["start_frame"] / item.get("_fps", 12.0), 6)
        end_time = round(bracket["end_frame"] / item.get("_fps", 12.0), 6)
    elif kind == "inversion":
        primary, secondary = item["position_pair"]
        start_time = round(item["start_frame"] / item.get("_fps", 12.0), 6)
        end_time = round(item["end_frame"] / item.get("_fps", 12.0), 6)
    elif kind == "rollback":
        primary, secondary = item["from_step"], item["to_step"]
    return {
        "kind": kind,
        "finding_id": item["finding_id"],
        "status": item["status"],
        "confidence": item["confidence"],
        "primary_step_no": primary,
        "secondary_step_no": secondary,
        "start_time_sec": start_time,
        "end_time_sec": end_time,
    }


def persist_result(result, database_path):
    connection = connect_database(database_path)
    run_id = result["run_id"]
    fps = float(result["detection"]["fps"])
    statistics = result["statistics"]
    try:
        with connection:
            for table in (
                "alignment_pairs",
                "finding_links",
                "findings",
                "frame_evidence",
                "review_clips",
                "stages",
            ):
                connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))
            connection.execute("DELETE FROM runs WHERE run_id = ?", (run_id,))
            connection.execute(
                """
                INSERT INTO runs
                (run_id, case_id, template_id, algorithm_version, input_path, frame_count, fps, summary_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_id,
                    result["case_id"],
                    result["template_id"],
                    result["algorithm_version"],
                    result["input"]["path"],
                    result["detection"]["frame_count"],
                    fps,
                    canonical_json(statistics),
                ),
            )
            for stage in result["segmentation"]["stages"]:
                alignment = stage.get("alignment")
                connection.execute(
                    """
                    INSERT INTO stages
                    (run_id, stage_index, aligned_step_no, start_frame, end_frame,
                     start_time_sec, end_time_sec, dominant_tool, tool_visible_ratio_mean,
                     feature_summary_json, alignment_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        int(stage["stage_index"]),
                        stage.get("aligned_step_no"),
                        int(stage["start_frame"]),
                        int(stage["end_frame"]),
                        float(stage["start_time_sec"]),
                        float(stage["end_time_sec"]),
                        stage.get("dominant_tool"),
                        float(stage.get("tool_visible_ratio_mean", 0.0)),
                        canonical_json(stage["feature_summary"]),
                        canonical_json(alignment) if alignment is not None else None,
                    ),
                )
            for entry in result["alignment"]["path"]:
                connection.execute(
                    """
                    INSERT INTO alignment_pairs
                    (run_id, path_position, stage_index, step_no, start_time_sec,
                     end_time_sec, match_cost, cumulative_cost, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        int(entry["path_position"]),
                        int(entry["stage_index"]),
                        int(entry["step_no"]),
                        float(entry["stage_start_time_sec"]),
                        float(entry["stage_end_time_sec"]),
                        float(entry["match"]["total"]),
                        float(entry["cumulative_cost"]),
                        canonical_json(entry),
                    ),
                )
            for frame in result["detection"]["frames"]:
                connection.execute(
                    """
                    INSERT INTO frame_evidence
                    (run_id, frame_index, time_sec, dominant_tool, tool_visible_ratio, interactions_json)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        int(frame["frame_index"]),
                        float(frame["time_sec"]),
                        frame.get("dominant_tool"),
                        float(frame.get("tool_visible_ratio", 0.0)),
                        canonical_json(frame),
                    ),
                )
            for clip in result["review_clips"]:
                connection.execute(
                    """
                    INSERT INTO review_clips
                    (run_id, clip_id, start_frame, end_frame, start_time_sec, end_time_sec,
                     reason, severity, steps_json, payload_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        run_id,
                        clip["clip_id"],
                        int(clip["start_frame"]),
                        int(clip["end_frame"]),
                        float(clip["start_time_sec"]),
                        float(clip["end_time_sec"]),
                        clip["reason"],
                        float(clip["severity"]),
                        canonical_json(clip["involved_steps"]),
                        canonical_json(clip),
                    ),
                )

            for kind in ("omissions", "inversions", "rollbacks"):
                kind_name = {
                    "omissions": "omission",
                    "inversions": "inversion",
                    "rollbacks": "rollback",
                }[kind]
                for item in result["findings"][kind]:
                    item_for_storage = dict(item)
                    item_for_storage["_fps"] = fps
                    storage = _finding_storage(item_for_storage, kind_name)
                    connection.execute(
                        """
                        INSERT INTO findings
                        (run_id, kind, finding_id, status, confidence, primary_step_no,
                         secondary_step_no, start_time_sec, end_time_sec, payload_json)
                        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            run_id,
                            kind_name,
                            item["finding_id"],
                            item["status"],
                            float(item["confidence"]),
                            storage["primary_step_no"],
                            storage["secondary_step_no"],
                            storage["start_time_sec"],
                            storage["end_time_sec"],
                            canonical_json(item),
                        ),
                    )
                    _insert_finding_links(connection, run_id, kind_name, item)
        return run_id
    finally:
        connection.close()


def _insert_finding_links(connection, run_id, kind, item):
    links = []
    if kind == "omission":
        bracket = item["bracketing_stages"]
        links = [
            (
                item["step_no"],
                bracket["left_stage_index"],
                bracket["start_frame"],
            ),
            (
                item["step_no"],
                bracket["right_stage_index"],
                bracket["end_frame"],
            ),
        ]
    elif kind == "inversion":
        links = [
            (
                item["position_pair"][0],
                item["stage_indices"][0],
                item["start_frame"],
            ),
            (
                item["position_pair"][1],
                item["stage_indices"][1],
                item["end_frame"],
            ),
        ]
    elif kind == "rollback":
        links = [
            (
                item["from_step"],
                item["previous_occurrence_stage_index"],
                item["start_frame"],
            ),
            (
                item["to_step"],
                item["repeat_stage_index"],
                item["end_frame"],
            ),
        ]
    for step_no, stage_index, frame_index in links:
        connection.execute(
            """
            INSERT OR IGNORE INTO finding_links
            (run_id, kind, finding_id, step_no, stage_index, frame_index)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                kind,
                item["finding_id"],
                int(step_no) if step_no is not None else -1,
                int(stage_index) if stage_index is not None else -1,
                int(frame_index) if frame_index is not None else -1,
            ),
        )


def list_runs(database_path):
    connection = connect_database(database_path)
    try:
        rows = connection.execute(
            """
            SELECT run_id, case_id, template_id, frame_count, fps, input_path, summary_json,
                   rowid AS insertion_order
            FROM runs ORDER BY rowid
            """
        ).fetchall()
        return [
            {
                "run_id": row["run_id"],
                "case_id": row["case_id"],
                "template_id": row["template_id"],
                "frame_count": row["frame_count"],
                "fps": row["fps"],
                "input_path": row["input_path"],
                "summary": json.loads(row["summary_json"]),
                "insertion_order": row["insertion_order"],
            }
            for row in rows
        ]
    finally:
        connection.close()


def _load_run(connection, run_id=None, case_id=None):
    clauses = []
    params = []
    if run_id:
        clauses.append("run_id = ?")
        params.append(run_id)
    if case_id:
        clauses.append("case_id = ?")
        params.append(case_id)
    where = " WHERE " + " AND ".join(clauses) if clauses else ""
    row = connection.execute(
        f"""
        SELECT run_id, case_id, template_id, algorithm_version, input_path,
               frame_count, fps, summary_json, rowid AS insertion_order
        FROM runs{where}
        ORDER BY rowid DESC LIMIT 1
        """,
        params,
    ).fetchone()
    if row is None:
        return None
    return {
        "algorithm_version": row["algorithm_version"],
        "case_id": row["case_id"],
        "fps": row["fps"],
        "frame_count": row["frame_count"],
        "input_path": row["input_path"],
        "run_id": row["run_id"],
        "summary_json": row["summary_json"],
        "template_id": row["template_id"],
        "insertion_order": row["insertion_order"],
    }


def inspect_run(database_path, step_no=None, time_sec=None, run_id=None, case_id=None):
    connection = connect_database(database_path)
    try:
        run = _load_run(connection, run_id=run_id, case_id=case_id)
        if run is None:
            return None
        selected_run_id = run["run_id"]
        fps = float(run["fps"])
        stages = [
            {
                "run_id": row["run_id"],
                "stage_index": row["stage_index"],
                "aligned_step_no": row["aligned_step_no"],
                "start_frame": row["start_frame"],
                "end_frame": row["end_frame"],
                "start_time_sec": row["start_time_sec"],
                "end_time_sec": row["end_time_sec"],
                "dominant_tool": row["dominant_tool"],
                "tool_visible_ratio_mean": row["tool_visible_ratio_mean"],
                "feature_summary": json.loads(row["feature_summary_json"]),
                "alignment": json.loads(row["alignment_json"])
                if row["alignment_json"]
                else None,
            }
            for row in connection.execute(
                "SELECT * FROM stages WHERE run_id = ? ORDER BY stage_index",
                (selected_run_id,),
            )
        ]
        alignment_path = [
            json.loads(row["payload_json"])
            for row in connection.execute(
                "SELECT payload_json FROM alignment_pairs WHERE run_id = ? ORDER BY path_position",
                (selected_run_id,),
            )
        ]
        clips = [
            json.loads(row["payload_json"])
            for row in connection.execute(
                "SELECT payload_json FROM review_clips WHERE run_id = ? ORDER BY clip_id",
                (selected_run_id,),
            )
        ]
        all_findings = []
        for row in connection.execute(
            "SELECT * FROM findings WHERE run_id = ? ORDER BY kind, finding_id",
            (selected_run_id,),
        ):
            payload = json.loads(row["payload_json"])
            payload["_storage"] = {
                "kind": row["kind"],
                "finding_id": row["finding_id"],
                "status": row["status"],
                "confidence": row["confidence"],
                "primary_step_no": row["primary_step_no"],
                "secondary_step_no": row["secondary_step_no"],
                "start_time_sec": row["start_time_sec"],
                "end_time_sec": row["end_time_sec"],
            }
            all_findings.append(payload)

        matching_findings = []
        for item in all_findings:
            storage = item["_storage"]
            matches = True
            if step_no is not None:
                matches = (
                    storage["primary_step_no"] == step_no
                    or storage["secondary_step_no"] == step_no
                )
            if time_sec is not None:
                start = storage["start_time_sec"]
                end = storage["end_time_sec"]
                interval_match = (
                    start is not None
                    and end is not None
                    and float(start) <= float(time_sec) <= float(end)
                )
                if not interval_match:
                    stage_step = None
                    for stage in stages:
                        if (
                            float(stage["start_time_sec"]) <= float(time_sec)
                            <= float(stage["end_time_sec"])
                        ):
                            stage_step = stage["aligned_step_no"]
                            break
                    interval_match = (
                        stage_step is not None
                        and (
                            storage["primary_step_no"] == stage_step
                            or storage["secondary_step_no"] == stage_step
                        )
                    )
                matches = matches and interval_match
            if matches:
                matching_findings.append(item)

        target_stage_indices = set()
        frame_ranges = []
        if step_no is not None:
            target_stage_indices.update(
                stage["stage_index"]
                for stage in stages
                if stage["aligned_step_no"] == step_no
            )
            for item in matching_findings:
                if item["_storage"]["kind"] == "omission":
                    bracket = item["bracketing_stages"]
                    target_stage_indices.update(
                        [bracket["left_stage_index"], bracket["right_stage_index"]]
                    )
                    frame_ranges.append((bracket["start_frame"], bracket["end_frame"]))
                else:
                    target_stage_indices.update(item.get("stage_indices", []))
                    if "start_frame" in item:
                        frame_ranges.append((item["start_frame"], item["end_frame"]))
        if time_sec is not None:
            for stage in stages:
                if (
                    float(stage["start_time_sec"]) <= float(time_sec)
                    <= float(stage["end_time_sec"])
                ):
                    target_stage_indices.add(stage["stage_index"])
                    frame_ranges.append((stage["start_frame"], stage["end_frame"]))
            for item in matching_findings:
                if "bracketing_stages" in item:
                    bracket = item["bracketing_stages"]
                    target_stage_indices.update(
                        [bracket["left_stage_index"], bracket["right_stage_index"]]
                    )
                    frame_ranges.append((bracket["start_frame"], bracket["end_frame"]))
                elif "start_frame" in item:
                    target_stage_indices.add(item.get("repeat_stage_index", -1))
                    target_stage_indices.add(item.get("previous_occurrence_stage_index", -1))
                    target_stage_indices.update(item.get("stage_indices", []))
                    frame_ranges.append((item["start_frame"], item["end_frame"]))
        if step_no is None and time_sec is None:
            target_stage_indices.update(stage["stage_index"] for stage in stages)
            if stages:
                frame_ranges.append((stages[0]["start_frame"], stages[-1]["end_frame"]))

        selected_stages = [
            stage for stage in stages if stage["stage_index"] in target_stage_indices
        ]
        if not selected_stages and stages:
            selected_stages = stages
            if not frame_ranges:
                frame_ranges.append((stages[0]["start_frame"], stages[-1]["end_frame"]))

        selected_clips = []
        for clip in clips:
            if any(
                clip["start_frame"] <= end and clip["end_frame"] >= start
                for start, end in frame_ranges
            ):
                selected_clips.append(clip)

        frame_start = min((start for start, _ in frame_ranges), default=0)
        frame_end = max((end for _, end in frame_ranges), default=run["frame_count"] - 1)
        frame_evidence = [
            json.loads(row["interactions_json"])
            for row in connection.execute(
                """
                SELECT interactions_json FROM frame_evidence
                WHERE run_id = ? AND frame_index BETWEEN ? AND ?
                ORDER BY frame_index
                """,
                (selected_run_id, frame_start, frame_end),
            )
        ]
        return {
            "run": {key: value for key, value in run.items() if key != "insertion_order"},
            "query": {"step_no": step_no, "time_sec": time_sec},
            "stages": selected_stages,
            "alignment_path": alignment_path,
            "findings": matching_findings,
            "review_clips": selected_clips,
            "frame_evidence": frame_evidence,
        }
    finally:
        connection.close()


def dump_database(database_path):
    connection = connect_database(database_path)
    try:
        return {
            "runs": list_runs(database_path),
            "stage_count": connection.execute("SELECT COUNT(*) FROM stages").fetchone()[0],
            "finding_count": connection.execute("SELECT COUNT(*) FROM findings").fetchone()[0],
            "review_clip_count": connection.execute(
                "SELECT COUNT(*) FROM review_clips"
            ).fetchone()[0],
        }
    finally:
        connection.close()
