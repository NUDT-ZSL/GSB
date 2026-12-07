"""SQLite 持久化（要求 8）：记录号 + 版本号追加，支持按记录号/版本回读与逐帧对照。"""
from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .config import PipelineConfig
from .errors import RecordNotFound

SCHEMA_STATEMENTS = [
    """CREATE TABLE IF NOT EXISTS schema_meta (
        key TEXT PRIMARY KEY,
        value TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS records (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        data_dir TEXT,
        note TEXT,
        config_json TEXT NOT NULL,
        input_hashes_json TEXT NOT NULL,
        snapshot_id TEXT,
        result_hash TEXT NOT NULL,
        result_json TEXT NOT NULL,
        PRIMARY KEY (record_id, version)
    )""",
    """CREATE TABLE IF NOT EXISTS snapshots (
        snapshot_id TEXT PRIMARY KEY,
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        created_at TEXT NOT NULL,
        data_dir TEXT,
        skeleton_path TEXT,
        text_path TEXT,
        skeleton_version TEXT NOT NULL,
        skeleton_hash TEXT NOT NULL,
        text_hash TEXT NOT NULL,
        seed INTEGER NOT NULL,
        gen_steps INTEGER NOT NULL,
        threshold_config_json TEXT NOT NULL,
        condition_summary_json TEXT NOT NULL,
        config_json TEXT NOT NULL,
        result_hash TEXT NOT NULL
    )""",
    """CREATE TABLE IF NOT EXISTS root_frames (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        frame INTEGER NOT NULL,
        root_x REAL NOT NULL,
        root_y REAL NOT NULL,
        root_z REAL NOT NULL,
        PRIMARY KEY (record_id, version, frame)
    )""",
    """CREATE TABLE IF NOT EXISTS pose_frames (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        frame INTEGER NOT NULL,
        joint_id TEXT NOT NULL,
        rot_x REAL NOT NULL,
        rot_y REAL NOT NULL,
        rot_z REAL NOT NULL,
        PRIMARY KEY (record_id, version, frame, joint_id)
    )""",
    """CREATE TABLE IF NOT EXISTS violations (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        frame INTEGER NOT NULL,
        joint TEXT NOT NULL,
        metric TEXT NOT NULL,
        angle_deg REAL,
        limit_deg REAL,
        excess_deg REAL,
        source TEXT,
        attribution TEXT,
        cause_class TEXT,
        increment_deg REAL,
        occlusion_refs_json TEXT,
        noise_refs_json TEXT,
        evidence_json TEXT,
        PRIMARY KEY (record_id, version, seq)
    )""",
    """CREATE TABLE IF NOT EXISTS slips (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        side TEXT NOT NULL,
        foot TEXT,
        start_frame INTEGER NOT NULL,
        end_frame INTEGER NOT NULL,
        frame_count INTEGER,
        peak_speed_m_per_frame REAL,
        total_path_disp_m REAL,
        net_disp_m REAL,
        source TEXT,
        attribution TEXT,
        cause_class TEXT,
        occlusion_refs_json TEXT,
        noise_refs_json TEXT,
        evidence_json TEXT,
        PRIMARY KEY (record_id, version, seq)
    )""",
    """CREATE TABLE IF NOT EXISTS marker_issues (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        issue_id TEXT,
        kind TEXT NOT NULL,
        frame INTEGER,
        start_frame INTEGER,
        end_frame INTEGER,
        marker TEXT,
        gap_length INTEGER,
        accel_mag_m_per_frame2 REAL,
        seg_len_dev REAL,
        payload_json TEXT,
        PRIMARY KEY (record_id, version, seq)
    )""",
    """CREATE TABLE IF NOT EXISTS stage_alignment (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        ordinal INTEGER NOT NULL,
        stage_id TEXT NOT NULL,
        label_cn TEXT,
        start_frame INTEGER,
        end_frame INTEGER,
        orientation_word TEXT,
        yaw_deg REAL,
        amplitude REAL,
        amplitude_word TEXT,
        clause_index INTEGER,
        char_start INTEGER,
        char_end INTEGER,
        gates_json TEXT,
        clause_text TEXT,
        PRIMARY KEY (record_id, version, ordinal)
    )""",
    """CREATE TABLE IF NOT EXISTS alignment_warnings (
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        seq INTEGER NOT NULL,
        code TEXT NOT NULL,
        severity TEXT,
        stage_id TEXT,
        message TEXT,
        location_json TEXT,
        PRIMARY KEY (record_id, version, seq)
    )""",
    """CREATE TABLE IF NOT EXISTS reruns (
        rerun_id TEXT PRIMARY KEY,
        snapshot_id TEXT NOT NULL,
        record_id TEXT NOT NULL,
        version INTEGER NOT NULL,
        ran_at TEXT NOT NULL,
        match INTEGER NOT NULL,
        diff_count INTEGER NOT NULL,
        diff_json TEXT NOT NULL,
        rerun_result_hash TEXT
    )""",
]


class MotionDB:
    def __init__(self, path: str | Path):
        self.path = Path(path)
        if self.path.parent and not self.path.parent.exists():
            self.path.parent.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(str(self.path))
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.init_schema()

    def init_schema(self) -> None:
        with self.conn:
            for statement in SCHEMA_STATEMENTS:
                self.conn.execute(statement)
            self.conn.execute(
                "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version','1')"
            )

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "MotionDB":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def next_version(self, record_id: str) -> int:
        row = self.conn.execute(
            "SELECT COALESCE(MAX(version), 0) AS v FROM records WHERE record_id = ?",
            (record_id,),
        ).fetchone()
        return int(row["v"]) + 1

    def record_versions(self, record_id: str) -> list[int]:
        rows = self.conn.execute(
            "SELECT version FROM records WHERE record_id = ? ORDER BY version",
            (record_id,),
        ).fetchall()
        return [int(r["version"]) for r in rows]

    def list_records(self) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            """SELECT record_id, version, created_at, snapshot_id, result_hash,
                      config_json, input_hashes_json, data_dir, note
               FROM records ORDER BY record_id, version"""
        ).fetchall()
        return [dict(r) for r in rows]

    def save_run(
        self,
        *,
        record_id: str,
        version: int,
        created_at: str,
        data_dir: str,
        note: str | None,
        config: PipelineConfig,
        input_hashes: dict[str, str],
        snapshot: dict[str, Any],
        bundle: dict[str, Any],
        result_hash: str,
    ) -> None:
        pose = bundle["pose"]
        rotations = pose["rotations_deg"]
        roots = pose["root_positions"]
        joint_ids = pose["joint_ids"]
        alignment = bundle["alignment"]
        marker_result_summary = bundle["marker_issues"]

        with self.conn:
            self.conn.execute(
                """INSERT INTO records(record_id, version, created_at, data_dir, note,
                       config_json, input_hashes_json, snapshot_id, result_hash, result_json)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    record_id,
                    version,
                    created_at,
                    data_dir,
                    note,
                    json.dumps(config.to_dict(), ensure_ascii=False, sort_keys=True),
                    json.dumps(input_hashes, ensure_ascii=False, sort_keys=True),
                    snapshot["snapshot_id"],
                    result_hash,
                    json.dumps(bundle, ensure_ascii=False),
                ),
            )
            self.conn.execute(
                """INSERT INTO snapshots(snapshot_id, record_id, version, created_at, data_dir,
                       skeleton_path, text_path, skeleton_version, skeleton_hash, text_hash,
                       seed, gen_steps, threshold_config_json, condition_summary_json,
                       config_json, result_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    snapshot["snapshot_id"],
                    record_id,
                    version,
                    created_at,
                    data_dir,
                    snapshot.get("skeleton_path"),
                    snapshot.get("text_path"),
                    snapshot["skeleton_version"],
                    snapshot["skeleton_hash"],
                    snapshot["text_hash"],
                    int(snapshot["seed"]),
                    int(snapshot["gen_steps"]),
                    json.dumps(snapshot["threshold_config"], ensure_ascii=False, sort_keys=True),
                    json.dumps(snapshot["condition_summary"], ensure_ascii=False, sort_keys=True),
                    json.dumps(config.to_dict(), ensure_ascii=False, sort_keys=True),
                    result_hash,
                ),
            )

            root_rows = [
                (record_id, version, f, float(roots[f][0]), float(roots[f][1]), float(roots[f][2]))
                for f in range(len(roots))
            ]
            self.conn.executemany(
                "INSERT INTO root_frames(record_id, version, frame, root_x, root_y, root_z) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                root_rows,
            )
            pose_rows = []
            for f, frame_rot in enumerate(rotations):
                for j, joint_id in enumerate(joint_ids):
                    pose_rows.append(
                        (
                            record_id,
                            version,
                            f,
                            joint_id,
                            float(frame_rot[j][0]),
                            float(frame_rot[j][1]),
                            float(frame_rot[j][2]),
                        )
                    )
            self.conn.executemany(
                "INSERT INTO pose_frames(record_id, version, frame, joint_id, rot_x, rot_y, rot_z) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                pose_rows,
            )

            for seq, row in enumerate(bundle.get("violations", []), start=1):
                self.conn.execute(
                    """INSERT INTO violations(record_id, version, seq, frame, joint, metric,
                           angle_deg, limit_deg, excess_deg, source, attribution, cause_class,
                           increment_deg, occlusion_refs_json, noise_refs_json, evidence_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id, version, seq, int(row["frame"]), row["joint"], row["metric"],
                        row.get("angle_deg"), row.get("limit_deg"), row.get("excess_deg"),
                        row.get("source"), row.get("attribution"), row.get("cause_class"),
                        row.get("increment_deg"),
                        json.dumps(row.get("occlusion_refs", []), ensure_ascii=False),
                        json.dumps(row.get("noise_refs", []), ensure_ascii=False),
                        json.dumps(row.get("evidence", {}), ensure_ascii=False),
                    ),
                )

            for seq, row in enumerate(bundle.get("slips", []), start=1):
                self.conn.execute(
                    """INSERT INTO slips(record_id, version, seq, side, foot, start_frame, end_frame,
                           frame_count, peak_speed_m_per_frame, total_path_disp_m, net_disp_m,
                           source, attribution, cause_class, occlusion_refs_json,
                           noise_refs_json, evidence_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id, version, seq, row["side"], row.get("foot"),
                        int(row["start_frame"]), int(row["end_frame"]), row.get("frame_count"),
                        row.get("peak_speed_m_per_frame"), row.get("total_path_disp_m"),
                        row.get("net_disp_m"), row.get("source"), row.get("attribution"),
                        row.get("cause_class"),
                        json.dumps(row.get("occlusion_refs", []), ensure_ascii=False),
                        json.dumps(row.get("noise_refs", []), ensure_ascii=False),
                        json.dumps({k: v for k, v in row.items()
                                    if k not in ("occlusion_refs", "noise_refs")}, ensure_ascii=False),
                    ),
                )

            for seq, issue in enumerate(marker_result_summary.get("occlusion_issues", [])
                                         + marker_result_summary.get("noise_issues", []), start=1):
                self.conn.execute(
                    """INSERT INTO marker_issues(record_id, version, seq, issue_id, kind, frame,
                           start_frame, end_frame, marker, gap_length, accel_mag_m_per_frame2,
                           seg_len_dev, payload_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id, version, seq, issue.get("issue_id"), issue["kind"],
                        issue.get("frame"), issue.get("start_frame"), issue.get("end_frame"),
                        issue.get("marker"), issue.get("gap_length"),
                        issue.get("accel_mag_m_per_frame2"), issue.get("seg_len_dev"),
                        json.dumps(issue, ensure_ascii=False),
                    ),
                )

            for stage in alignment.get("stages", []):
                self.conn.execute(
                    """INSERT INTO stage_alignment(record_id, version, ordinal, stage_id, label_cn,
                           start_frame, end_frame, orientation_word, yaw_deg, amplitude,
                           amplitude_word, clause_index, char_start, char_end, gates_json,
                           clause_text)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id, version, int(stage["ordinal"]), stage["stage_id"],
                        stage.get("label_cn"), stage.get("start_frame"), stage.get("end_frame"),
                        stage.get("orientation_word"), stage.get("yaw_deg"),
                        stage.get("amplitude"), stage.get("amplitude_word"),
                        stage.get("clause_index"), stage.get("char_start"), stage.get("char_end"),
                        json.dumps(stage.get("gates", {}), ensure_ascii=False),
                        stage.get("clause_text"),
                    ),
                )

            for seq, warning in enumerate(alignment.get("warnings", []), start=1):
                self.conn.execute(
                    """INSERT INTO alignment_warnings(record_id, version, seq, code, severity,
                           stage_id, message, location_json)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        record_id, version, seq, warning["code"], warning.get("severity"),
                        warning.get("stage_id"), warning.get("message"),
                        json.dumps(warning.get("location", {}), ensure_ascii=False),
                    ),
                )

    def get_record(self, record_id: str, version: int | None = None) -> tuple[dict[str, Any], int]:
        if version is None:
            row = self.conn.execute(
                "SELECT * FROM records WHERE record_id = ? ORDER BY version DESC LIMIT 1",
                (record_id,),
            ).fetchone()
        else:
            row = self.conn.execute(
                "SELECT * FROM records WHERE record_id = ? AND version = ?",
                (record_id, version),
            ).fetchone()
        if row is None:
            raise RecordNotFound(
                f"数据库中找不到记录号 {record_id}"
                + (f" 的版本 v{version}" if version is not None else " 的任何版本"),
                details={"record_id": record_id, "version": version, "db_path": str(self.path)},
            )
        result = dict(row)
        return result, int(result["version"])

    def get_result_bundle(self, record_id: str, version: int | None = None) -> tuple[dict[str, Any], int]:
        record, hit_version = self.get_record(record_id, version)
        return json.loads(record["result_json"]), hit_version

    def get_snapshot(self, snapshot_id: str) -> dict[str, Any] | None:
        row = self.conn.execute(
            "SELECT * FROM snapshots WHERE snapshot_id = ?", (snapshot_id,)
        ).fetchone()
        return dict(row) if row else None

    def get_snapshot_by_record(self, record_id: str, version: int | None = None) -> dict[str, Any]:
        if version is None:
            _, version = self.get_record(record_id)
        row = self.conn.execute(
            "SELECT * FROM snapshots WHERE record_id = ? AND version = ?",
            (record_id, version),
        ).fetchone()
        if row is None:
            raise RecordNotFound(
                f"记录 {record_id} v{version} 没有参数快照",
                details={"record_id": record_id, "version": version},
            )
        return dict(row)

    def read_pose_frame(self, record_id: str, version: int, frame: int) -> dict[str, Any]:
        root_row = self.conn.execute(
            "SELECT * FROM root_frames WHERE record_id=? AND version=? AND frame=?",
            (record_id, version, frame),
        ).fetchone()
        joint_rows = self.conn.execute(
            "SELECT joint_id, rot_x, rot_y, rot_z FROM pose_frames "
            "WHERE record_id=? AND version=? AND frame=? ORDER BY joint_id",
            (record_id, version, frame),
        ).fetchall()
        if root_row is None or not joint_rows:
            raise RecordNotFound(
                f"记录 {record_id} v{version} 缺少第 {frame} 帧姿态",
                details={"record_id": record_id, "version": version, "frame": frame},
            )
        return {
            "record_id": record_id,
            "version": version,
            "frame": frame,
            "root_position": [root_row["root_x"], root_row["root_y"], root_row["root_z"]],
            "joint_rotations_deg": {
                r["joint_id"]: [r["rot_x"], r["rot_y"], r["rot_z"]] for r in joint_rows
            },
        }

    def list_violations(self, record_id: str, version: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM violations WHERE record_id=? AND version=? ORDER BY seq",
            (record_id, version),
        ).fetchall()
        return [dict(r) for r in rows]

    def list_slips(self, record_id: str, version: int) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM slips WHERE record_id=? AND version=? ORDER BY seq",
            (record_id, version),
        ).fetchall()
        return [dict(r) for r in rows]

    def save_rerun(self, report: dict[str, Any]) -> None:
        with self.conn:
            self.conn.execute(
                """INSERT INTO reruns(rerun_id, snapshot_id, record_id, version, ran_at,
                       match, diff_count, diff_json, rerun_result_hash)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                (
                    report["rerun_id"],
                    report["snapshot_id"],
                    report["record_id"],
                    int(report["version"]),
                    report["ran_at"],
                    1 if report["match"] else 0,
                    int(report["diff_count"]),
                    json.dumps(report.get("diffs", []), ensure_ascii=False),
                    report.get("rerun_result_hash"),
                ),
            )

    def list_reruns(self, snapshot_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT * FROM reruns WHERE snapshot_id=? ORDER BY ran_at", (snapshot_id,)
        ).fetchall()
        return [dict(r) for r in rows]
