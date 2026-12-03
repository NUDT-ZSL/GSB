"""SQLite 持久化：关键帧轨迹、平面参数、潜变量摘要、种子与期望帧数。

写入在单个事务内完成：只有解析/标定/生成/评估/元数据校验全部成功后才调用
save_run；任何异常都会回滚，库中不会留下半成品步骤记录。
"""
from __future__ import annotations

import json
import os
import sqlite3
from typing import Any, Optional, Sequence


SCHEMA = """
CREATE TABLE IF NOT EXISTS samples (
    sample_id TEXT PRIMARY KEY,
    seed INTEGER NOT NULL,
    text_path TEXT,
    text_sha256 TEXT,
    total_frames INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS steps (
    sample_id TEXT NOT NULL,
    step_no INTEGER NOT NULL,
    tool_id TEXT NOT NULL,
    tool_name TEXT NOT NULL,
    verb TEXT,
    part_text TEXT,
    direction_label TEXT,
    direction_w_json TEXT NOT NULL,
    anchor_json TEXT,
    cycles INTEGER NOT NULL,
    stroke_mm REAL NOT NULL,
    frames_per_stroke INTEGER NOT NULL,
    expected_frames INTEGER NOT NULL,
    frame_start INTEGER NOT NULL,
    frame_end INTEGER NOT NULL,
    seed INTEGER NOT NULL,
    plane_json TEXT NOT NULL,
    trajectory_json TEXT NOT NULL,
    latent_summary_json TEXT NOT NULL,
    evaluation_json TEXT NOT NULL,
    PRIMARY KEY (sample_id, step_no)
);

CREATE TABLE IF NOT EXISTS frame_meta (
    sample_id TEXT NOT NULL,
    frame_index INTEGER NOT NULL,
    frame_no INTEGER NOT NULL,
    step_no INTEGER NOT NULL,
    step_id TEXT NOT NULL,
    endpoint_x REAL NOT NULL,
    endpoint_y REAL NOT NULL,
    deviation_px REAL NOT NULL,
    frame_path TEXT NOT NULL,
    PRIMARY KEY (sample_id, frame_index)
);

CREATE INDEX IF NOT EXISTS idx_frame_step ON frame_meta(sample_id, step_no);
"""


class Storage:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
        self.conn = sqlite3.connect(db_path)
        self.conn.row_factory = sqlite3.Row
        self.conn.execute("PRAGMA foreign_keys = ON")
        self.conn.executescript(SCHEMA)
        self.conn.commit()

    def close(self) -> None:
        self.conn.close()

    def __enter__(self) -> "Storage":
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.close()

    def save_run(
        self,
        *,
        sample_id: str,
        seed: int,
        text_path: str,
        text_sha256: str,
        steps: Sequence[Any],
        plane_dict: dict[str, Any],
        trajectories: Sequence[Any],
        latent_summaries: Sequence[dict[str, Any]],
        evaluation: dict[str, Any],
        index_rows: Sequence[dict[str, Any]],
    ) -> None:
        """事务写入一个完整样本的全部步骤与帧元数据。"""
        traj_by_no = {t.step.step_no: t for t in trajectories}
        latent_by_no = {s["step_no"]: s for s in latent_summaries}
        eval_by_no = {rec["step_no"]: rec for rec in evaluation["per_step"]}
        total_frames = sum(s.expected_frames for s in steps)

        try:
            with self.conn:  # 事务：异常自动回滚
                self.conn.execute("DELETE FROM frame_meta WHERE sample_id = ?", (sample_id,))
                self.conn.execute("DELETE FROM steps WHERE sample_id = ?", (sample_id,))
                self.conn.execute("DELETE FROM samples WHERE sample_id = ?", (sample_id,))
                self.conn.execute(
                    "INSERT INTO samples(sample_id, seed, text_path, text_sha256, total_frames) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (sample_id, int(seed), text_path, text_sha256, int(total_frames)),
                )
                for step in steps:
                    traj = traj_by_no[step.step_no]
                    self.conn.execute(
                        """INSERT INTO steps(
                            sample_id, step_no, tool_id, tool_name, verb, part_text,
                            direction_label, direction_w_json, anchor_json, cycles, stroke_mm,
                            frames_per_stroke, expected_frames, frame_start, frame_end, seed,
                            plane_json, trajectory_json, latent_summary_json, evaluation_json)
                        VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            sample_id, step.step_no, step.tool_id, step.tool_name, step.verb,
                            step.part_text, step.direction_label,
                            json.dumps(list(step.direction_w), ensure_ascii=False),
                            json.dumps(list(step.anchor) if step.anchor else None),
                            step.cycles, float(step.stroke_mm), step.frames_per_stroke,
                            step.expected_frames, step.frame_start, step.frame_end, int(seed),
                            json.dumps(plane_dict, ensure_ascii=False),
                            json.dumps(traj.to_dict(), ensure_ascii=False),
                            json.dumps(latent_by_no[step.step_no], ensure_ascii=False),
                            json.dumps(eval_by_no[step.step_no], ensure_ascii=False),
                        ),
                    )
                for row in index_rows:
                    self.conn.execute(
                        """INSERT INTO frame_meta(
                            sample_id, frame_index, frame_no, step_no, step_id,
                            endpoint_x, endpoint_y, deviation_px, frame_path)
                        VALUES (?,?,?,?,?,?,?,?,?)""",
                        (
                            sample_id, int(row["frame_index"]), int(row["frame_no"]),
                            int(row["step_no"]), str(row["step_id"]),
                            float(row["endpoint_x"]), float(row["endpoint_y"]),
                            float(row["deviation_px"]), str(row["frame_path"]),
                        ),
                    )
        except Exception:
            # 双保险：显式回滚，保证库中不存在半成品
            self.conn.rollback()
            raise

    def list_samples(self) -> list[dict[str, Any]]:
        rows = self.conn.execute("SELECT * FROM samples ORDER BY sample_id").fetchall()
        return [dict(r) for r in rows]

    def list_steps(self, sample_id: str) -> list[dict[str, Any]]:
        rows = self.conn.execute(
            "SELECT step_no, tool_id, tool_name, cycles, stroke_mm, expected_frames, "
            "frame_start, frame_end, seed FROM steps WHERE sample_id=? ORDER BY step_no",
            (sample_id,),
        ).fetchall()
        return [dict(r) for r in rows]

    def query_step(self, sample_id: str, step_no: int) -> Optional[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT * FROM steps WHERE sample_id=? AND step_no=?", (sample_id, step_no)
        ).fetchone()
        if row is None:
            return None
        record = dict(row)
        for key in ("direction_w_json", "anchor_json", "plane_json", "trajectory_json",
                    "latent_summary_json", "evaluation_json"):
            if record.get(key):
                record[key.removesuffix("_json")] = json.loads(record[key])
        return record

    def frame_rows_for_step(self, sample_id: str, step_no: int) -> list[dict[str, Any]]:
        row = self.conn.execute(
            "SELECT frame_start, frame_end FROM steps WHERE sample_id=? AND step_no=?",
            (sample_id, step_no),
        ).fetchone()
        if row is None:
            return []
        rows = self.conn.execute(
            "SELECT * FROM frame_meta WHERE sample_id=? AND frame_index>=? AND frame_index<? "
            "ORDER BY frame_index",
            (sample_id, row["frame_start"], row["frame_end"]),
        ).fetchall()
        return [dict(r) for r in rows]

    def frame_paths_for_step(self, sample_id: str, step_no: int) -> list[str]:
        return [r["frame_path"] for r in self.frame_rows_for_step(sample_id, step_no)]

    def count_frames(self, sample_id: str) -> int:
        row = self.conn.execute(
            "SELECT COUNT(*) AS c FROM frame_meta WHERE sample_id=?", (sample_id,)
        ).fetchone()
        return int(row["c"])
