"""需求 7：顺序链、冲突页、缺损匹配对与置信度证据写入本地 SQLite。

按页编号与缺损轮廓编号可回看证据条目；识别批次版本标识，
旧版本证据不得覆盖新版本结论，同版本重跑结果幂等。
"""

from __future__ import annotations

import json
import sqlite3
import time

SCHEMA = """
CREATE TABLE IF NOT EXISTS batches (
    version TEXT PRIMARY KEY,
    seq INTEGER NOT NULL,
    created REAL NOT NULL,
    config_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS pages (
    version TEXT NOT NULL,
    page_id TEXT NOT NULL,
    status TEXT NOT NULL,
    orientation TEXT,
    orientation_evidence TEXT,
    position INTEGER,
    edge_cost_in REAL,
    edge_fit_mm REAL,
    geometry_json TEXT,
    PRIMARY KEY (version, page_id)
);
CREATE TABLE IF NOT EXISTS conflicts (
    version TEXT NOT NULL,
    page_id TEXT NOT NULL,
    neighbor_id TEXT NOT NULL,
    source_type TEXT NOT NULL,
    detail TEXT,
    PRIMARY KEY (version, page_id, neighbor_id, source_type)
);
CREATE TABLE IF NOT EXISTS defect_pairs (
    version TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    page_a TEXT NOT NULL,
    contour_a TEXT NOT NULL,
    page_b TEXT NOT NULL,
    contour_b TEXT NOT NULL,
    similarity REAL,
    residual_mm REAL,
    confidence REAL,
    tier TEXT,
    rank INTEGER,
    PRIMARY KEY (version, pair_id)
);
CREATE TABLE IF NOT EXISTS evidence (
    version TEXT NOT NULL,
    subject_type TEXT NOT NULL,
    subject_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    evidence_json TEXT NOT NULL,
    PRIMARY KEY (version, subject_type, subject_id, seq)
);
"""

TABLES = ["pages", "conflicts", "defect_pairs", "evidence"]


def connect(db_path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    conn.executescript(SCHEMA)
    return conn


def current_version(conn) -> tuple:
    row = conn.execute(
        "SELECT version, seq FROM batches ORDER BY seq DESC LIMIT 1").fetchone()
    return (row["version"], row["seq"]) if row else (None, -1)


def write_batch(conn, cfg, result: dict) -> str:
    """写入一批结论。返回 written / skipped_stale。"""
    _, max_seq = current_version(conn)
    if max_seq > cfg.version_seq:
        return "skipped_stale"  # 旧版本不得覆盖新版本结论

    version = cfg.batch_version
    with conn:
        if max_seq == cfg.version_seq:
            # 同版本重跑：幂等重写
            for t in TABLES:
                conn.execute("DELETE FROM %s WHERE version=?" % t, (version,))
            conn.execute("DELETE FROM batches WHERE version=?", (version,))
        conn.execute(
            "INSERT INTO batches(version, seq, created, config_json) VALUES (?,?,?,?)",
            (version, cfg.version_seq, time.time(), json.dumps(cfg.raw, ensure_ascii=False)))

        for p in result["pages"]:
            conn.execute(
                "INSERT INTO pages(version,page_id,status,orientation,"
                "orientation_evidence,position,edge_cost_in,edge_fit_mm,geometry_json)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (version, p["page_id"], p["status"], p["orientation"],
                 p["orientation_evidence"], p.get("position"), p.get("edge_cost_in"),
                 p.get("edge_fit_mm"), json.dumps(p["geometry"], ensure_ascii=False)))

        for c in result["conflicts"]:
            conn.execute(
                "INSERT INTO conflicts(version,page_id,neighbor_id,source_type,detail)"
                " VALUES (?,?,?,?,?)",
                (version, c["page_id"], c["neighbor_id"], c["source_type"], c["detail"]))

        for d in result["defect_pairs"]:
            conn.execute(
                "INSERT INTO defect_pairs(version,pair_id,page_a,contour_a,page_b,"
                "contour_b,similarity,residual_mm,confidence,tier,rank)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (version, d["pair_id"], d["page_a"], d["contour_a"], d["page_b"],
                 d["contour_b"], d["similarity"], d["residual_mm"], d["confidence"],
                 d["tier"], d["rank"]))

        for e in result["evidence"]:
            conn.execute(
                "INSERT INTO evidence(version,subject_type,subject_id,seq,evidence_json)"
                " VALUES (?,?,?,?,?)",
                (version, e["subject_type"], e["subject_id"], e["seq"],
                 json.dumps(e["evidence"], ensure_ascii=False)))
    return "written"


def dump_version(conn, version: str) -> dict:
    """导出某版本全部结论（用于一致性比对与接口查询）。"""
    out = {}
    for t in TABLES:
        rows = conn.execute(
            "SELECT * FROM %s WHERE version=? ORDER BY rowid" % t, (version,)).fetchall()
        out[t] = [dict(r) for r in rows]
    return out
