"""本地 SQLite 账目持久化与按查询标识回看（仅标准库 sqlite3）。"""
from __future__ import annotations
import json
import sqlite3
from pathlib import Path
from typing import Any, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS run_meta (
    run_id TEXT PRIMARY KEY,
    seed INTEGER,
    params_json TEXT,
    input_hashes_json TEXT,
    artifact_hashes_json TEXT
);
CREATE TABLE IF NOT EXISTS clip_records (
    run_id TEXT, clip_id TEXT, ord INTEGER, source_file TEXT,
    raw_json TEXT, sources_json TEXT, normalized_json TEXT,
    traces_json TEXT, missing_json TEXT,
    PRIMARY KEY (run_id, clip_id)
);
CREATE TABLE IF NOT EXISTS query_records (
    run_id TEXT, query_id TEXT, ord INTEGER, raw_text TEXT, kind TEXT, status TEXT,
    parse_json TEXT, labels_json TEXT,
    PRIMARY KEY (run_id, query_id)
);
CREATE TABLE IF NOT EXISTS component_scores (
    run_id TEXT, query_id TEXT, clip_id TEXT, ord INTEGER,
    stroke REAL, cycle REAL, split REAL, cadence_turn REAL,
    missing_json TEXT, availability_json TEXT, details_json TEXT, subscores_json TEXT,
    PRIMARY KEY (run_id, query_id, clip_id)
);
CREATE TABLE IF NOT EXISTS component_provenance (
    run_id TEXT, query_id TEXT, field TEXT, ord INTEGER,
    provenance_json TEXT, stability_json TEXT,
    PRIMARY KEY (run_id, query_id, field)
);
CREATE TABLE IF NOT EXISTS weight_rows (
    run_id TEXT, query_id TEXT, field TEXT, ord INTEGER,
    coverage REAL, stability_variance REAL, stability_factor REAL,
    raw_score REAL, weight REAL, row_json TEXT,
    PRIMARY KEY (run_id, query_id, field)
);
CREATE TABLE IF NOT EXISTS ranking_rows (
    run_id TEXT, query_id TEXT, rank INTEGER, clip_id TEXT,
    total_score REAL, components_json TEXT,
    PRIMARY KEY (run_id, query_id, rank)
);
CREATE TABLE IF NOT EXISTS ranking_meta (
    run_id TEXT, query_id TEXT, status TEXT,
    top_k_policy_json TEXT, equal_order_json TEXT, shifts_json TEXT, top_k_json TEXT
    , PRIMARY KEY (run_id, query_id)
);
CREATE TABLE IF NOT EXISTS query_metrics (
    run_id TEXT, query_id TEXT, evaluated INTEGER,
    metrics_json TEXT, low_confidence INTEGER, low_confidence_detail_json TEXT
    , PRIMARY KEY (run_id, query_id)
);
CREATE TABLE IF NOT EXISTS query_accounts (
    run_id TEXT, query_id TEXT PRIMARY KEY, account_json TEXT
);
"""


def connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.executescript(SCHEMA)
    return conn


def _dumps(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True)


def persist_accounts(db_path: str | Path, account: dict[str, Any]) -> str:
    """把一次运行的全部账目写入 SQLite；同 run_id 重跑先清旧账再写，保证可复算。"""
    run_id = account["run_id"]
    conn = connect(db_path)
    try:
        with conn:
            for table in ("query_accounts", "query_metrics", "ranking_meta", "ranking_rows",
                          "weight_rows", "component_provenance", "component_scores",
                          "query_records", "clip_records", "run_meta"):
                conn.execute(f"DELETE FROM {table} WHERE run_id = ?", (run_id,))

            conn.execute(
                "INSERT INTO run_meta(run_id, seed, params_json, input_hashes_json, artifact_hashes_json) "
                "VALUES (?,?,?,?,?)",
                (run_id, account.get("seed"), _dumps(account.get("params", {})),
                 _dumps(account.get("input_hashes", {})), _dumps(account.get("artifact_hashes", {}))),
            )

            report = account["normalization"]
            raw_clips = account.get("raw_clips", [])
            for ord_index, clip_report in enumerate(report["clips"]):
                clip_id = clip_report["clip_id"]
                raw_record = raw_clips[ord_index] if ord_index < len(raw_clips) else {}
                conn.execute(
                    "INSERT INTO clip_records VALUES (?,?,?,?,?,?,?,?,?)",
                    (run_id, clip_id, ord_index, report.get("source_file"),
                     _dumps(raw_record), _dumps(clip_report["sources"]),
                     _dumps(clip_report["normalized"]), _dumps(clip_report["traces"]),
                     _dumps(clip_report["missing"])),
                )

            for q_ord, qaccount in enumerate(account["query_accounts"]):
                qid = qaccount["query_id"]
                entry = qaccount.get("query_entry", {})
                parsed = qaccount.get("parse") or {}
                conn.execute(
                    "INSERT INTO query_records VALUES (?,?,?,?,?,?,?,?)",
                    (run_id, qid, q_ord, qaccount.get("raw_text", ""), entry.get("kind", ""),
                     qaccount.get("status", "ok"), _dumps(parsed),
                     _dumps(entry.get("labels")) if entry.get("labels") is not None else None),
                )

                bundle = qaccount.get("components")
                if bundle:
                    clip_by_id = {item["clip_id"]: item for item in bundle["clip_components"]}
                    for c_ord, clip_id in enumerate(bundle["clip_ids"]):
                        item = clip_by_id[clip_id]
                        scores = item["scores"]
                        conn.execute(
                            "INSERT INTO component_scores VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                            (run_id, qid, clip_id, c_ord,
                             scores["stroke"], scores["cycle"], scores["split"], scores["cadence_turn"],
                             _dumps(item["missing"]), _dumps(item["availability"]),
                             _dumps(item["details"]), _dumps(item.get("subscores"))),
                        )
                    for f_ord, field in enumerate(bundle["field_order"]):
                        conn.execute(
                            "INSERT INTO component_provenance VALUES (?,?,?,?,?,?)",
                            (run_id, qid, field, f_ord,
                             _dumps(bundle["provenance"][field]),
                             _dumps(bundle["stability"][field])),
                        )

                weights = qaccount.get("weights")
                if weights:
                    for w_ord, row in enumerate(weights["weights"]):
                        conn.execute(
                            "INSERT INTO weight_rows VALUES (?,?,?,?,?,?,?,?,?,?)",
                            (run_id, qid, row["field"], w_ord, row["coverage"],
                             row["stability_variance"], row["stability_factor"],
                             row["raw_score"], row["weight"], _dumps(row)),
                        )

                ranking = qaccount.get("ranking")
                if ranking:
                    for row in ranking["ranking"]:
                        conn.execute(
                            "INSERT INTO ranking_rows VALUES (?,?,?,?,?,?)",
                            (run_id, qid, row["rank"], row["clip_id"], row["total_score"],
                             _dumps(row["components"])),
                        )
                    conn.execute(
                        "INSERT INTO ranking_meta VALUES (?,?,?,?,?,?,?)",
                        (run_id, qid, ranking.get("status", "ok"),
                         _dumps(ranking["top_k_policy"]), _dumps(ranking["equal_weight_ranking"]),
                         _dumps(ranking["shifts"]), _dumps(ranking["top_k"])),
                    )

                metrics = qaccount.get("metrics")
                lc = qaccount.get("low_confidence")
                conn.execute(
                    "INSERT INTO query_metrics VALUES (?,?,?,?,?,?)",
                    (run_id, qid, 1 if metrics else 0,
                     _dumps(metrics) if metrics else None,
                     1 if lc else 0, _dumps(lc) if lc else None),
                )

                conn.execute(
                    "INSERT INTO query_accounts VALUES (?,?,?)",
                    (run_id, qid, _dumps(qaccount)),
                )
        return run_id
    finally:
        conn.close()


def list_query_ids(db_path: str | Path, run_id: Optional[str] = None) -> list[str]:
    conn = connect(db_path)
    try:
        if run_id is None:
            row = conn.execute("SELECT run_id FROM run_meta ORDER BY rowid DESC LIMIT 1").fetchone()
            if row is None:
                return []
            run_id = row["run_id"]
        rows = conn.execute(
            "SELECT query_id FROM query_records WHERE run_id=? ORDER BY ord", (run_id,)).fetchall()
        return [row["query_id"] for row in rows]
    finally:
        conn.close()


def load_query_account(db_path: str | Path, query_id: str,
                       run_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    conn = connect(db_path)
    try:
        if run_id is None:
            row = conn.execute("SELECT run_id FROM run_meta ORDER BY rowid DESC LIMIT 1").fetchone()
            if row is None:
                return None
            run_id = row["run_id"]
        row = conn.execute(
            "SELECT account_json FROM query_accounts WHERE run_id=? AND query_id=?",
            (run_id, query_id)).fetchone()
        if row is None:
            return None
        return json.loads(row["account_json"])
    finally:
        conn.close()


def load_run_id(db_path: str | Path) -> Optional[str]:
    conn = connect(db_path)
    try:
        row = conn.execute("SELECT run_id FROM run_meta ORDER BY rowid DESC LIMIT 1").fetchone()
        return row["run_id"] if row else None
    finally:
        conn.close()
