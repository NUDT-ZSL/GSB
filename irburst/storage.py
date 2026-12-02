"""本地 SQLite 持久化与按内容哈希的增量复用。

同一触发事件重复整理时：

* 若输入帧哈希集合与合成参数（pipeline 版本）均未变化，直接复用已存关键帧，
  不再重新合成，``reused=1``。
* 若存在新增或变化的帧，重新合成并写入新版本行，历史版本完整保留，
  可通过 ``version`` 回看此前判断依据。
"""

from __future__ import annotations

import sqlite3

from .utils import sha256_bytes


SCHEMA = """
CREATE TABLE IF NOT EXISTS meta(
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS events(
    event_id TEXT PRIMARY KEY,
    camera_id TEXT NOT NULL,
    frame_count INTEGER NOT NULL,
    source_hash TEXT NOT NULL,
    latest_version INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS frames(
    frame_id TEXT PRIMARY KEY,
    event_id TEXT NOT NULL,
    tick INTEGER NOT NULL,
    frame_sha256 TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS keyframe_versions(
    event_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    pipeline_version TEXT NOT NULL,
    source_hash TEXT NOT NULL,
    keyframe_sha256 TEXT NOT NULL,
    mask_sha256 TEXT NOT NULL,
    best_frame_id TEXT NOT NULL,
    iou REAL NOT NULL,
    flat_residual REAL NOT NULL,
    keyframe_png BLOB NOT NULL,
    mask_png BLOB NOT NULL,
    PRIMARY KEY(event_id, version)
);
CREATE TABLE IF NOT EXISTS segments(
    segment_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    camera_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY(segment_id, version)
);
CREATE TABLE IF NOT EXISTS runs(
    run_seq INTEGER PRIMARY KEY AUTOINCREMENT,
    event_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    reused INTEGER NOT NULL,
    source_hash TEXT NOT NULL
);
"""


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    conn.commit()
    return conn


def source_hash(event_id: str, frame_hashes: list, pipeline_version: str) -> str:
    material = pipeline_version + "|" + event_id + "|"
    material += ",".join(sorted(frame_hashes))
    return sha256_bytes(material.encode("utf-8"))


def upsert_event_result(conn: sqlite3.Connection, event_id: str,
                        camera_id: str, frame_records: list,
                        pipeline_version: str, source: str,
                        keyframe_png: bytes, mask_png: bytes,
                        keyframe_hash: str, mask_hash: str,
                        best_frame_id: str, iou_value: float,
                        flat_residual: float,
                        segment_payloads: list) -> dict:
    """写入或复用事件结果，返回包含版本号与 reused 标志的字典。"""
    existing = conn.execute(
        "SELECT latest_version, source_hash FROM events WHERE event_id=?",
        (event_id,),
    ).fetchone()
    reused = 0

    if existing is not None and existing["source_hash"] == source:
        version = int(existing["latest_version"])
        reused = 1
    else:
        version = 1 if existing is None else int(existing["latest_version"]) + 1
        conn.execute(
            "INSERT OR REPLACE INTO events VALUES(?,?,?,?,?)",
            (event_id, camera_id, len(frame_records), source, version),
        )
        conn.execute(
            "INSERT OR REPLACE INTO keyframe_versions VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            (event_id, version, pipeline_version, source,
             keyframe_hash, mask_hash, best_frame_id,
             float(iou_value), float(flat_residual),
             sqlite3.Binary(keyframe_png), sqlite3.Binary(mask_png)),
        )
        for payload in segment_payloads:
            conn.execute(
                "INSERT OR REPLACE INTO segments VALUES(?,?,?,?)",
                (payload["segment_id"], version, camera_id,
                 _json_text(payload)),
            )

    for record in frame_records:
        conn.execute(
            "INSERT OR REPLACE INTO frames VALUES(?,?,?,?)",
            (record["frame_id"], event_id, record["tick"],
             record["frame_sha256"]),
        )
    conn.execute(
        "INSERT INTO runs(event_id, version, reused, source_hash) VALUES(?,?,?,?)",
        (event_id, version, reused, source),
    )
    conn.commit()
    return {"event_id": event_id, "version": version, "reused": bool(reused),
            "source_hash": source}


def list_versions(conn: sqlite3.Connection, event_id: str) -> list:
    rows = conn.execute(
        "SELECT event_id, version, pipeline_version, source_hash, "
        "keyframe_sha256, mask_sha256, best_frame_id, iou, flat_residual "
        "FROM keyframe_versions WHERE event_id=? ORDER BY version",
        (event_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def _json_text(payload: dict) -> str:
    from .utils import json_dumps
    return json_dumps(payload)
