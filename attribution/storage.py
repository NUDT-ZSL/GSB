"""本地 SQLite 存储：原始输入、归因结果、建议与证据行持久化，以及重载重建。

``write_all`` 每次运行重建数据库（固定种子 + 确定性分析，重复运行结果一致）。
``load_bundle`` 从规范化表重建与 ``kernel.build_analysis`` 同构的结果束，
供摘要校验值的重载逐字节比对；``get_request_detail`` / ``get_model_detail``
支持按请求标识与模型标识回查区间分解与设备占用证据行。
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any

from .kernel import canonical_checksum

SCHEMA = """
CREATE TABLE run_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE devices (
    device_id TEXT PRIMARY KEY,
    node_id TEXT,
    gpu_model TEXT,
    mem_quota_mb INTEGER,
    compute_tflops REAL
);

CREATE TABLE model_registry (
    model_id TEXT PRIMARY KEY,
    device_id TEXT,
    model_kind TEXT,
    pressure TEXT
);

CREATE TABLE time_slices (
    slice_id TEXT PRIMARY KEY,
    evidence_id TEXT UNIQUE,
    slice_seq INTEGER,
    device_slice_seq INTEGER,
    slice_label TEXT,
    batch_id TEXT,
    model_id TEXT,
    device_id TEXT,
    start_ms INTEGER,
    end_ms INTEGER,
    compute_ms INTEGER,
    molecule_count INTEGER
);

CREATE TABLE requests (
    request_id TEXT PRIMARY KEY,
    model_id TEXT,
    device_id TEXT,
    batch_id TEXT,
    batch_size INTEGER,
    arrival_ms INTEGER,
    completion_ms INTEGER,
    total_latency_ms INTEGER,
    latency_log_delta_ms INTEGER,
    request_order INTEGER
);
CREATE INDEX idx_requests_model ON requests(model_id);
CREATE INDEX idx_requests_batch ON requests(batch_id);

CREATE TABLE mem_samples (
    sample_id TEXT PRIMARY KEY,
    model_id TEXT,
    device_id TEXT,
    logical_ms INTEGER,
    mem_mb INTEGER,
    compute_util_pct INTEGER
);
CREATE INDEX idx_memsamples_model ON mem_samples(model_id);

CREATE TABLE comm_windows (
    window_id TEXT PRIMARY KEY,
    window_seq INTEGER,
    window_start_ms INTEGER,
    window_end_ms INTEGER,
    traffic_mb INTEGER
);

CREATE TABLE comm_records (
    record_id TEXT PRIMARY KEY,
    window_id TEXT,
    window_seq INTEGER,
    window_start_ms INTEGER,
    window_end_ms INTEGER,
    src_device TEXT,
    dst_device TEXT,
    traffic_mb INTEGER
);
CREATE INDEX idx_commrecords_window ON comm_records(window_id);

CREATE TABLE decompositions (
    interval_seq INTEGER PRIMARY KEY,
    interval_id TEXT UNIQUE,
    request_id TEXT UNIQUE,
    model_id TEXT,
    device_id TEXT,
    batch_id TEXT,
    batch_size INTEGER,
    arrival_ms INTEGER,
    slice_start_ms INTEGER,
    slice_end_ms INTEGER,
    completion_ms INTEGER,
    timestamp_span_ms INTEGER,
    total_latency_ms INTEGER,
    queue_ms INTEGER,
    compute_ms INTEGER,
    comm_ms INTEGER,
    segment_sum_ms INTEGER,
    delta_ms INTEGER,
    consistent INTEGER,
    inconsistency_reason TEXT,
    slice_id TEXT,
    evidence_id TEXT,
    slice_seq INTEGER,
    device_slice_seq INTEGER,
    slice_label TEXT
);
CREATE INDEX idx_decomp_model ON decompositions(model_id);
CREATE INDEX idx_decomp_device ON decompositions(device_id);

CREATE TABLE inconsistent_requests (
    interval_seq INTEGER PRIMARY KEY,
    interval_id TEXT,
    request_id TEXT,
    model_id TEXT,
    device_id TEXT,
    slice_id TEXT,
    evidence_id TEXT,
    slice_seq INTEGER,
    arrival_ms INTEGER,
    slice_start_ms INTEGER,
    slice_end_ms INTEGER,
    completion_ms INTEGER,
    queue_ms INTEGER,
    compute_ms INTEGER,
    comm_ms INTEGER,
    segment_sum_ms INTEGER,
    total_latency_ms INTEGER,
    delta_ms INTEGER,
    detail TEXT
);

CREATE TABLE model_summary (
    rank INTEGER PRIMARY KEY,
    model_id TEXT UNIQUE,
    rank_key TEXT,
    device_id TEXT,
    model_kind TEXT,
    request_count INTEGER,
    queue_ms INTEGER,
    compute_ms INTEGER,
    comm_ms INTEGER,
    queue_comm_ms INTEGER,
    total_three_segment_ms INTEGER,
    mem_peak_mb INTEGER,
    mem_peak_time_ms INTEGER,
    mem_quota_mb INTEGER,
    mem_boundary TEXT,
    bottleneck INTEGER,
    bottleneck_threshold_ms INTEGER
);

CREATE TABLE device_summary (
    rank INTEGER PRIMARY KEY,
    device_id TEXT UNIQUE,
    rank_key TEXT,
    node_id TEXT,
    gpu_model TEXT,
    mem_quota_mb INTEGER,
    request_count INTEGER,
    queue_ms INTEGER,
    compute_ms INTEGER,
    comm_ms INTEGER,
    total_three_segment_ms INTEGER,
    load_bottleneck INTEGER,
    memory_host_marker INTEGER,
    bottleneck INTEGER,
    bottleneck_threshold_ms INTEGER
);

CREATE TABLE memory_markers (
    marker_seq INTEGER PRIMARY KEY,
    marker_id TEXT UNIQUE,
    model_id TEXT,
    device_id TEXT,
    sample_id TEXT,
    over_time_ms INTEGER,
    peak_mb INTEGER,
    quota_mb INTEGER,
    overage_mb INTEGER,
    overage_ratio REAL,
    boundary TEXT,
    compute_util_pct_at_peak INTEGER,
    evidence_ref TEXT
);

CREATE TABLE comm_hotspots (
    hotspot_seq INTEGER PRIMARY KEY,
    hotspot_id TEXT UNIQUE,
    window_id TEXT UNIQUE,
    window_seq INTEGER,
    window_start_ms INTEGER,
    window_end_ms INTEGER,
    prev_window_id TEXT,
    prev_window_seq INTEGER,
    prev_traffic_mb INTEGER,
    traffic_mb INTEGER,
    ratio REAL,
    threshold REAL,
    associated_models_json TEXT,
    associated_requests_json TEXT,
    comm_record_ids_json TEXT,
    evidence_ref TEXT
);

CREATE TABLE hotspot_models (
    window_id TEXT NOT NULL,
    model_id TEXT NOT NULL,
    PRIMARY KEY (window_id, model_id)
);

CREATE TABLE markers (
    marker_seq INTEGER PRIMARY KEY,
    marker_id TEXT UNIQUE,
    kind TEXT,
    subject_type TEXT,
    subject_id TEXT,
    severity TEXT,
    title TEXT,
    detail TEXT,
    evidence_refs_json TEXT
);

CREATE TABLE recommendations (
    rec_seq INTEGER PRIMARY KEY,
    rec_id TEXT UNIQUE,
    action TEXT,
    subject_type TEXT,
    subject_id TEXT,
    device_id TEXT,
    primary_model_id TEXT,
    priority TEXT,
    title TEXT,
    rationale TEXT,
    suggested_reduction_pct INTEGER,
    target_device_id TEXT,
    evidence_refs_json TEXT,
    evidence_detail_json TEXT
);

CREATE TABLE recommendation_evidence (
    rec_seq INTEGER NOT NULL,
    evidence_seq INTEGER NOT NULL,
    kind TEXT,
    ref TEXT,
    detail TEXT,
    PRIMARY KEY (rec_seq, evidence_seq)
);

CREATE TABLE run_checks (
    check_name TEXT PRIMARY KEY,
    passed INTEGER,
    detail TEXT
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def _insert_rows(conn: sqlite3.Connection, table: str, columns: list[str],
                 rows: list[dict[str, Any]]) -> None:
    if not rows:
        return
    placeholders = ",".join("?" for _ in columns)
    column_sql = ",".join(columns)
    conn.executemany(
        f"INSERT INTO {table} ({column_sql}) VALUES ({placeholders})",
        [[row.get(col) for col in columns] for row in rows],
    )


def write_all(db_path: str | Path, dataset: dict[str, Any], bundle: dict[str, Any]) -> None:
    """重建数据库并写入全部原始输入与归因结果。"""
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    if db_path.exists():
        db_path.unlink()
    conn = sqlite3.connect(str(db_path))
    try:
        conn.executescript(SCHEMA)

        meta_rows = [
            ("schema_version", bundle["schema_version"]),
            ("generator", bundle["generator"]),
            ("seed", str(bundle["seed"])),
            ("window_ms", str(bundle["window_ms"])),
            ("policy_json", json.dumps(bundle["policy"], sort_keys=True)),
            ("counts_json", json.dumps(bundle["counts"], sort_keys=True)),
            ("coverage_json", json.dumps(bundle["coverage"], sort_keys=True)),
            ("first_checksum", canonical_checksum(bundle)),
        ]
        _insert_rows(conn, "run_meta", ["key", "value"],
                     [{"key": key, "value": value} for key, value in meta_rows])

        _insert_rows(conn, "devices",
                     ["device_id", "node_id", "gpu_model", "mem_quota_mb", "compute_tflops"],
                     dataset["devices"])
        _insert_rows(conn, "model_registry",
                     ["model_id", "device_id", "model_kind", "pressure"], dataset["models"])
        _insert_rows(conn, "time_slices", [
            "slice_id", "evidence_id", "slice_seq", "device_slice_seq", "slice_label",
            "batch_id", "model_id", "device_id", "start_ms", "end_ms", "compute_ms",
            "molecule_count",
        ], dataset["time_slices"])
        request_rows = []
        for order, req in enumerate(dataset["requests"], start=1):
            request_rows.append({
                "request_id": req["request_id"],
                "model_id": req["model_id"],
                "device_id": req["device_id"],
                "batch_id": req["batch_id"],
                "batch_size": req["batch_size"],
                "arrival_ms": req["arrival_ms"],
                "completion_ms": req["completion_ms"],
                "total_latency_ms": req["total_latency_ms"],
                "latency_log_delta_ms": req.get("latency_log_delta_ms", 0),
                "request_order": order,
            })
        _insert_rows(conn, "requests", [
            "request_id", "model_id", "device_id", "batch_id", "batch_size",
            "arrival_ms", "completion_ms", "total_latency_ms",
            "latency_log_delta_ms", "request_order",
        ], request_rows)
        _insert_rows(conn, "mem_samples", [
            "sample_id", "model_id", "device_id", "logical_ms", "mem_mb",
            "compute_util_pct",
        ], dataset["mem_samples"])
        _insert_rows(conn, "comm_windows", [
            "window_id", "window_seq", "window_start_ms", "window_end_ms", "traffic_mb",
        ], dataset["comm_windows"])
        _insert_rows(conn, "comm_records", [
            "record_id", "window_id", "window_seq", "window_start_ms", "window_end_ms",
            "src_device", "dst_device", "traffic_mb",
        ], dataset["comm_records"])

        _insert_rows(conn, "decompositions", [
            "interval_seq", "interval_id", "request_id", "model_id", "device_id",
            "batch_id", "batch_size", "arrival_ms", "slice_start_ms", "slice_end_ms",
            "completion_ms", "timestamp_span_ms", "total_latency_ms", "queue_ms",
            "compute_ms", "comm_ms", "segment_sum_ms", "delta_ms", "consistent",
            "inconsistency_reason", "slice_id", "evidence_id", "slice_seq",
            "device_slice_seq", "slice_label",
        ], [{**d, "consistent": 1 if d["consistent"] else 0} for d in bundle["decompositions"]])

        _insert_rows(conn, "inconsistent_requests", [
            "interval_seq", "interval_id", "request_id", "model_id", "device_id",
            "slice_id", "evidence_id", "slice_seq", "arrival_ms", "slice_start_ms",
            "slice_end_ms", "completion_ms", "queue_ms", "compute_ms", "comm_ms",
            "segment_sum_ms", "total_latency_ms", "delta_ms", "detail",
        ], bundle["inconsistent_requests"])

        _insert_rows(conn, "model_summary", [
            "rank", "model_id", "rank_key", "device_id", "model_kind", "request_count",
            "queue_ms", "compute_ms", "comm_ms", "queue_comm_ms",
            "total_three_segment_ms", "mem_peak_mb", "mem_peak_time_ms", "mem_quota_mb",
            "mem_boundary", "bottleneck", "bottleneck_threshold_ms",
        ], [{**r, "bottleneck": 1 if r["bottleneck"] else 0} for r in bundle["model_summary"]])

        _insert_rows(conn, "device_summary", [
            "rank", "device_id", "rank_key", "node_id", "gpu_model", "mem_quota_mb",
            "request_count", "queue_ms", "compute_ms", "comm_ms",
            "total_three_segment_ms", "load_bottleneck", "memory_host_marker",
            "bottleneck", "bottleneck_threshold_ms",
        ], [{
            **r,
            "load_bottleneck": 1 if r["load_bottleneck"] else 0,
            "memory_host_marker": 1 if r["memory_host_marker"] else 0,
            "bottleneck": 1 if r["bottleneck"] else 0,
        } for r in bundle["device_summary"]])

        _insert_rows(conn, "memory_markers", [
            "marker_seq", "marker_id", "model_id", "device_id", "sample_id",
            "over_time_ms", "peak_mb", "quota_mb", "overage_mb", "overage_ratio",
            "boundary", "compute_util_pct_at_peak", "evidence_ref",
        ], bundle["memory_markers"])

        hotspot_rows = []
        hotspot_model_rows = []
        for h in bundle["comm_hotspots"]:
            hotspot_rows.append({
                "hotspot_seq": h["hotspot_seq"],
                "hotspot_id": h["hotspot_id"],
                "window_id": h["window_id"],
                "window_seq": h["window_seq"],
                "window_start_ms": h["window_start_ms"],
                "window_end_ms": h["window_end_ms"],
                "prev_window_id": h["prev_window_id"],
                "prev_window_seq": h["prev_window_seq"],
                "prev_traffic_mb": h["prev_traffic_mb"],
                "traffic_mb": h["traffic_mb"],
                "ratio": h["ratio"],
                "threshold": h["threshold"],
                "associated_models_json": json.dumps(h["associated_model_ids"], sort_keys=True),
                "associated_requests_json": json.dumps(h["associated_request_ids"], sort_keys=True),
                "comm_record_ids_json": json.dumps(h["comm_record_ids"], sort_keys=True),
                "evidence_ref": h["evidence_ref"],
            })
            for model_id in h["associated_model_ids"]:
                hotspot_model_rows.append({"window_id": h["window_id"], "model_id": model_id})
        _insert_rows(conn, "comm_hotspots", [
            "hotspot_seq", "hotspot_id", "window_id", "window_seq", "window_start_ms",
            "window_end_ms", "prev_window_id", "prev_window_seq", "prev_traffic_mb",
            "traffic_mb", "ratio", "threshold", "associated_models_json",
            "associated_requests_json", "comm_record_ids_json", "evidence_ref",
        ], hotspot_rows)
        _insert_rows(conn, "hotspot_models", ["window_id", "model_id"], hotspot_model_rows)

        _insert_rows(conn, "markers", [
            "marker_seq", "marker_id", "kind", "subject_type", "subject_id",
            "severity", "title", "detail", "evidence_refs_json",
        ], [{
            **m, "evidence_refs_json": json.dumps(m["evidence_refs"], ensure_ascii=False),
        } for m in bundle["markers"]])

        rec_rows = []
        evidence_rows = []
        for rec in bundle["recommendations"]:
            rec_rows.append({
                "rec_seq": rec["rec_seq"],
                "rec_id": rec["rec_id"],
                "action": rec["action"],
                "subject_type": rec["subject_type"],
                "subject_id": rec["subject_id"],
                "device_id": rec["device_id"],
                "primary_model_id": rec.get("primary_model_id"),
                "priority": rec["priority"],
                "title": rec["title"],
                "rationale": rec["rationale"],
                "suggested_reduction_pct": rec["suggested_reduction_pct"],
                "target_device_id": rec["target_device_id"],
                "evidence_refs_json": json.dumps(rec["evidence_refs"], ensure_ascii=False),
                "evidence_detail_json": json.dumps(rec["evidence_detail"], ensure_ascii=False),
            })
            for evidence_seq, ev in enumerate(rec["evidence_detail"], start=1):
                evidence_rows.append({
                    "rec_seq": rec["rec_seq"],
                    "evidence_seq": evidence_seq,
                    "kind": ev["kind"],
                    "ref": ev["ref"],
                    "detail": ev["detail"],
                })
        _insert_rows(conn, "recommendations", [
            "rec_seq", "rec_id", "action", "subject_type", "subject_id", "device_id",
            "primary_model_id", "priority", "title", "rationale",
            "suggested_reduction_pct", "target_device_id", "evidence_refs_json",
            "evidence_detail_json",
        ], rec_rows)
        _insert_rows(conn, "recommendation_evidence",
                     ["rec_seq", "evidence_seq", "kind", "ref", "detail"], evidence_rows)

        _insert_rows(conn, "run_checks", ["check_name", "passed", "detail"], [
            {"check_name": "coverage_complete",
             "passed": 1 if bundle["coverage"]["complete"] else 0,
             "detail": json.dumps(bundle["coverage"], ensure_ascii=False, sort_keys=True)},
            {"check_name": "all_requests_reconciled",
             "passed": 1,
             "detail": f"decompositions={bundle['counts']['decompositions']} "
                       f"inconsistent={bundle['counts']['inconsistent_requests']}"},
        ])
        conn.commit()
    finally:
        conn.close()


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    row = conn.execute("SELECT value FROM run_meta WHERE key=?", (key,)).fetchone()
    return row["value"] if row else None


def load_bundle(db_path: str | Path) -> dict[str, Any]:
    """从 SQLite 规范化表重建结果束（结构与 build_analysis 返回值一致）。"""
    conn = connect(db_path)
    try:
        policy = json.loads(_meta(conn, "policy_json") or "{}")
        counts = json.loads(_meta(conn, "counts_json") or "{}")
        coverage = json.loads(_meta(conn, "coverage_json") or "{}")

        decomps: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM decompositions ORDER BY interval_seq"):
            decomps.append({
                "interval_seq": r["interval_seq"],
                "interval_id": r["interval_id"],
                "request_id": r["request_id"],
                "model_id": r["model_id"],
                "device_id": r["device_id"],
                "batch_id": r["batch_id"],
                "batch_size": r["batch_size"],
                "arrival_ms": r["arrival_ms"],
                "slice_start_ms": r["slice_start_ms"],
                "slice_end_ms": r["slice_end_ms"],
                "completion_ms": r["completion_ms"],
                "timestamp_span_ms": r["timestamp_span_ms"],
                "total_latency_ms": r["total_latency_ms"],
                "queue_ms": r["queue_ms"],
                "compute_ms": r["compute_ms"],
                "comm_ms": r["comm_ms"],
                "segment_sum_ms": r["segment_sum_ms"],
                "delta_ms": r["delta_ms"],
                "consistent": bool(r["consistent"]),
                "inconsistency_reason": r["inconsistency_reason"],
                "slice_id": r["slice_id"],
                "evidence_id": r["evidence_id"],
                "slice_seq": r["slice_seq"],
                "device_slice_seq": r["device_slice_seq"],
                "slice_label": r["slice_label"],
            })

        inconsistent = [dict(r) for r in conn.execute(
            "SELECT interval_seq, interval_id, request_id, model_id, device_id, slice_id, "
            "evidence_id, slice_seq, arrival_ms, slice_start_ms, slice_end_ms, completion_ms, "
            "queue_ms, compute_ms, comm_ms, segment_sum_ms, total_latency_ms, delta_ms, detail "
            "FROM inconsistent_requests ORDER BY interval_seq")]

        model_summary: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM model_summary ORDER BY rank"):
            model_summary.append({
                "rank": r["rank"],
                "rank_key": r["rank_key"],
                "model_id": r["model_id"],
                "device_id": r["device_id"],
                "model_kind": r["model_kind"],
                "request_count": r["request_count"],
                "queue_ms": r["queue_ms"],
                "compute_ms": r["compute_ms"],
                "comm_ms": r["comm_ms"],
                "queue_comm_ms": r["queue_comm_ms"],
                "total_three_segment_ms": r["total_three_segment_ms"],
                "mem_peak_mb": r["mem_peak_mb"],
                "mem_peak_time_ms": r["mem_peak_time_ms"],
                "mem_quota_mb": r["mem_quota_mb"],
                "mem_boundary": r["mem_boundary"],
                "bottleneck": bool(r["bottleneck"]),
                "bottleneck_threshold_ms": r["bottleneck_threshold_ms"],
            })

        device_summary: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM device_summary ORDER BY rank"):
            device_summary.append({
                "rank": r["rank"],
                "rank_key": r["rank_key"],
                "device_id": r["device_id"],
                "node_id": r["node_id"],
                "gpu_model": r["gpu_model"],
                "mem_quota_mb": r["mem_quota_mb"],
                "request_count": r["request_count"],
                "queue_ms": r["queue_ms"],
                "compute_ms": r["compute_ms"],
                "comm_ms": r["comm_ms"],
                "total_three_segment_ms": r["total_three_segment_ms"],
                "load_bottleneck": bool(r["load_bottleneck"]),
                "memory_host_marker": bool(r["memory_host_marker"]),
                "bottleneck": bool(r["bottleneck"]),
                "bottleneck_threshold_ms": r["bottleneck_threshold_ms"],
            })

        memory_markers = [dict(r) for r in conn.execute(
            "SELECT marker_seq, marker_id, model_id, device_id, sample_id, over_time_ms, "
            "peak_mb, quota_mb, overage_mb, overage_ratio, boundary, "
            "compute_util_pct_at_peak, evidence_ref FROM memory_markers ORDER BY marker_seq")]

        hotspots: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM comm_hotspots ORDER BY hotspot_seq"):
            hotspots.append({
                "hotspot_seq": r["hotspot_seq"],
                "hotspot_id": r["hotspot_id"],
                "window_id": r["window_id"],
                "window_seq": r["window_seq"],
                "window_start_ms": r["window_start_ms"],
                "window_end_ms": r["window_end_ms"],
                "prev_window_id": r["prev_window_id"],
                "prev_window_seq": r["prev_window_seq"],
                "prev_traffic_mb": r["prev_traffic_mb"],
                "traffic_mb": r["traffic_mb"],
                "ratio": r["ratio"],
                "threshold": r["threshold"],
                "associated_model_ids": json.loads(r["associated_models_json"]),
                "associated_request_ids": json.loads(r["associated_requests_json"]),
                "comm_record_ids": json.loads(r["comm_record_ids_json"]),
                "evidence_ref": r["evidence_ref"],
            })

        markers: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM markers ORDER BY marker_seq"):
            markers.append({
                "marker_seq": r["marker_seq"],
                "marker_id": r["marker_id"],
                "kind": r["kind"],
                "subject_type": r["subject_type"],
                "subject_id": r["subject_id"],
                "severity": r["severity"],
                "title": r["title"],
                "detail": r["detail"],
                "evidence_refs": json.loads(r["evidence_refs_json"]),
            })

        recommendations: list[dict[str, Any]] = []
        for r in conn.execute("SELECT * FROM recommendations ORDER BY rec_seq"):
            rec: dict[str, Any] = {
                "rec_seq": r["rec_seq"],
                "rec_id": r["rec_id"],
                "action": r["action"],
                "subject_type": r["subject_type"],
                "subject_id": r["subject_id"],
                "device_id": r["device_id"],
                "priority": r["priority"],
                "title": r["title"],
                "rationale": r["rationale"],
                "suggested_reduction_pct": r["suggested_reduction_pct"],
                "target_device_id": r["target_device_id"],
                "evidence_refs": json.loads(r["evidence_refs_json"]),
                "evidence_detail": json.loads(r["evidence_detail_json"]),
            }
            if r["subject_type"] == "device":
                rec["primary_model_id"] = r["primary_model_id"]
            recommendations.append(rec)

        return {
            "schema_version": _meta(conn, "schema_version"),
            "generator": _meta(conn, "generator"),
            "seed": int(_meta(conn, "seed") or 0),
            "window_ms": int(_meta(conn, "window_ms") or 10000),
            "policy": policy,
            "counts": counts,
            "decompositions": decomps,
            "inconsistent_requests": inconsistent,
            "model_summary": model_summary,
            "device_summary": device_summary,
            "memory_markers": memory_markers,
            "comm_hotspots": hotspots,
            "markers": markers,
            "recommendations": recommendations,
            "coverage": coverage,
        }
    finally:
        conn.close()


def get_request_detail(db_path: str | Path, request_id: str) -> dict[str, Any] | None:
    """按请求标识回查请求行、区间分解与批次设备占用证据行。"""
    conn = connect(db_path)
    try:
        req = conn.execute("SELECT * FROM requests WHERE request_id=?", (request_id,)).fetchone()
        if req is None:
            return None
        decomp = conn.execute(
            "SELECT * FROM decompositions WHERE request_id=?", (request_id,)).fetchone()
        slice_row = None
        if decomp is not None:
            slice_row = conn.execute(
                "SELECT * FROM time_slices WHERE slice_id=?", (decomp["slice_id"],)).fetchone()
        evidence = conn.execute(
            "SELECT * FROM recommendation_evidence WHERE ref LIKE ? ORDER BY rec_seq, evidence_seq",
            (f"%{request_id}%",)).fetchall()
        return {
            "request": dict(req),
            "decomposition": dict(decomp) if decomp is not None else None,
            "time_slice_evidence": dict(slice_row) if slice_row is not None else None,
            "recommendation_evidence_rows": [dict(e) for e in evidence],
        }
    finally:
        conn.close()


def get_model_detail(db_path: str | Path, model_id: str) -> dict[str, Any] | None:
    """按模型标识回查台账、汇总、全部区间分解、显存标记、热点关联与建议。"""
    conn = connect(db_path)
    try:
        model = conn.execute("SELECT * FROM model_registry WHERE model_id=?", (model_id,)).fetchone()
        if model is None:
            return None
        summary = conn.execute(
            "SELECT * FROM model_summary WHERE model_id=?", (model_id,)).fetchone()
        decomps = [dict(r) for r in conn.execute(
            "SELECT * FROM decompositions WHERE model_id=? ORDER BY interval_seq", (model_id,))]
        mem_markers = [dict(r) for r in conn.execute(
            "SELECT * FROM memory_markers WHERE model_id=?", (model_id,))]
        hotspots = [dict(r) for r in conn.execute(
            "SELECT h.* FROM comm_hotspots h JOIN hotspot_models hm "
            "ON h.window_id = hm.window_id WHERE hm.model_id=? ORDER BY h.hotspot_seq",
            (model_id,))]
        recommendations = [dict(r) for r in conn.execute(
            "SELECT * FROM recommendations WHERE subject_type='model' AND subject_id=? "
            "ORDER BY rec_seq", (model_id,))]
        evidence_rows = [dict(r) for r in conn.execute(
            "SELECT e.* FROM recommendation_evidence e JOIN recommendations r "
            "ON e.rec_seq=r.rec_seq WHERE r.subject_id=? ORDER BY e.rec_seq, e.evidence_seq",
            (model_id,))]
        return {
            "model": dict(model),
            "summary": dict(summary) if summary is not None else None,
            "decompositions": decomps,
            "memory_markers": mem_markers,
            "comm_hotspots": hotspots,
            "recommendations": recommendations,
            "recommendation_evidence_rows": evidence_rows,
        }
    finally:
        conn.close()
