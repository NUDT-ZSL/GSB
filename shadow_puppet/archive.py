"""SQLite 结果归档（业务要求 8）。

数据库位于 results/gen_records.db，无需外部服务。
每次生成写入条件摘要、评分、偏差清单与内容哈希，支持按角色与姿态文本检索。
"""

import hashlib
import json
import os
import sqlite3

import numpy as np

SCHEMA = """
CREATE TABLE IF NOT EXISTS gen_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_id TEXT NOT NULL,
    role_id TEXT NOT NULL,
    pose_text TEXT NOT NULL,
    seed INTEGER NOT NULL,
    content_hash TEXT NOT NULL,
    condition_hash TEXT NOT NULL,
    score REAL,
    tier TEXT,
    recommendation TEXT,
    coverage_recall REAL,
    overflow_ratio REAL,
    boundary_fit REAL,
    joint_rmse REAL,
    overflow_count INTEGER,
    misaligned_count INTEGER,
    status TEXT NOT NULL,
    error_code TEXT,
    condition_summary TEXT NOT NULL,
    scoring_detail TEXT NOT NULL,
    joint_report TEXT NOT NULL,
    oob_entries TEXT NOT NULL,
    image_path TEXT,
    report_path TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_role_pose ON gen_records(role_id, pose_text);
CREATE INDEX IF NOT EXISTS idx_hash ON gen_records(content_hash);
"""


def connect(db_path):
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    connection = sqlite3.connect(db_path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def content_hash(rgb, labels, oob_entries, joint_report):
    """对图像像素、越界清单与关节偏差清单做统一哈希。"""
    digest = hashlib.sha256()
    digest.update(np.asarray(rgb, dtype=np.uint8).tobytes())
    digest.update(np.asarray(labels, dtype=np.uint8).tobytes())
    digest.update(
        json.dumps(oob_entries, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    digest.update(
        json.dumps(joint_report, ensure_ascii=False, sort_keys=True).encode("utf-8")
    )
    return digest.hexdigest()


def condition_hash(mask, coords, angle_ranges, seed):
    from .encoder import tensor_hash_parts

    mask_bytes, coords_bytes, ranges_bytes = tensor_hash_parts(mask, coords, angle_ranges)
    digest = hashlib.sha256()
    digest.update(mask_bytes)
    digest.update(coords_bytes)
    digest.update(ranges_bytes)
    digest.update(str(int(seed)).encode("ascii"))
    return digest.hexdigest()


def insert_record(connection, record):
    columns = [
        "run_id",
        "role_id",
        "pose_text",
        "seed",
        "content_hash",
        "condition_hash",
        "score",
        "tier",
        "recommendation",
        "coverage_recall",
        "overflow_ratio",
        "boundary_fit",
        "joint_rmse",
        "overflow_count",
        "misaligned_count",
        "status",
        "error_code",
        "condition_summary",
        "scoring_detail",
        "joint_report",
        "oob_entries",
        "image_path",
        "report_path",
    ]
    placeholders = ", ".join(f":{name}" for name in columns)
    cursor = connection.execute(
        f"INSERT INTO gen_records ({', '.join(columns)}) VALUES ({placeholders})",
        {name: record.get(name) for name in columns},
    )
    connection.commit()
    return cursor.lastrowid


def query_records(connection, role_id=None, pose_text=None, limit=50):
    sql = "SELECT * FROM gen_records WHERE 1=1"
    params = []
    if role_id:
        sql += " AND role_id = ?"
        params.append(role_id)
    if pose_text:
        sql += " AND pose_text LIKE ?"
        params.append(f"%{pose_text}%")
    sql += " ORDER BY id DESC LIMIT ?"
    params.append(int(limit))
    rows = connection.execute(sql, params).fetchall()
    return [dict(row) for row in rows]


def find_by_hash(connection, content_hash_value):
    rows = connection.execute(
        "SELECT * FROM gen_records WHERE content_hash = ? ORDER BY id",
        (content_hash_value,),
    ).fetchall()
    return [dict(row) for row in rows]
