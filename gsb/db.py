"""把作业、节点、存储卷与事件状态持久化到 SQLite；重跑同一事件流得到相同内容。"""
from __future__ import annotations

import json
import os
import sqlite3

SCHEMA = """
CREATE TABLE jobs (
    job_id TEXT PRIMARY KEY,
    shard_id TEXT NOT NULL,
    season TEXT NOT NULL,
    ra_min REAL, ra_max REAL, dec_min REAL, dec_max REAL,
    size_gb REAL,
    cpu_mc INTEGER, mem_mib INTEGER, priority INTEGER,
    volumes TEXT,
    submit_tick INTEGER, duration INTEGER, manifest_index INTEGER,
    status TEXT,
    source_version TEXT, source_path TEXT, source_line INTEGER
);
CREATE TABLE field_provenance (
    job_id TEXT, field TEXT,
    source_version TEXT, source_path TEXT, source_line INTEGER
);
CREATE TABLE nodes (
    name TEXT PRIMARY KEY,
    cores_mc INTEGER, mem_mib INTEGER,
    labels TEXT, volumes TEXT, up INTEGER
);
CREATE TABLE volumes (
    name TEXT PRIMARY KEY,
    gateway TEXT, max_attachments INTEGER, bound INTEGER
);
CREATE TABLE events (
    tick INTEGER, seq INTEGER, type TEXT, target TEXT
);
CREATE TABLE admissions (
    tick INTEGER, job_id TEXT, node TEXT, queue_position INTEGER
);
CREATE TABLE rejections (
    tick INTEGER, job_id TEXT, category TEXT
);
CREATE TABLE reallocations (
    job_id TEXT, tick_evicted INTEGER, from_node TEXT, cause TEXT,
    tick_reallocated INTEGER, to_node TEXT, conclusion TEXT
);
CREATE TABLE occupancy (
    tick INTEGER, node TEXT, used_cores_mc INTEGER, used_mem_mib INTEGER
);
CREATE TABLE volume_occupancy (
    tick INTEGER, volume TEXT, used INTEGER
);
"""


def persist(db_path, jobs, nodes, volumes, events, state, tick_logs):
    if os.path.exists(db_path):
        os.remove(db_path)
    parent = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(parent, exist_ok=True)
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(SCHEMA)
        for job in jobs:
            prov = job.provenance.get("shard_id")
            conn.execute(
                "INSERT INTO jobs VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (
                    job.job_id, job.shard_id, job.season,
                    job.ra_min, job.ra_max, job.dec_min, job.dec_max,
                    job.size_gb, job.cpu_mc, job.mem_mib, job.priority,
                    json.dumps(list(job.volumes), ensure_ascii=False),
                    job.submit_tick, job.duration, job.index,
                    state.status[job.job_id],
                    prov.version, prov.path, prov.line,
                ),
            )
            for field_name in sorted(job.provenance):
                src = job.provenance[field_name]
                conn.execute(
                    "INSERT INTO field_provenance VALUES (?,?,?,?,?)",
                    (job.job_id, field_name, src.version, src.path, src.line),
                )
        for node in nodes:
            conn.execute(
                "INSERT INTO nodes VALUES (?,?,?,?,?,?)",
                (
                    node.name, node.cores_mc, node.mem_mib,
                    json.dumps(node.labels, ensure_ascii=False, sort_keys=True),
                    json.dumps(list(node.volumes), ensure_ascii=False),
                    1 if state.node_up[node.name] else 0,
                ),
            )
        for volume in volumes:
            conn.execute(
                "INSERT INTO volumes VALUES (?,?,?,?)",
                (
                    volume.name, volume.gateway, volume.max_attachments,
                    1 if state.vol_bound[volume.name] else 0,
                ),
            )
        for seq, event in enumerate(events):
            conn.execute(
                "INSERT INTO events VALUES (?,?,?,?)",
                (event["tick"], seq, event["type"], event["target"]),
            )
        for tick in sorted(tick_logs):
            log = tick_logs[tick]
            positions = {
                entry["job_id"]: entry["position"] for entry in log["queue"]
            }
            for entry in log["admitted"]:
                conn.execute(
                    "INSERT INTO admissions VALUES (?,?,?,?)",
                    (
                        tick, entry["job_id"], entry["node"],
                        positions.get(entry["job_id"]),
                    ),
                )
            for entry in log["rejections"]:
                conn.execute(
                    "INSERT INTO rejections VALUES (?,?,?)",
                    (tick, entry["job_id"], entry["category"]),
                )
            for node_name, used in log["occupancy"].items():
                conn.execute(
                    "INSERT INTO occupancy VALUES (?,?,?,?)",
                    (tick, node_name, used["cores_mc"], used["mem_mib"]),
                )
            for vol_name, used in log["volume_usage"].items():
                conn.execute(
                    "INSERT INTO volume_occupancy VALUES (?,?,?)",
                    (tick, vol_name, used),
                )
        for record in state.reallocations:
            conn.execute(
                "INSERT INTO reallocations VALUES (?,?,?,?,?,?,?)",
                (
                    record["job_id"], record["tick_evicted"], record["from_node"],
                    record["cause"], record["tick_reallocated"], record["to_node"],
                    record["conclusion"],
                ),
            )
        conn.commit()
    finally:
        conn.close()
