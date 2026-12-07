"""SQLite persistence and exact run export."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .io_utils import canonical_json, write_json, write_jsonl


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    seed INTEGER,
    input_hashes_json TEXT NOT NULL,
    config_json TEXT NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS query_families (
    run_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    query_raw TEXT,
    query_normalized TEXT NOT NULL,
    source_lang TEXT NOT NULL,
    target_lang TEXT NOT NULL,
    document_ids_json TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, family_id)
);

CREATE TABLE IF NOT EXISTS matched_documents (
    run_id TEXT NOT NULL,
    exposure_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    clicked INTEGER,
    skipped INTEGER,
    click_missing INTEGER NOT NULL,
    skip_missing INTEGER NOT NULL,
    is_random_exposure INTEGER NOT NULL,
    true_relevance REAL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, exposure_id)
);

CREATE TABLE IF NOT EXISTS propensity_buckets (
    run_id TEXT NOT NULL,
    bucket_id TEXT NOT NULL,
    position_min INTEGER NOT NULL,
    position_max INTEGER,
    random_exposures INTEGER NOT NULL,
    click_observations INTEGER NOT NULL,
    missing_click_records INTEGER NOT NULL,
    clicks INTEGER NOT NULL,
    observed_click_rate REAL,
    propensity REAL,
    ci_low REAL,
    ci_high REAL,
    stability TEXT NOT NULL,
    unstable INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, bucket_id)
);

CREATE TABLE IF NOT EXISTS relevance_scores (
    run_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    score REAL NOT NULL,
    score_raw REAL NOT NULL,
    ips_click_rate REAL NOT NULL,
    supporting_sample_count INTEGER NOT NULL,
    missing_click_sample_count INTEGER NOT NULL,
    true_relevance REAL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, family_id, document_id)
);

CREATE TABLE IF NOT EXISTS score_contributions (
    run_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    exposure_id TEXT NOT NULL,
    session_id TEXT NOT NULL,
    position INTEGER NOT NULL,
    clicked INTEGER NOT NULL,
    position_bucket TEXT NOT NULL,
    propensity REAL NOT NULL,
    weight REAL NOT NULL,
    inverse_propensity_outcome REAL NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, family_id, document_id, exposure_id)
);

CREATE TABLE IF NOT EXISTS rerank_items (
    run_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    old_rank INTEGER NOT NULL,
    new_rank INTEGER NOT NULL,
    rank_delta INTEGER NOT NULL,
    direction TEXT NOT NULL,
    old_score REAL NOT NULL,
    new_score REAL NOT NULL,
    primary_driver_exposure_id TEXT,
    primary_driver_bucket TEXT,
    supporting_sample_count INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, family_id, document_id)
);

CREATE TABLE IF NOT EXISTS evaluation_layers (
    run_id TEXT NOT NULL,
    layer_id TEXT NOT NULL,
    position_min INTEGER NOT NULL,
    position_max INTEGER,
    families_evaluated INTEGER NOT NULL,
    reranked_ndcg_at_5 REAL NOT NULL,
    raw_click_ndcg_at_5 REAL NOT NULL,
    oracle_ndcg_at_5 REAL NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, layer_id)
);

CREATE TABLE IF NOT EXISTS review_queue (
    run_id TEXT NOT NULL,
    family_id TEXT NOT NULL,
    document_id TEXT NOT NULL,
    direction TEXT NOT NULL,
    priority INTEGER NOT NULL,
    supporting_sample_count INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, family_id, document_id)
);

CREATE TABLE IF NOT EXISTS run_artifacts (
    run_id TEXT NOT NULL,
    artifact_name TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_id, artifact_name, ordinal)
);

CREATE INDEX IF NOT EXISTS idx_matched_family
    ON matched_documents (run_id, family_id, position);
CREATE INDEX IF NOT EXISTS idx_scores_family
    ON relevance_scores (run_id, family_id, score DESC);
CREATE INDEX IF NOT EXISTS idx_contrib_family
    ON score_contributions (run_id, family_id, document_id, weight DESC);
CREATE INDEX IF NOT EXISTS idx_rerank_family
    ON rerank_items (run_id, family_id, new_rank);
"""


def input_hashes(paths: Iterable[str | Path | None]) -> dict[str, str]:
    hashes = {}
    for value in paths:
        if value is None:
            continue
        path = Path(value)
        if not path.exists():
            hashes[str(path)] = "missing"
            continue
        hashes[str(path)] = hashlib.sha256(path.read_bytes()).hexdigest()
    return hashes


def deterministic_run_id(
    hashes: dict[str, str],
    config: dict[str, Any],
) -> str:
    payload = canonical_json({"input_hashes": hashes, "config": config})
    return "run_" + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:20]


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _bool_int(value: Any) -> int | None:
    return None if value is None else int(bool(value))


def _clear_run(connection: sqlite3.Connection, run_id: str) -> None:
    for table in (
        "run_artifacts",
        "review_queue",
        "evaluation_layers",
        "rerank_items",
        "score_contributions",
        "relevance_scores",
        "propensity_buckets",
        "matched_documents",
        "query_families",
        "runs",
    ):
        connection.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))


def persist_run(
    db_path: str | Path,
    run_meta: dict[str, Any],
    artifacts: dict[str, list[Any]],
    query_family_records: list[dict[str, Any]],
    matched_documents: list[dict[str, Any]],
    propensity_buckets: list[dict[str, Any]],
    score_records: list[dict[str, Any]],
    contribution_records: list[dict[str, Any]],
    rerank_items: list[dict[str, Any]],
    evaluation_layers: list[dict[str, Any]],
    review_items: list[dict[str, Any]],
) -> None:
    db_path = Path(db_path)
    db_path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(db_path)
    try:
        connection.executescript(SCHEMA)
        run_id = run_meta["run_id"]
        _clear_run(connection, run_id)
        connection.execute(
            "INSERT INTO runs VALUES (?, ?, ?, ?, ?)",
            (
                run_id,
                run_meta.get("seed"),
                _json(run_meta["input_hashes"]),
                _json(run_meta["config"]),
                _json(run_meta["summary"]),
            ),
        )
        connection.executemany(
            "INSERT INTO query_families VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["family_id"],
                    row.get("query_raw"),
                    row["query_normalized"],
                    row["source_lang"],
                    row["target_lang"],
                    _json(row["document_ids"]),
                    _json(row),
                )
                for row in query_family_records
            ],
        )
        connection.executemany(
            "INSERT INTO matched_documents VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["exposure_id"],
                    row["family_id"],
                    row["session_id"],
                    row["document_id"],
                    row["position"],
                    _bool_int(row.get("clicked")),
                    _bool_int(row.get("skipped")),
                    int(bool(row["click_missing"])),
                    int(bool(row["skip_missing"])),
                    int(bool(row["is_random_exposure"])),
                    row.get("true_relevance"),
                    _json(row),
                )
                for row in matched_documents
            ],
        )
        connection.executemany(
            "INSERT INTO propensity_buckets VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["bucket_id"],
                    row["position_min"],
                    row.get("position_max"),
                    row["random_exposures"],
                    row["click_observations"],
                    row["missing_click_records"],
                    row["clicks"],
                    row.get("observed_random_click_rate"),
                    row.get("propensity"),
                    row.get("confidence_interval", [None, None])[0],
                    row.get("confidence_interval", [None, None])[1],
                    row["stability"],
                    int(bool(row["unstable"])),
                    _json(row),
                )
                for row in propensity_buckets
            ],
        )
        connection.executemany(
            "INSERT INTO relevance_scores VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["family_id"],
                    row["document_id"],
                    row["score"],
                    row["score_raw"],
                    row["ips_click_rate"],
                    row["known_click_observations"],
                    row["missing_click_observations"],
                    row.get("true_relevance"),
                    _json(row),
                )
                for row in score_records
            ],
        )
        connection.executemany(
            "INSERT INTO score_contributions VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["family_id"],
                    row["document_id"],
                    row["exposure_id"],
                    row["session_id"],
                    row["position"],
                    int(bool(row["clicked"])),
                    row["position_bucket"],
                    row["propensity"],
                    row["weight"],
                    row["inverse_propensity_outcome"],
                    _json(row),
                )
                for row in contribution_records
            ],
        )
        connection.executemany(
            "INSERT INTO rerank_items VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["family_id"],
                    row["document_id"],
                    row["old_rank"],
                    row["new_rank"],
                    row["rank_delta"],
                    row["direction"],
                    row["old_score"],
                    row["new_score"],
                    (row.get("primary_weighted_sample") or {}).get("exposure_id"),
                    (row.get("primary_weighted_sample") or {}).get("position_bucket"),
                    row["supporting_sample_count"],
                    _json(row),
                )
                for row in rerank_items
            ],
        )
        connection.executemany(
            "INSERT INTO evaluation_layers VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["layer_id"],
                    row["position_min"],
                    row.get("position_max"),
                    row["families_evaluated"],
                    row["comparison"]["reranked"]["ndcg_at_5"],
                    row["comparison"]["raw_click"]["ndcg_at_5"],
                    row["comparison"]["oracle"]["ndcg_at_5"],
                    _json(row),
                )
                for row in evaluation_layers
            ],
        )
        connection.executemany(
            "INSERT INTO review_queue VALUES (?, ?, ?, ?, ?, ?, ?)",
            [
                (
                    run_id,
                    row["family_id"],
                    row["document_id"],
                    row["direction"],
                    row["priority"],
                    row["supporting_sample_count"],
                    _json(row),
                )
                for row in review_items
            ],
        )
        artifact_rows = [
            (run_id, name, ordinal, _json(value))
            for name, values in sorted(artifacts.items())
            for ordinal, value in enumerate(values)
        ]
        connection.executemany(
            "INSERT INTO run_artifacts VALUES (?, ?, ?, ?)",
            artifact_rows,
        )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()


def load_run_artifacts(db_path: str | Path, run_id: str) -> dict[str, list[Any]]:
    connection = sqlite3.connect(db_path)
    try:
        rows = connection.execute(
            """
            SELECT artifact_name, payload_json
            FROM run_artifacts
            WHERE run_id = ?
            ORDER BY artifact_name, ordinal
            """,
            (run_id,),
        ).fetchall()
    finally:
        connection.close()
    artifacts: dict[str, list[Any]] = {}
    for name, payload in rows:
        artifacts.setdefault(name, []).append(json.loads(payload))
    return artifacts


def export_run_artifacts(
    db_path: str | Path,
    run_id: str,
    out_dir: str | Path,
) -> dict[str, list[Any]]:
    artifacts = load_run_artifacts(db_path, run_id)
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, values in artifacts.items():
        path = out / name
        if name.endswith(".jsonl"):
            write_jsonl(path, values)
        elif name.endswith(".json"):
            if len(values) != 1:
                raise ValueError(
                    f"artifact {name} has {len(values)} JSON roots; expected one"
                )
            write_json(path, values[0])
        else:
            raise ValueError(f"unsupported artifact type: {name}")
    return artifacts


def inspect_family(
    db_path: str | Path,
    run_id: str,
    family_id: str,
) -> dict[str, Any]:
    connection = sqlite3.connect(db_path)
    try:
        run_row = connection.execute(
            "SELECT seed, config_json, summary_json FROM runs WHERE run_id = ?",
            (run_id,),
        ).fetchone()
        if run_row is None:
            raise KeyError(f"unknown run_id: {run_id}")
        family_row = connection.execute(
            "SELECT payload_json FROM query_families WHERE run_id = ? AND family_id = ?",
            (run_id, family_id),
        ).fetchone()
        if family_row is None:
            raise KeyError(f"unknown family_id for run {run_id}: {family_id}")
        score_rows = connection.execute(
            """
            SELECT payload_json FROM relevance_scores
            WHERE run_id = ? AND family_id = ?
            ORDER BY score DESC, document_id
            """,
            (run_id, family_id),
        ).fetchall()
        rerank_rows = connection.execute(
            """
            SELECT payload_json FROM rerank_items
            WHERE run_id = ? AND family_id = ?
            ORDER BY new_rank
            """,
            (run_id, family_id),
        ).fetchall()
        contribution_rows = connection.execute(
            """
            SELECT payload_json FROM score_contributions
            WHERE run_id = ? AND family_id = ?
            ORDER BY document_id, weight DESC, exposure_id
            """,
            (run_id, family_id),
        ).fetchall()
        propensity_rows = connection.execute(
            """
            SELECT payload_json FROM propensity_buckets
            WHERE run_id = ?
            ORDER BY position_min
            """,
            (run_id,),
        ).fetchall()
    finally:
        connection.close()
    return {
        "run_id": run_id,
        "seed": run_row[0],
        "config": json.loads(run_row[1]),
        "summary": json.loads(run_row[2]),
        "family": json.loads(family_row[0]),
        "propensity_buckets": [json.loads(row[0]) for row in propensity_rows],
        "relevance_scores": [json.loads(row[0]) for row in score_rows],
        "score_contributions": [json.loads(row[0]) for row in contribution_rows],
        "rerank_items": [json.loads(row[0]) for row in rerank_rows],
    }
