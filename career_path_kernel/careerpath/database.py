"""SQLite 本地库：技能、职位、依赖边、需求边、历史匹配记录与版本快照。

版本变化通过“快照整体替换”识别：每次导入一个样本目录都生成一条
``version_snapshots``（含完整载荷与内容哈希），并在一个事务内把各工作表
整体替换为该快照内容；对比时直接读取两条快照的完整载荷，而不是逐字段猜测。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from .graph import build_graph
from .model import SnapshotData

SCHEMA = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS skills (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    category TEXT DEFAULT '',
    description TEXT DEFAULT '',
    snapshot_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS jobs (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    family TEXT DEFAULT '',
    description TEXT DEFAULT '',
    snapshot_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS dependency_edges (
    id TEXT PRIMARY KEY,
    prerequisite TEXT NOT NULL,
    successor TEXT NOT NULL,
    source TEXT NOT NULL,
    note TEXT DEFAULT '',
    locked INTEGER NOT NULL DEFAULT 0,
    snapshot_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS demand_edges (
    id TEXT PRIMARY KEY,
    job TEXT NOT NULL,
    skill TEXT NOT NULL,
    raw_count INTEGER NOT NULL,
    source TEXT DEFAULT '',
    note TEXT DEFAULT '',
    snapshot_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS job_requirements (
    job TEXT NOT NULL,
    skill TEXT NOT NULL,
    required_level INTEGER NOT NULL,
    source TEXT DEFAULT '',
    note TEXT DEFAULT '',
    snapshot_id TEXT NOT NULL,
    PRIMARY KEY (job, skill)
);

CREATE TABLE IF NOT EXISTS history_cases (
    case_id TEXT PRIMARY KEY,
    matched_job TEXT NOT NULL,
    matched_at TEXT DEFAULT '',
    outcome TEXT DEFAULT '',
    skills_json TEXT NOT NULL,
    note TEXT DEFAULT '',
    snapshot_id TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS version_snapshots (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    snapshot_id TEXT NOT NULL UNIQUE,
    version_label TEXT NOT NULL,
    imported_at TEXT NOT NULL,
    content_sha256 TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    graph_report_json TEXT DEFAULT '{}',
    is_current INTEGER NOT NULL DEFAULT 0
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.executescript(SCHEMA)
    conn.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES ('schema_version', '1')"
    )
    conn.commit()
    return conn


def canonical_hash(payload: dict) -> str:
    blob = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(blob.encode("utf-8")).hexdigest()


def import_snapshot(db_path: str | Path, data: SnapshotData) -> dict:
    """把一个完整快照整体导入本地库。

    先构建依赖图：严格策略下成环会抛 CycleUnbreakableError，此时不触碰数据库，
    保证不产生半成品结果。成功后在单个事务内整体替换工作表并写入快照记录。
    """
    graph_result = build_graph(data.skill_ids, data.dep_edges, data.config)
    payload = data.to_payload()
    sha = canonical_hash(payload)
    graph_report = json.dumps(graph_result.to_dict(), ensure_ascii=False)
    imported_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    conn = connect(db_path)
    try:
        with conn:  # 事务：异常自动回滚
            conn.execute("DELETE FROM skills")
            conn.execute("DELETE FROM jobs")
            conn.execute("DELETE FROM dependency_edges")
            conn.execute("DELETE FROM demand_edges")
            conn.execute("DELETE FROM job_requirements")
            conn.execute("DELETE FROM history_cases")
            conn.execute("UPDATE version_snapshots SET is_current = 0")

            sid = data.config.snapshot_id
            for skill in data.skills:
                conn.execute(
                    "INSERT INTO skills(id, name, category, description, snapshot_id) "
                    "VALUES (?,?,?,?,?)",
                    (skill.id, skill.name, skill.category, skill.description, sid),
                )
            for job in data.jobs:
                conn.execute(
                    "INSERT INTO jobs(id, name, family, description, snapshot_id) "
                    "VALUES (?,?,?,?,?)",
                    (job.id, job.name, job.family, job.description, sid),
                )
            for edge in data.dep_edges:
                conn.execute(
                    "INSERT INTO dependency_edges(id, prerequisite, successor, source, note, "
                    "locked, snapshot_id) VALUES (?,?,?,?,?,?,?)",
                    (edge.id, edge.prerequisite, edge.successor, edge.source, edge.note,
                    1 if edge.locked else 0, sid),
                )
            for edge in data.demand_edges:
                conn.execute(
                    "INSERT INTO demand_edges(id, job, skill, raw_count, source, note, "
                    "snapshot_id) VALUES (?,?,?,?,?,?,?)",
                    (edge.id, edge.job, edge.skill, edge.raw_count, edge.source, edge.note, sid),
                )
            for req in data.requirements:
                conn.execute(
                    "INSERT INTO job_requirements(job, skill, required_level, source, note, "
                    "snapshot_id) VALUES (?,?,?,?,?,?)",
                    (req.job, req.skill, req.required_level, req.source, req.note, sid),
                )
            for case in data.cases:
                conn.execute(
                    "INSERT INTO history_cases(case_id, matched_job, matched_at, outcome, "
                    "skills_json, note, snapshot_id) VALUES (?,?,?,?,?,?,?)",
                    (case.case_id, case.matched_job, case.matched_at, case.outcome,
                     json.dumps(case.skills, ensure_ascii=False, sort_keys=True), case.note, sid),
                )

            existing = conn.execute(
                "SELECT seq FROM version_snapshots WHERE snapshot_id = ?", (sid,)
            ).fetchone()
            if existing:
                conn.execute(
                    "UPDATE version_snapshots SET version_label=?, imported_at=?, "
                    "content_sha256=?, payload_json=?, graph_report_json=?, is_current=1 "
                    "WHERE snapshot_id=?",
                    (data.config.version_label, imported_at, sha,
                     json.dumps(payload, ensure_ascii=False), graph_report, sid),
                )
                seq = existing["seq"]
            else:
                cur = conn.execute(
                    "INSERT INTO version_snapshots(snapshot_id, version_label, imported_at, "
                    "content_sha256, payload_json, graph_report_json, is_current) "
                    "VALUES (?,?,?,?,?,?,1)",
                    (sid, data.config.version_label, imported_at, sha,
                     json.dumps(payload, ensure_ascii=False), graph_report),
                )
                seq = cur.lastrowid
    finally:
        conn.close()

    return {
        "seq": seq,
        "snapshot_id": sid,
        "version_label": data.config.version_label,
        "imported_at": imported_at,
        "content_sha256": sha,
        "counts": {
            "skills": len(data.skills),
            "jobs": len(data.jobs),
            "dependency_edges": len(data.dep_edges),
            "demand_edges": len(data.demand_edges),
            "requirements": len(data.requirements),
            "history_cases": len(data.cases),
        },
        "graph_report": graph_result.to_dict(),
    }


def list_snapshots(db_path: str | Path) -> list[dict]:
    conn = connect(db_path)
    try:
        rows = conn.execute(
            "SELECT seq, snapshot_id, version_label, imported_at, content_sha256, is_current "
            "FROM version_snapshots ORDER BY seq"
        ).fetchall()
        return [dict(r) for r in rows]
    finally:
        conn.close()


def get_snapshot_payload(db_path: str | Path, seq: int | None = None,
                         snapshot_id: str | None = None) -> dict:
    conn = connect(db_path)
    try:
        if seq is not None:
            row = conn.execute(
                "SELECT payload_json FROM version_snapshots WHERE seq = ?", (seq,)
            ).fetchone()
        elif snapshot_id is not None:
            row = conn.execute(
                "SELECT payload_json FROM version_snapshots WHERE snapshot_id = ?",
                (snapshot_id,),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT payload_json FROM version_snapshots WHERE is_current = 1 "
                "ORDER BY seq DESC LIMIT 1"
            ).fetchone()
        if row is None:
            from .errors import SnapshotMissingError
            raise SnapshotMissingError(
                "本地库中找不到指定版本快照。",
                {"db_path": str(db_path), "seq": seq, "snapshot_id": snapshot_id},
            )
        return json.loads(row["payload_json"])
    finally:
        conn.close()


def load_snapshot_from_db(db_path: str | Path, seq: int | None = None,
                         snapshot_id: str | None = None) -> SnapshotData:
    payload = get_snapshot_payload(db_path, seq=seq, snapshot_id=snapshot_id)
    return SnapshotData.from_payload(payload, samples_dir=f"sqlite:{Path(db_path).name}")
