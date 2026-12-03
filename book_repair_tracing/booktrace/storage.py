from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable

from .config import DB_PATH, SEED, TARGET_PAGE_ID, ensure_directories
from .features import _json_default

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    created_at TEXT NOT NULL,
    seed INTEGER NOT NULL,
    target_page_id TEXT NOT NULL,
    dataset_fingerprint_v1 TEXT,
    dataset_fingerprint_v2 TEXT,
    dataset_counts_json TEXT NOT NULL,
    config_json TEXT NOT NULL,
    report_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS influence_records (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    version TEXT NOT NULL,
    rank INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    source_id TEXT,
    source_name TEXT,
    sample_label TEXT,
    influence_delta REAL,
    abs_influence REAL,
    p_water_full REAL,
    p_water_leave_one_out REAL,
    direction TEXT,
    is_dominant INTEGER,
    dominant_threshold REAL,
    loo_predicted_label TEXT,
    loo_flips_target_label INTEGER,
    constructed_single_removal_flip INTEGER,
    truth_rank INTEGER,
    truth_oracle_delta REAL,
    UNIQUE(batch_id, version, sample_id)
);

CREATE TABLE IF NOT EXISTS holdout_predictions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    version TEXT NOT NULL,
    page_id TEXT NOT NULL,
    true_label TEXT,
    predicted_label TEXT,
    correct INTEGER,
    confidence REAL,
    probabilities_json TEXT NOT NULL,
    UNIQUE(batch_id, version, page_id)
);

CREATE TABLE IF NOT EXISTS cooccurrence_pairs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    version TEXT NOT NULL,
    pair_rank INTEGER NOT NULL,
    cluster_id TEXT,
    sample_id_a TEXT NOT NULL,
    sample_id_b TEXT NOT NULL,
    source_id_a TEXT,
    source_id_b TEXT,
    interaction_delta REAL,
    joint_removal_change REAL,
    separate_removal_change_sum REAL,
    cooccurrence_score REAL,
    exceeds_threshold INTEGER,
    pair_removal_flips_target INTEGER,
    cannot_remove_together INTEGER,
    p_water_without_both REAL
);

CREATE TABLE IF NOT EXISTS cooccurrence_clusters (
    batch_id TEXT NOT NULL,
    version TEXT NOT NULL,
    cluster_id TEXT NOT NULL,
    cluster_rank INTEGER NOT NULL,
    threshold REAL NOT NULL,
    member_count INTEGER NOT NULL,
    member_ids_json TEXT NOT NULL,
    members_json TEXT NOT NULL,
    high_pair_count INTEGER NOT NULL,
    forbidden_pair_count INTEGER NOT NULL,
    max_cooccurrence_score REAL NOT NULL,
    forbidden_pairs_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, version, cluster_id)
);

CREATE TABLE IF NOT EXISTS flip_attribution (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    attribution_rank INTEGER NOT NULL,
    sample_id TEXT NOT NULL,
    component TEXT NOT NULL,
    source_id TEXT,
    source_name TEXT,
    sample_label TEXT,
    influence_delta_v1 REAL,
    influence_delta_v2 REAL,
    raw_loo_contribution REAL,
    collective_stage_effect REAL,
    allocated_contribution REAL,
    abs_allocated_contribution REAL,
    is_top_contributor INTEGER,
    direction TEXT
);

CREATE TABLE IF NOT EXISTS query_conclusions (
    batch_id TEXT NOT NULL,
    page_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    target_true_label TEXT,
    predicted_label_v1 TEXT,
    predicted_label_v2 TEXT,
    water_probability_v1 REAL,
    water_probability_v2 REAL,
    flipped INTEGER,
    recommendation TEXT,
    diagnostic_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, page_id)
);

CREATE INDEX IF NOT EXISTS idx_influence_batch_version_rank
    ON influence_records(batch_id, version, rank);
CREATE INDEX IF NOT EXISTS idx_pairs_batch_version_rank
    ON cooccurrence_pairs(batch_id, version, pair_rank);
CREATE INDEX IF NOT EXISTS idx_attribution_batch_rank
    ON flip_attribution(batch_id, attribution_rank);
CREATE INDEX IF NOT EXISTS idx_query_batch_page
    ON query_conclusions(batch_id, page_id);
"""


def connect(db_path: Path | str = DB_PATH) -> sqlite3.Connection:
    ensure_directories()
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.commit()


def fingerprint_version(records: list[dict[str, Any]]) -> str:
    digest = hashlib.sha256()
    for record in sorted(records, key=lambda item: item["page_id"]):
        payload = {
            "page_id": record["page_id"],
            "label": record["label"],
            "source_id": record["source_id"],
            "source_name": record["source_name"],
            "features": record["features"],
        }
        digest.update(
            json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        )
        digest.update(b"\n")
    return digest.hexdigest()[:16]


def new_batch_id() -> str:
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    suffix = hashlib.sha1(f"{timestamp}-{datetime.now(timezone.utc).tzinfo}".encode()).hexdigest()[:8]
    return f"BATCH-{timestamp}-{suffix}"


def save_batch(conn: sqlite3.Connection, bundle: dict[str, Any]) -> str:
    init_db(conn)
    batch_id = bundle["batch_id"]
    created_at = bundle["created_at"]
    config = bundle.get("config", {})
    dataset_versions = bundle["dataset_versions"]

    conn.execute(
        """
        INSERT OR REPLACE INTO batches
            (batch_id, created_at, seed, target_page_id, dataset_fingerprint_v1,
             dataset_fingerprint_v2, dataset_counts_json, config_json, report_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            created_at,
            int(bundle.get("seed", SEED)),
            bundle["target_page_id"],
            dataset_versions["v1"]["fingerprint"],
            dataset_versions["v2"]["fingerprint"],
            json.dumps(dataset_versions, ensure_ascii=False, sort_keys=True, default=_json_default),
            json.dumps(config, ensure_ascii=False, sort_keys=True, default=_json_default),
            json.dumps(bundle, ensure_ascii=False, sort_keys=True, default=_json_default),
        ),
    )

    for version in ("v1", "v2"):
        influence_report = bundle["influence"][version]
        for row in influence_report["influence_records"]:
            truth = row.get("truth", {})
            conn.execute(
                """
                INSERT OR REPLACE INTO influence_records
                    (batch_id, version, rank, sample_id, source_id, source_name, sample_label,
                     influence_delta, abs_influence, p_water_full, p_water_leave_one_out,
                     direction, is_dominant, dominant_threshold, loo_predicted_label,
                     loo_flips_target_label, constructed_single_removal_flip,
                     truth_rank, truth_oracle_delta)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    version,
                    row["rank"],
                    row["sample_id"],
                    row["source_id"],
                    row["source_name"],
                    row["sample_label"],
                    row["influence_delta"],
                    row["abs_influence"],
                    row["p_water_full"],
                    row["p_water_leave_one_out"],
                    row["direction"],
                    int(row["is_dominant"]),
                    row["dominant_threshold"],
                    row["loo_predicted_label"],
                    int(row["loo_flips_target_label"]),
                    int(row["constructed_single_removal_flip"]),
                    truth.get("expected_rank"),
                    truth.get("oracle_delta"),
                ),
            )

        prediction_report = bundle["holdout"][version]
        for row in prediction_report["per_page"]:
            conn.execute(
                """
                INSERT OR REPLACE INTO holdout_predictions
                    (batch_id, version, page_id, true_label, predicted_label, correct,
                     confidence, probabilities_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    version,
                    row["page_id"],
                    row["true_label"],
                    row["predicted_label"],
                    int(row["prediction_correct"]),
                    row["confidence"],
                    json.dumps(row["probabilities"], ensure_ascii=False, sort_keys=True),
                ),
            )

        co_report = bundle["cooccurrence"][version]
        cluster_id_map: dict[tuple[str, str], str] = {}
        for cluster in co_report["clusters"]:
            for pair in cluster["high_cooccurrence_pairs"]:
                key = (pair["sample_id_a"], pair["sample_id_b"])
                cluster_id_map[key] = cluster["cluster_id"]

        for row in co_report["pairs"]:
            key = (row["sample_id_a"], row["sample_id_b"])
            conn.execute(
                """
                INSERT INTO cooccurrence_pairs
                    (batch_id, version, pair_rank, cluster_id, sample_id_a, sample_id_b,
                     source_id_a, source_id_b, interaction_delta, joint_removal_change,
                     separate_removal_change_sum, cooccurrence_score, exceeds_threshold,
                     pair_removal_flips_target, cannot_remove_together, p_water_without_both)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    version,
                    row["pair_rank"],
                    cluster_id_map.get(key),
                    row["sample_id_a"],
                    row["sample_id_b"],
                    row["source_id_a"],
                    row["source_id_b"],
                    row["interaction_delta"],
                    row["joint_removal_change"],
                    row["separate_removal_change_sum"],
                    row["cooccurrence_score"],
                    int(row["exceeds_threshold"]),
                    int(row["pair_removal_flips_target"]),
                    int(row["cannot_remove_together"]),
                    row["p_water_without_both"],
                ),
            )

        for cluster_rank, cluster in enumerate(co_report["clusters"], start=1):
            conn.execute(
                """
                INSERT OR REPLACE INTO cooccurrence_clusters
                    (batch_id, version, cluster_id, cluster_rank, threshold, member_count,
                     member_ids_json, members_json, high_pair_count, forbidden_pair_count,
                     max_cooccurrence_score, forbidden_pairs_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    version,
                    cluster["cluster_id"],
                    cluster_rank,
                    cluster["threshold"],
                    cluster["member_count"],
                    json.dumps(cluster["member_ids"], ensure_ascii=False),
                    json.dumps(cluster["members"], ensure_ascii=False, default=_json_default),
                    cluster["high_pair_count"],
                    cluster["forbidden_pair_count"],
                    cluster["max_cooccurrence_score"],
                    json.dumps(
                        cluster["forbidden_simultaneous_removal_pairs"],
                        ensure_ascii=False,
                        default=_json_default,
                    ),
                ),
            )

    attribution = bundle["attribution"]
    for row in attribution["attribution_records"]:
        conn.execute(
            """
            INSERT INTO flip_attribution
                (batch_id, attribution_rank, sample_id, component, source_id, source_name,
                 sample_label, influence_delta_v1, influence_delta_v2, raw_loo_contribution,
                 collective_stage_effect, allocated_contribution, abs_allocated_contribution,
                 is_top_contributor, direction)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                row["attribution_rank"],
                row["sample_id"],
                row["component"],
                row["source_id"],
                row["source_name"],
                row["sample_label"],
                row.get("influence_delta_v1"),
                row.get("influence_delta_v2"),
                row["raw_loo_contribution"],
                row["collective_stage_effect"],
                row["allocated_contribution"],
                row["abs_allocated_contribution"],
                int(row["is_top_contributor"]),
                row["direction"],
            ),
        )

    diagnostic = bundle["diagnostic"]
    conn.execute(
        """
        INSERT OR REPLACE INTO query_conclusions
            (batch_id, page_id, created_at, target_true_label, predicted_label_v1,
             predicted_label_v2, water_probability_v1, water_probability_v2, flipped,
             recommendation, diagnostic_json)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            bundle["target_page_id"],
            created_at,
            diagnostic.get("true_label"),
            attribution["prediction_comparison"]["v1"]["predicted_label"],
            attribution["prediction_comparison"]["v2"]["predicted_label"],
            attribution["prediction_comparison"]["v1"]["water_probability"],
            attribution["prediction_comparison"]["v2"]["water_probability"],
            int(attribution["flipped"]),
            diagnostic.get("recommendation", ""),
            json.dumps(diagnostic, ensure_ascii=False, sort_keys=True, default=_json_default),
        ),
    )
    conn.commit()
    return batch_id


def list_batches(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    init_db(conn)
    rows = conn.execute(
        """
        SELECT batch_id, created_at, seed, target_page_id, dataset_fingerprint_v1,
               dataset_fingerprint_v2, dataset_counts_json
        FROM batches
        ORDER BY rowid DESC
        """
    ).fetchall()
    result = []
    for row in rows:
        item = dict(row)
        item["dataset_counts"] = json.loads(item.pop("dataset_counts_json"))
        result.append(item)
    return result


def latest_batch_id(conn: sqlite3.Connection) -> str | None:
    row = conn.execute("SELECT batch_id FROM batches ORDER BY rowid DESC LIMIT 1").fetchone()
    return row["batch_id"] if row else None


def load_batch_bundle(conn: sqlite3.Connection, batch_id: str) -> dict[str, Any]:
    init_db(conn)
    row = conn.execute("SELECT report_json FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if row is None:
        raise KeyError(f"batch not found: {batch_id}")
    return json.loads(row["report_json"])


def load_stored_influence(conn: sqlite3.Connection, batch_id: str, version: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM influence_records
        WHERE batch_id = ? AND version = ?
        ORDER BY rank ASC
        """,
        (batch_id, version),
    ).fetchall()
    return [dict(row) for row in rows]


def load_stored_attribution(conn: sqlite3.Connection, batch_id: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT * FROM flip_attribution
        WHERE batch_id = ?
        ORDER BY attribution_rank ASC
        """,
        (batch_id,),
    ).fetchall()
    return [dict(row) for row in rows]


def load_stored_query(conn: sqlite3.Connection, batch_id: str, page_id: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT diagnostic_json FROM query_conclusions WHERE batch_id = ? AND page_id = ?",
        (batch_id, page_id),
    ).fetchone()
    return json.loads(row["diagnostic_json"]) if row else None


def annotate_version_drift(
    bundle: dict[str, Any],
    current_v1_records: list[dict[str, Any]],
    current_v2_records: list[dict[str, Any]],
) -> dict[str, Any]:
    current_v1_fp = fingerprint_version(current_v1_records)
    current_v2_fp = fingerprint_version(current_v2_records)
    stored = bundle.get("dataset_versions", {})
    drift = {
        "current_fingerprint_v1": current_v1_fp,
        "current_fingerprint_v2": current_v2_fp,
        "stored_fingerprint_v1": stored.get("v1", {}).get("fingerprint"),
        "stored_fingerprint_v2": stored.get("v2", {}).get("fingerprint"),
        "v1_changed": current_v1_fp != stored.get("v1", {}).get("fingerprint"),
        "v2_changed": current_v2_fp != stored.get("v2", {}).get("fingerprint"),
    }
    drift["any_changed"] = drift["v1_changed"] or drift["v2_changed"]
    drift["old_version_basis"] = drift["any_changed"]
    bundle["version_drift"] = drift
    return bundle
