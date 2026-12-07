"""SQLite 持久化与快照版本管理（业务要求 6）。

版本语义：每个 (store_id, session_id) 的每次输入变化生成一个不可变 snapshot
版本；新版本与全部明细行在同一个显式事务内写入，旧版本 is_current=0 但明细
完整保留，可按 session/batch/version 对照回查。输入指纹一致的重跑不新建版本。
"""

from __future__ import annotations

import hashlib
import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from . import SCHEMA_VERSION
from .config import AppConfig
from .interests import SessionInterest
from .models import LoadError
from .recall import RecallResult
from .constraints import RerankResult


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT NOT NULL,
    store_id TEXT NOT NULL,
    seed INTEGER,
    config_hash TEXT,
    created_at TEXT NOT NULL,
    PRIMARY KEY (batch_id, store_id)
);

CREATE TABLE IF NOT EXISTS load_errors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    store_id TEXT NOT NULL,
    error_code TEXT NOT NULL,
    record_type TEXT NOT NULL,
    record_id TEXT NOT NULL,
    message TEXT NOT NULL,
    raw_json TEXT,
    created_at TEXT NOT NULL,
    UNIQUE (batch_id, store_id, error_code, record_id)
);

CREATE TABLE IF NOT EXISTS snapshots (
    snapshot_id TEXT PRIMARY KEY,
    store_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    input_fingerprint TEXT NOT NULL,
    event_count INTEGER NOT NULL,
    is_current INTEGER NOT NULL DEFAULT 1,
    parent_snapshot_id TEXT,
    created_at TEXT NOT NULL,
    dominant_sequence_json TEXT NOT NULL,
    interest_summary_json TEXT NOT NULL,
    UNIQUE (store_id, session_id, version)
);
CREATE INDEX IF NOT EXISTS idx_snap_session ON snapshots(store_id, session_id);
CREATE INDEX IF NOT EXISTS idx_snap_batch ON snapshots(batch_id, store_id);
CREATE INDEX IF NOT EXISTS idx_snap_current ON snapshots(store_id, session_id, is_current);

CREATE TABLE IF NOT EXISTS topic_interest (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    topic_id TEXT NOT NULL,
    score REAL NOT NULL,
    share REAL NOT NULL,
    rank INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, topic_id)
);

CREATE TABLE IF NOT EXISTS product_interest (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    product_name TEXT,
    category TEXT,
    score REAL NOT NULL,
    rank INTEGER NOT NULL,
    PRIMARY KEY (snapshot_id, product_id)
);

CREATE TABLE IF NOT EXISTS transition_events (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    event_id TEXT,
    event_topic TEXT,
    dominant_topic TEXT NOT NULL,
    prev_dominant_topic TEXT,
    switched INTEGER NOT NULL,
    incoming_edge_cos REAL,
    PRIMARY KEY (snapshot_id, seq)
);

CREATE TABLE IF NOT EXISTS recall_candidates (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    rec_rank INTEGER NOT NULL,
    product_id TEXT NOT NULL,
    product_name TEXT,
    category TEXT,
    primary_topic TEXT,
    topic_tags_json TEXT,
    contributing_topics_json TEXT,
    topic_scores_json TEXT,
    recall_score REAL NOT NULL,
    sources_json TEXT,
    PRIMARY KEY (snapshot_id, product_id)
);

CREATE TABLE IF NOT EXISTS constraint_checks (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    cap_ok INTEGER NOT NULL,
    conflict_ok INTEGER NOT NULL,
    eye_score REAL NOT NULL,
    cap_slack REAL NOT NULL,
    feasibility_score REAL NOT NULL,
    feasible INTEGER NOT NULL,
    violation_rule TEXT,
    conflict_object TEXT,
    detail TEXT,
    PRIMARY KEY (snapshot_id, product_id, position_id)
);

CREATE TABLE IF NOT EXISTS recommendations (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    rec_rank INTEGER NOT NULL,
    product_id TEXT NOT NULL,
    product_name TEXT,
    category TEXT,
    topic_id TEXT,
    contributing_topics_json TEXT,
    assigned_position_id TEXT NOT NULL,
    position_zone_topic TEXT,
    position_primary_category TEXT,
    layer_height_cm REAL,
    eye_height_cm REAL,
    eye_score REAL,
    occupancy_before INTEGER,
    capacity_max INTEGER,
    remaining_slots INTEGER,
    interest_score REAL NOT NULL,
    interest_norm REAL NOT NULL,
    feasibility_score REAL NOT NULL,
    final_score REAL NOT NULL,
    action TEXT,
    rank_basis TEXT,
    PRIMARY KEY (snapshot_id, rec_rank)
);

CREATE TABLE IF NOT EXISTS recommendation_evidence (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    evidence_rank INTEGER NOT NULL,
    event_seq INTEGER NOT NULL,
    event_id TEXT,
    event_type TEXT,
    dwell_seconds REAL,
    dwell_weight REAL,
    click_multiplier REAL,
    topic_id TEXT,
    similarity REAL,
    incident_edge_cos REAL,
    is_stream_boundary INTEGER,
    is_transition_entry INTEGER,
    is_dominant_switch INTEGER,
    transition_contribution REAL,
    contribution REAL NOT NULL,
    topic_scopes_json TEXT,
    PRIMARY KEY (snapshot_id, product_id, evidence_rank)
);

CREATE TABLE IF NOT EXISTS excluded_candidates (
    snapshot_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    product_name TEXT,
    category TEXT,
    recall_rank INTEGER,
    recall_score REAL,
    excluded_rules_json TEXT,
    conflict_objects_json TEXT,
    reason_summary TEXT,
    PRIMARY KEY (snapshot_id, product_id)
);

CREATE TABLE IF NOT EXISTS ground_truth_sequence (
    batch_id TEXT NOT NULL,
    store_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    true_topic TEXT NOT NULL,
    event_topic TEXT,
    switched_marker INTEGER NOT NULL,
    PRIMARY KEY (batch_id, store_id, session_id, seq)
);

CREATE TABLE IF NOT EXISTS position_rules (
    batch_id TEXT NOT NULL,
    store_id TEXT NOT NULL,
    position_id TEXT NOT NULL,
    zone_topic TEXT,
    primary_category TEXT,
    layer_height_cm REAL,
    eye_height_cm REAL,
    left_category TEXT,
    right_category TEXT,
    adjacent_categories_json TEXT,
    capacity_max INTEGER,
    registered_product_count INTEGER,
    PRIMARY KEY (batch_id, store_id, position_id)
);

CREATE TABLE IF NOT EXISTS product_catalog (
    batch_id TEXT NOT NULL,
    store_id TEXT NOT NULL,
    product_id TEXT NOT NULL,
    name TEXT,
    category TEXT,
    topic_tags_json TEXT,
    position_id TEXT,
    PRIMARY KEY (batch_id, store_id, product_id)
);
"""


@dataclass
class SnapshotSaveResult:
    session_id: str
    snapshot_id: str
    version: int
    status: str
    event_count: int
    fingerprint: str


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_schema(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.execute(
        "INSERT OR IGNORE INTO meta(key, value) VALUES('schema_version', ?)",
        (str(SCHEMA_VERSION),),
    )


def fingerprint_events(interest: SessionInterest) -> str:
    canonical = [
        [
            e.event_id,
            e.seq,
            e.product_id,
            e.event_type,
            e.timestamp,
            round(float(e.dwell_seconds), 6),
        ]
        for e in interest.events
    ]
    blob = json.dumps(canonical, ensure_ascii=False, sort_keys=True).encode("utf-8")
    return hashlib.sha256(blob).hexdigest()


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def save_batch_registry(conn: sqlite3.Connection, cfg: AppConfig) -> None:
    conn.execute(
        """
        INSERT INTO batches(batch_id, store_id, seed, config_hash, created_at)
        VALUES (?, ?, ?, ?, ?)
        ON CONFLICT(batch_id, store_id) DO UPDATE SET
            seed=excluded.seed,
            config_hash=excluded.config_hash,
            created_at=excluded.created_at
        """,
        (cfg.batch_id, cfg.store_id, cfg.seed, cfg.config_hash, now_iso()),
    )


def save_load_errors(conn: sqlite3.Connection, cfg: AppConfig, errors: list[LoadError]) -> int:
    count = 0
    for error in errors:
        row = error.to_row(cfg.batch_id, cfg.store_id)
        cur = conn.execute(
            """
            INSERT OR IGNORE INTO load_errors
                (batch_id, store_id, error_code, record_type, record_id, message,
                 raw_json, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                row["batch_id"], row["store_id"], row["error_code"], row["record_type"],
                row["record_id"], row["message"], row["raw_json"], now_iso(),
            ),
        )
        count += int(cur.rowcount or 0)
    return count


def save_ground_truth(
    conn: sqlite3.Connection, cfg: AppConfig, ground_truth: dict[str, Any]
) -> int:
    sessions = ground_truth.get("sessions", {}) if ground_truth else {}
    count = 0
    for sid, gt in sessions.items():
        for point in gt.get("true_dominant_sequence", []):
            conn.execute(
                """
                INSERT OR IGNORE INTO ground_truth_sequence
                    (batch_id, store_id, session_id, seq, true_topic, event_topic,
                     switched_marker)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    cfg.batch_id, cfg.store_id, sid, int(point["seq"]),
                    point["dominant_topic"], point.get("event_topic"),
                    1 if point.get("switched") else 0,
                ),
            )
            count += 1
    return count


def save_catalog(conn: sqlite3.Connection, cfg: AppConfig, dataset) -> None:
    """把陈列位约束清单与活动商品目录整体写入 SQLite（按批次+门店 upsert）。"""
    occupancy = dataset.occupancy()
    conn.execute("BEGIN IMMEDIATE")
    try:
        for pos in dataset.positions.values():
            conn.execute(
                """
                INSERT INTO position_rules
                    (batch_id, store_id, position_id, zone_topic, primary_category,
                     layer_height_cm, eye_height_cm, left_category, right_category,
                     adjacent_categories_json, capacity_max, registered_product_count)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id, store_id, position_id) DO UPDATE SET
                    zone_topic=excluded.zone_topic,
                    primary_category=excluded.primary_category,
                    layer_height_cm=excluded.layer_height_cm,
                    eye_height_cm=excluded.eye_height_cm,
                    left_category=excluded.left_category,
                    right_category=excluded.right_category,
                    adjacent_categories_json=excluded.adjacent_categories_json,
                    capacity_max=excluded.capacity_max,
                    registered_product_count=excluded.registered_product_count
                """,
                (
                    cfg.batch_id, cfg.store_id, pos.position_id, pos.zone_topic,
                    pos.primary_category, pos.layer_height_cm, pos.eye_height_cm,
                    pos.left_category, pos.right_category,
                    json.dumps(pos.adjacent_categories, ensure_ascii=False),
                    pos.capacity_max, occupancy.get(pos.position_id, 0),
                ),
            )
        for product in dataset.products.values():
            conn.execute(
                """
                INSERT INTO product_catalog
                    (batch_id, store_id, product_id, name, category,
                     topic_tags_json, position_id)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(batch_id, store_id, product_id) DO UPDATE SET
                    name=excluded.name, category=excluded.category,
                    topic_tags_json=excluded.topic_tags_json,
                    position_id=excluded.position_id
                """,
                (
                    cfg.batch_id, cfg.store_id, product.product_id, product.name,
                    product.category,
                    json.dumps(product.topic_tags, ensure_ascii=False),
                    product.position_id,
                ),
            )
        conn.execute("COMMIT")
    except Exception:
        conn.execute("ROLLBACK")
        raise


def save_snapshot(
    conn: sqlite3.Connection,
    cfg: AppConfig,
    interest: SessionInterest,
    recall: RecallResult,
    rerank: RerankResult,
) -> SnapshotSaveResult:
    sid = interest.session_id
    event_fp = fingerprint_events(interest)
    fp = hashlib.sha256(
        f"{event_fp}|config={cfg.config_hash}".encode("utf-8")
    ).hexdigest()
    now = now_iso()

    conn.execute("BEGIN IMMEDIATE")
    try:
        current = conn.execute(
            """
            SELECT snapshot_id, version, input_fingerprint FROM snapshots
            WHERE store_id=? AND session_id=? AND is_current=1
            """,
            (cfg.store_id, sid),
        ).fetchone()

        if current is not None and current["input_fingerprint"] == fp:
            conn.execute("COMMIT")
            return SnapshotSaveResult(
                session_id=sid,
                snapshot_id=current["snapshot_id"],
                version=int(current["version"]),
                status="unchanged",
                event_count=len(interest.events),
                fingerprint=fp,
            )

        version_row = conn.execute(
            "SELECT COALESCE(MAX(version), 0) + 1 AS v FROM snapshots "
            "WHERE store_id=? AND session_id=?",
            (cfg.store_id, sid),
        ).fetchone()
        version = int(version_row["v"])
        snapshot_id = f"SNAP-{cfg.store_id}-{sid}-v{version}"
        parent_id = current["snapshot_id"] if current is not None else None

        if current is not None:
            conn.execute(
                "UPDATE snapshots SET is_current=0 WHERE snapshot_id=?",
                (current["snapshot_id"],),
            )

        summary = interest.to_summary()
        conn.execute(
            """
            INSERT INTO snapshots
                (snapshot_id, store_id, session_id, batch_id, version, input_fingerprint,
                 event_count, is_current, parent_snapshot_id, created_at,
                 dominant_sequence_json, interest_summary_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)
            """,
            (
                snapshot_id, cfg.store_id, sid, cfg.batch_id, version, fp,
                len(interest.events), parent_id, now,
                json.dumps(summary["dominant_sequence"], ensure_ascii=False),
                json.dumps(summary, ensure_ascii=False),
            ),
        )

        for rank, topic in enumerate(interest.ranked_topics, start=1):
            conn.execute(
                "INSERT INTO topic_interest"
                "(snapshot_id, session_id, topic_id, score, share, rank) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                (snapshot_id, sid, topic, interest.topic_scores[topic],
                 interest.topic_shares[topic], rank),
            )

        product_names = {
            cand.product.product_id: (cand.product.name, cand.product.category)
            for cand in recall.candidates
        }
        for rank, (pid, score) in enumerate(interest.ranked_products, start=1):
            name, category = product_names.get(pid, (pid, ""))
            conn.execute(
                "INSERT INTO product_interest"
                "(snapshot_id, session_id, product_id, product_name, category, score, rank) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (snapshot_id, sid, pid, name, category, score, rank),
            )

        edge_cos_in: dict[int, float] = {edge.seq_b: edge.cosine for edge in recall.edges}
        for point in interest.dominant_sequence:
            conn.execute(
                """
                INSERT INTO transition_events
                    (snapshot_id, session_id, seq, event_id, event_topic, dominant_topic,
                     prev_dominant_topic, switched, incoming_edge_cos)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id, sid, point.seq, point.event_id, point.event_topic,
                    point.dominant_topic, point.prev_dominant_topic,
                    1 if point.switched else 0, edge_cos_in.get(point.seq),
                ),
            )

        for cand in recall.candidates:
            conn.execute(
                """
                INSERT INTO recall_candidates
                    (snapshot_id, session_id, rec_rank, product_id, product_name, category,
                     primary_topic, topic_tags_json, contributing_topics_json,
                     topic_scores_json, recall_score, sources_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id, sid, cand.rec_rank, cand.product.product_id,
                    cand.product.name, cand.product.category, cand.product.primary_topic,
                    json.dumps(cand.product.topic_tags, ensure_ascii=False),
                    json.dumps(cand.contributing_topics, ensure_ascii=False),
                    json.dumps(cand.topic_scores, ensure_ascii=False, sort_keys=True),
                    cand.recall_score,
                    json.dumps([source.to_dict() for source in cand.sources],
                               ensure_ascii=False),
                ),
            )

        for check in rerank.checks:
            row = check.to_row(snapshot_id, sid)
            conn.execute(
                """
                INSERT INTO constraint_checks
                    (snapshot_id, session_id, product_id, position_id, cap_ok, conflict_ok,
                     eye_score, cap_slack, feasibility_score, feasible, violation_rule,
                     conflict_object, detail)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    row["snapshot_id"], row["session_id"], row["product_id"],
                    row["position_id"], row["cap_ok"], row["conflict_ok"],
                    row["eye_score"], row["cap_slack"], row["feasibility_score"],
                    row["feasible"], row["violation_rule"], row["conflict_object"],
                    row["detail"],
                ),
            )

        for rec in rerank.recommendations:
            record = rec.to_record()
            conn.execute(
                """
                INSERT INTO recommendations
                    (snapshot_id, session_id, rec_rank, product_id, product_name, category,
                     topic_id, contributing_topics_json, assigned_position_id,
                     position_zone_topic, position_primary_category, layer_height_cm,
                     eye_height_cm, eye_score, occupancy_before, capacity_max,
                     remaining_slots, interest_score, interest_norm, feasibility_score,
                     final_score, action, rank_basis)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id, sid, rec.final_rank, rec.candidate.product.product_id,
                    rec.candidate.product.name, rec.candidate.product.category,
                    rec.candidate.product.primary_topic,
                    json.dumps(rec.candidate.contributing_topics, ensure_ascii=False),
                    rec.position.position_id, rec.position.zone_topic,
                    rec.position.primary_category, rec.position.layer_height_cm,
                    rec.position.eye_height_cm, record["eye_score"],
                    rec.pair_check.occupancy_before, rec.pair_check.capacity_max,
                    rec.pair_check.remaining, rec.candidate.recall_score,
                    rec.interest_norm, rec.feasibility_score, rec.final_score,
                    rec.action, rec.rank_basis,
                ),
            )
            for ev in rec.candidate.evidence:
                conn.execute(
                    """
                    INSERT INTO recommendation_evidence
                        (snapshot_id, session_id, product_id, evidence_rank, event_seq,
                         event_id, event_type, dwell_seconds, dwell_weight,
                         click_multiplier, topic_id, similarity, incident_edge_cos,
                         is_stream_boundary, is_transition_entry, is_dominant_switch,
                         transition_contribution, contribution, topic_scopes_json)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        snapshot_id, sid, rec.candidate.product.product_id,
                        ev.evidence_rank, ev.event_seq, ev.event_id, ev.event_type,
                        ev.dwell_seconds, ev.dwell_weight, ev.click_multiplier,
                        ev.topic_id, ev.similarity, ev.incident_edge_cos,
                        1 if ev.is_stream_boundary else 0,
                        1 if ev.is_transition_entry else 0,
                        1 if ev.is_dominant_switch else 0,
                        ev.transition_contribution, ev.contribution,
                        json.dumps(ev.topic_scopes, ensure_ascii=False),
                    ),
                )

        for excluded in rerank.excluded:
            conn.execute(
                """
                INSERT INTO excluded_candidates
                    (snapshot_id, session_id, product_id, product_name, category,
                     recall_rank, recall_score, excluded_rules_json,
                     conflict_objects_json, reason_summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_id, sid, excluded.candidate.product.product_id,
                    excluded.candidate.product.name, excluded.candidate.product.category,
                    excluded.candidate.rec_rank, excluded.candidate.recall_score,
                    json.dumps(excluded.rules, ensure_ascii=False),
                    json.dumps(excluded.conflict_objects, ensure_ascii=False),
                    excluded.reason_summary,
                ),
            )

        conn.execute("COMMIT")
        return SnapshotSaveResult(
            session_id=sid,
            snapshot_id=snapshot_id,
            version=version,
            status="created",
            event_count=len(interest.events),
            fingerprint=fp,
        )
    except Exception:
        conn.execute("ROLLBACK")
        raise


def list_snapshots(
    conn: sqlite3.Connection,
    *,
    session_id: str | None = None,
    batch_id: str | None = None,
    store_id: str | None = None,
) -> list[sqlite3.Row]:
    sql = "SELECT * FROM snapshots WHERE 1=1"
    params: list[Any] = []
    if session_id:
        sql += " AND session_id=?"
        params.append(session_id)
    if batch_id:
        sql += " AND batch_id=?"
        params.append(batch_id)
    if store_id:
        sql += " AND store_id=?"
        params.append(store_id)
    sql += " ORDER BY session_id, version"
    return conn.execute(sql, params).fetchall()


def get_snapshot(
    conn: sqlite3.Connection,
    session_id: str,
    *,
    batch_id: str | None = None,
    store_id: str | None = None,
    version: int | None = None,
) -> sqlite3.Row | None:
    if version is not None:
        sql = "SELECT * FROM snapshots WHERE session_id=? AND version=?"
        params: list[Any] = [session_id, version]
    else:
        sql = "SELECT * FROM snapshots WHERE session_id=? AND is_current=1"
        params = [session_id]
    if batch_id:
        sql += " AND batch_id=?"
        params.append(batch_id)
    if store_id:
        sql += " AND store_id=?"
        params.append(store_id)
    return conn.execute(sql + " ORDER BY version DESC LIMIT 1", params).fetchone()


def fetch_evidence(
    conn: sqlite3.Connection, snapshot_id: str, product_id: str,
    limit: int | None = None,
) -> list[sqlite3.Row]:
    rows = conn.execute(
        "SELECT * FROM recommendation_evidence "
        "WHERE snapshot_id=? AND product_id=? ORDER BY evidence_rank ASC",
        (snapshot_id, product_id),
    ).fetchall()
    return rows[:limit] if limit else rows


def fetch_recommendations(conn: sqlite3.Connection, snapshot_id: str) -> list[sqlite3.Row]:
    return conn.execute(
        "SELECT * FROM recommendations WHERE snapshot_id=? ORDER BY rec_rank",
        (snapshot_id,),
    ).fetchall()
