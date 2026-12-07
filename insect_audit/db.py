"""SQLite persistence, evidence lookup, and deterministic rerun comparison."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


SCHEMA = """
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS analysis_runs (
    run_key TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    config_hash TEXT NOT NULL,
    input_digest TEXT NOT NULL,
    seed INTEGER NOT NULL,
    snapshot_format_version TEXT NOT NULL,
    result_digest TEXT NOT NULL,
    summary_json TEXT NOT NULL,
    snapshot_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS parse_anomalies (
    run_key TEXT NOT NULL,
    ordinal INTEGER NOT NULL,
    code TEXT NOT NULL,
    description TEXT,
    photo_id TEXT,
    annotator_id TEXT,
    box_id TEXT,
    record_id TEXT,
    field TEXT,
    message TEXT,
    PRIMARY KEY (run_key, ordinal)
);

CREATE TABLE IF NOT EXISTS photo_baselines (
    run_key TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    baseline_annotator TEXT,
    annotator_ids_json TEXT NOT NULL,
    annotator_box_counts_json TEXT NOT NULL,
    peer_annotator_count INTEGER NOT NULL,
    single_annotator_branch INTEGER NOT NULL,
    PRIMARY KEY (run_key, photo_id)
);

CREATE TABLE IF NOT EXISTS box_matches (
    run_key TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    pair_id TEXT NOT NULL,
    baseline_annotator TEXT NOT NULL,
    peer_annotator TEXT NOT NULL,
    baseline_box_id TEXT NOT NULL,
    peer_box_id TEXT NOT NULL,
    baseline_label TEXT NOT NULL,
    peer_label TEXT NOT NULL,
    label TEXT NOT NULL,
    iou REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_matches_photo
ON box_matches(run_key, photo_id);

CREATE TABLE IF NOT EXISTS unmatched_boxes (
    run_key TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    baseline_annotator TEXT NOT NULL,
    peer_annotator TEXT NOT NULL,
    side TEXT NOT NULL,
    box_id TEXT NOT NULL,
    annotator_id TEXT NOT NULL,
    label TEXT NOT NULL,
    x1 REAL NOT NULL,
    y1 REAL NOT NULL,
    x2 REAL NOT NULL,
    y2 REAL NOT NULL,
    reason TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_unmatched_photo
ON unmatched_boxes(run_key, photo_id);

CREATE TABLE IF NOT EXISTS consistency_metrics (
    run_key TEXT NOT NULL,
    scope TEXT NOT NULL,
    scope_key TEXT NOT NULL,
    photo_id TEXT,
    class_label TEXT,
    baseline_annotator TEXT,
    peer_annotator TEXT,
    denominator_mode TEXT NOT NULL,
    numerator_matched_pairs INTEGER NOT NULL,
    denominator_boxes INTEGER NOT NULL,
    consistency_rate REAL,
    category_confusion_pair_count INTEGER NOT NULL,
    iou_p10 REAL,
    iou_p25 REAL,
    iou_p50 REAL,
    iou_p75 REAL,
    iou_p90 REAL,
    payload_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_metrics_photo
ON consistency_metrics(run_key, photo_id);

CREATE TABLE IF NOT EXISTS category_confusions (
    run_key TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    baseline_annotator TEXT NOT NULL,
    peer_annotator TEXT NOT NULL,
    baseline_box_id TEXT NOT NULL,
    peer_box_id TEXT NOT NULL,
    baseline_label TEXT NOT NULL,
    peer_label TEXT NOT NULL,
    iou REAL NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_confusions_photo
ON category_confusions(run_key, photo_id);

CREATE TABLE IF NOT EXISTS category_confusion_summary (
    run_key TEXT NOT NULL,
    baseline_label TEXT NOT NULL,
    peer_label TEXT NOT NULL,
    pair_count INTEGER NOT NULL,
    photo_count INTEGER NOT NULL,
    photos_json TEXT NOT NULL,
    baseline_annotators_json TEXT NOT NULL,
    peer_annotators_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS clusters (
    run_key TEXT NOT NULL,
    cluster_id TEXT NOT NULL,
    attribution TEXT NOT NULL,
    conclusion TEXT NOT NULL,
    member_count INTEGER NOT NULL,
    distinct_photo_count INTEGER NOT NULL,
    photo_ids_json TEXT NOT NULL,
    annotators_json TEXT NOT NULL,
    class_labels_json TEXT NOT NULL,
    pair_contexts_json TEXT NOT NULL,
    PRIMARY KEY (run_key, cluster_id)
);

CREATE TABLE IF NOT EXISTS cluster_members (
    run_key TEXT NOT NULL,
    cluster_id TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    box_id TEXT NOT NULL,
    annotator_id TEXT NOT NULL,
    label TEXT NOT NULL,
    x1 REAL NOT NULL,
    y1 REAL NOT NULL,
    x2 REAL NOT NULL,
    y2 REAL NOT NULL,
    contexts_json TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_cluster_members_photo
ON cluster_members(run_key, photo_id);

CREATE TABLE IF NOT EXISTS photo_rankings (
    run_key TEXT NOT NULL,
    photo_id TEXT NOT NULL,
    difficulty_rank INTEGER NOT NULL,
    annotator_count INTEGER NOT NULL,
    baseline_annotator TEXT,
    consistency_rate REAL,
    denominator_mode TEXT NOT NULL,
    category_entropy REAL NOT NULL,
    annotation_disagreement REAL NOT NULL,
    appearance_uncertainty REAL NOT NULL,
    joint_uncertainty_score REAL NOT NULL,
    matched_pairs INTEGER NOT NULL,
    unmatched_box_count INTEGER NOT NULL,
    category_confusion_pair_count INTEGER NOT NULL,
    systematic_cluster_ids_json TEXT NOT NULL,
    random_typo_cluster_ids_json TEXT NOT NULL,
    suggested_action TEXT NOT NULL,
    suggested_action_zh TEXT NOT NULL,
    trigger_sources_json TEXT NOT NULL,
    is_difficult INTEGER NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_key, photo_id)
);

CREATE TABLE IF NOT EXISTS annotator_summary (
    run_key TEXT NOT NULL,
    annotator_id TEXT NOT NULL,
    baseline_adoption_total INTEGER NOT NULL,
    historical_baseline_acceptances INTEGER NOT NULL,
    current_baseline_selected_photos INTEGER NOT NULL,
    current_baseline_boxes_adopted INTEGER NOT NULL,
    historical_consistency_rate REAL,
    current_consistency_rate REAL,
    combined_consistency_rate REAL,
    isolated_box_contribution INTEGER NOT NULL,
    insufficient_data INTEGER NOT NULL,
    needs_training INTEGER NOT NULL,
    training_hint TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    PRIMARY KEY (run_key, annotator_id)
);

CREATE TABLE IF NOT EXISTS rerun_checks (
    check_id INTEGER PRIMARY KEY AUTOINCREMENT,
    run_key TEXT NOT NULL,
    attempt_number INTEGER NOT NULL,
    checked_at TEXT NOT NULL,
    identical INTEGER NOT NULL,
    previous_digest TEXT NOT NULL,
    current_digest TEXT NOT NULL,
    difference_count INTEGER NOT NULL,
    differences_json TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _canonical_digest(snapshot: dict[str, Any]) -> str:
    return hashlib.sha256(_json(snapshot).encode("utf-8")).hexdigest()


def json_differences(
    previous: Any,
    current: Any,
    path: str = "$",
    output: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    """Return field-level differences between two canonical JSON values."""

    if output is None:
        output = []
    if type(previous) is not type(current):
        output.append(
            {
                "path": path,
                "previous": previous,
                "current": current,
                "kind": "type",
            }
        )
        return output
    if isinstance(previous, dict):
        for key in sorted(set(previous) | set(current)):
            child_path = f"{path}.{key}"
            if key not in previous:
                output.append(
                    {"path": child_path, "previous": None, "current": current[key], "kind": "added"}
                )
            elif key not in current:
                output.append(
                    {
                        "path": child_path,
                        "previous": previous[key],
                        "current": None,
                        "kind": "removed",
                    }
                )
            else:
                json_differences(previous[key], current[key], child_path, output)
        return output
    if isinstance(previous, list):
        if len(previous) != len(current):
            output.append(
                {
                    "path": f"{path}.length",
                    "previous": len(previous),
                    "current": len(current),
                    "kind": "length",
                }
            )
        for index in range(min(len(previous), len(current))):
            json_differences(previous[index], current[index], f"{path}[{index}]", output)
        return output
    if previous != current:
        output.append(
            {
                "path": path,
                "previous": previous,
                "current": current,
                "kind": "value",
            }
        )
    return output


def _connect(db_path: str | Path) -> sqlite3.Connection:
    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    connection.executescript(SCHEMA)
    return connection


def _insert_rows(
    connection: sqlite3.Connection,
    table: str,
    columns: list[str],
    rows: list[tuple[Any, ...]],
) -> None:
    if not rows:
        return
    placeholders = ",".join("?" for _ in columns)
    sql = f"INSERT INTO {table} ({','.join(columns)}) VALUES ({placeholders})"
    connection.executemany(sql, rows)


def _persist_snapshot(connection: sqlite3.Connection, snapshot: dict[str, Any]) -> None:
    run_key = snapshot["run_key"]
    created_at = _now()
    connection.execute(
        """
        INSERT INTO analysis_runs (
            run_key, batch_id, config_hash, input_digest, seed,
            snapshot_format_version, result_digest, summary_json, snapshot_json, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            run_key,
            snapshot["batch_id"],
            snapshot["config_hash"],
            snapshot["input_digest"],
            int(snapshot["config"]["seed"]),
            snapshot["snapshot_format_version"],
            _canonical_digest(snapshot),
            _json(snapshot["summary"]),
            _json(snapshot),
            created_at,
        ),
    )
    anomalies = snapshot.get("parse_anomalies", [])
    _insert_rows(
        connection,
        "parse_anomalies",
        [
            "run_key",
            "ordinal",
            "code",
            "description",
            "photo_id",
            "annotator_id",
            "box_id",
            "record_id",
            "field",
            "message",
        ],
        [
            (
                run_key,
                int(row["ordinal"]),
                row["code"],
                row.get("description"),
                row.get("photo_id"),
                row.get("annotator_id"),
                row.get("box_id"),
                row.get("record_id"),
                row.get("field"),
                row.get("message"),
            )
            for row in anomalies
        ],
    )
    _insert_rows(
        connection,
        "photo_baselines",
        [
            "run_key",
            "photo_id",
            "baseline_annotator",
            "annotator_ids_json",
            "annotator_box_counts_json",
            "peer_annotator_count",
            "single_annotator_branch",
        ],
        [
            (
                run_key,
                row["photo_id"],
                row["baseline_annotator"],
                _json(row["annotator_ids"]),
                _json(row["annotator_box_counts"]),
                int(row["peer_annotator_count"]),
                int(bool(row["single_annotator_branch"])),
            )
            for row in snapshot.get("photo_baselines", [])
        ],
    )
    _insert_rows(
        connection,
        "box_matches",
        [
            "run_key",
            "photo_id",
            "pair_id",
            "baseline_annotator",
            "peer_annotator",
            "baseline_box_id",
            "peer_box_id",
            "baseline_label",
            "peer_label",
            "label",
            "iou",
        ],
        [
            (
                run_key,
                row["photo_id"],
                row["pair_id"],
                row["baseline_annotator"],
                row["peer_annotator"],
                row["baseline_box_id"],
                row["peer_box_id"],
                row["baseline_label"],
                row["peer_label"],
                row["label"],
                float(row["iou"]),
            )
            for row in snapshot.get("matches", [])
        ],
    )
    _insert_rows(
        connection,
        "unmatched_boxes",
        [
            "run_key",
            "photo_id",
            "baseline_annotator",
            "peer_annotator",
            "side",
            "box_id",
            "annotator_id",
            "label",
            "x1",
            "y1",
            "x2",
            "y2",
            "reason",
        ],
        [
            (
                run_key,
                row["photo_id"],
                row["baseline_annotator"],
                row["peer_annotator"],
                row["side"],
                row["box_id"],
                row["annotator_id"],
                row["label"],
                float(row["x1"]),
                float(row["y1"]),
                float(row["x2"]),
                float(row["y2"]),
                row["reason"],
            )
            for row in snapshot.get("unmatched_boxes", [])
        ],
    )
    metric_rows = list(snapshot.get("photo_metrics", []))
    metric_rows.extend(snapshot.get("photo_class_metrics", []))
    metric_rows.extend(snapshot.get("class_metrics", []))
    metric_rows.append(snapshot["batch_metric"])
    _insert_rows(
        connection,
        "consistency_metrics",
        [
            "run_key",
            "scope",
            "scope_key",
            "photo_id",
            "class_label",
            "baseline_annotator",
            "peer_annotator",
            "denominator_mode",
            "numerator_matched_pairs",
            "denominator_boxes",
            "consistency_rate",
            "category_confusion_pair_count",
            "iou_p10",
            "iou_p25",
            "iou_p50",
            "iou_p75",
            "iou_p90",
            "payload_json",
        ],
        [
            (
                run_key,
                row["scope"],
                row["scope_key"],
                row.get("photo_id"),
                row.get("class_label"),
                row.get("baseline_annotator"),
                row.get("peer_annotator"),
                row["denominator_mode"],
                int(row["numerator_matched_pairs"]),
                int(row["denominator_boxes"]),
                row.get("consistency_rate"),
                int(row.get("category_confusion_pair_count", 0)),
                row.get("iou_p10"),
                row.get("iou_p25"),
                row.get("iou_p50"),
                row.get("iou_p75"),
                row.get("iou_p90"),
                _json(row),
            )
            for row in metric_rows
        ],
    )
    _insert_rows(
        connection,
        "category_confusions",
        [
            "run_key",
            "photo_id",
            "baseline_annotator",
            "peer_annotator",
            "baseline_box_id",
            "peer_box_id",
            "baseline_label",
            "peer_label",
            "iou",
        ],
        [
            (
                run_key,
                row["photo_id"],
                row["baseline_annotator"],
                row["peer_annotator"],
                row["baseline_box_id"],
                row["peer_box_id"],
                row["baseline_label"],
                row["peer_label"],
                float(row["iou"]),
            )
            for row in snapshot.get("category_confusions", [])
        ],
    )
    _insert_rows(
        connection,
        "category_confusion_summary",
        [
            "run_key",
            "baseline_label",
            "peer_label",
            "pair_count",
            "photo_count",
            "photos_json",
            "baseline_annotators_json",
            "peer_annotators_json",
        ],
        [
            (
                run_key,
                row["baseline_label"],
                row["peer_label"],
                int(row["pair_count"]),
                int(row["photo_count"]),
                _json(row["photos"]),
                _json(row["baseline_annotators"]),
                _json(row["peer_annotators"]),
            )
            for row in snapshot.get("category_confusion_summary", [])
        ],
    )
    _insert_rows(
        connection,
        "clusters",
        [
            "run_key",
            "cluster_id",
            "attribution",
            "conclusion",
            "member_count",
            "distinct_photo_count",
            "photo_ids_json",
            "annotators_json",
            "class_labels_json",
            "pair_contexts_json",
        ],
        [
            (
                run_key,
                row["cluster_id"],
                row["attribution"],
                row["conclusion"],
                int(row["member_count"]),
                int(row["distinct_photo_count"]),
                _json(row["photo_ids"]),
                _json(row["annotators"]),
                _json(row["class_labels"]),
                _json(row["pair_contexts"]),
            )
            for row in snapshot.get("clusters", [])
        ],
    )
    member_rows: list[tuple[Any, ...]] = []
    for cluster in snapshot.get("clusters", []):
        for member in cluster["members"]:
            member_rows.append(
                (
                    run_key,
                    cluster["cluster_id"],
                    member["photo_id"],
                    member["box_id"],
                    member["annotator_id"],
                    member["label"],
                    float(member["x1"]),
                    float(member["y1"]),
                    float(member["x2"]),
                    float(member["y2"]),
                    _json(member.get("contexts", [])),
                )
            )
    _insert_rows(
        connection,
        "cluster_members",
        [
            "run_key",
            "cluster_id",
            "photo_id",
            "box_id",
            "annotator_id",
            "label",
            "x1",
            "y1",
            "x2",
            "y2",
            "contexts_json",
        ],
        member_rows,
    )
    _insert_rows(
        connection,
        "photo_rankings",
        [
            "run_key",
            "photo_id",
            "difficulty_rank",
            "annotator_count",
            "baseline_annotator",
            "consistency_rate",
            "denominator_mode",
            "category_entropy",
            "annotation_disagreement",
            "appearance_uncertainty",
            "joint_uncertainty_score",
            "matched_pairs",
            "unmatched_box_count",
            "category_confusion_pair_count",
            "systematic_cluster_ids_json",
            "random_typo_cluster_ids_json",
            "suggested_action",
            "suggested_action_zh",
            "trigger_sources_json",
            "is_difficult",
            "payload_json",
        ],
        [
            (
                run_key,
                row["photo_id"],
                int(row["difficulty_rank"]),
                int(row["annotator_count"]),
                row.get("baseline_annotator"),
                row.get("consistency_rate"),
                row["denominator_mode"],
                float(row["category_entropy"]),
                float(row["annotation_disagreement"]),
                float(row["appearance_uncertainty"]),
                float(row["joint_uncertainty_score"]),
                int(row["matched_pairs"]),
                int(row["unmatched_box_count"]),
                int(row["category_confusion_pair_count"]),
                _json(row["systematic_cluster_ids"]),
                _json(row["random_typo_cluster_ids"]),
                row["suggested_action"],
                row["suggested_action_zh"],
                _json(row["trigger_sources"]),
                int(bool(row["is_difficult"])),
                _json(row),
            )
            for row in snapshot.get("photo_rankings", [])
        ],
    )
    _insert_rows(
        connection,
        "annotator_summary",
        [
            "run_key",
            "annotator_id",
            "baseline_adoption_total",
            "historical_baseline_acceptances",
            "current_baseline_selected_photos",
            "current_baseline_boxes_adopted",
            "historical_consistency_rate",
            "current_consistency_rate",
            "combined_consistency_rate",
            "isolated_box_contribution",
            "insufficient_data",
            "needs_training",
            "training_hint",
            "payload_json",
        ],
        [
            (
                run_key,
                row["annotator_id"],
                int(row["baseline_adoption_total"]),
                int(row["historical_baseline_acceptances"]),
                int(row["current_baseline_selected_photos"]),
                int(row["current_baseline_boxes_adopted"]),
                row.get("historical_consistency_rate"),
                row.get("current_consistency_rate"),
                row.get("combined_consistency_rate"),
                int(row["isolated_box_contribution"]),
                int(bool(row["insufficient_data"])),
                int(bool(row["needs_training"])),
                row["training_hint"],
                _json(row),
            )
            for row in snapshot.get("annotator_summary", [])
        ],
    )


def persist_analysis(
    db_path: str | Path,
    snapshot: dict[str, Any],
) -> dict[str, Any]:
    """Persist first run or compare a deterministic rerun field by field."""

    connection = _connect(db_path)
    try:
        run_key = snapshot["run_key"]
        existing = connection.execute(
            "SELECT result_digest, snapshot_json FROM analysis_runs WHERE run_key = ?",
            (run_key,),
        ).fetchone()
        current_digest = _canonical_digest(snapshot)
        if existing is not None:
            previous_digest = existing["result_digest"]
            previous_snapshot = json.loads(existing["snapshot_json"])
            differences = json_differences(previous_snapshot, snapshot)
            attempt_number = connection.execute(
                "SELECT COUNT(*) + 2 FROM rerun_checks WHERE run_key = ?",
                (run_key,),
            ).fetchone()[0]
            connection.execute(
                """
                INSERT INTO rerun_checks (
                    run_key, attempt_number, checked_at, identical,
                    previous_digest, current_digest, difference_count, differences_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    run_key,
                    int(attempt_number),
                    _now(),
                    int(not differences),
                    previous_digest,
                    current_digest,
                    len(differences),
                    _json(differences),
                ),
            )
            connection.commit()
            return {
                "status": "compared",
                "run_key": run_key,
                "attempt_number": int(attempt_number),
                "identical": not differences,
                "previous_digest": previous_digest,
                "current_digest": current_digest,
                "difference_count": len(differences),
                "differences": differences,
            }
        with connection:
            _persist_snapshot(connection, snapshot)
        return {
            "status": "stored",
            "run_key": run_key,
            "attempt_number": 1,
            "identical": None,
            "previous_digest": None,
            "current_digest": current_digest,
            "difference_count": 0,
            "differences": [],
        }
    finally:
        connection.close()


def _latest_run(
    connection: sqlite3.Connection, batch_id: str | None = None
) -> sqlite3.Row | None:
    if batch_id is None:
        return connection.execute(
            "SELECT * FROM analysis_runs ORDER BY rowid DESC LIMIT 1"
        ).fetchone()
    return connection.execute(
        "SELECT * FROM analysis_runs WHERE batch_id = ? ORDER BY rowid DESC LIMIT 1",
        (batch_id,),
    ).fetchone()


def list_runs(db_path: str | Path) -> list[dict[str, Any]]:
    connection = _connect(db_path)
    try:
        rows = connection.execute(
            """
            SELECT run_key, batch_id, config_hash, input_digest, result_digest,
                   created_at, summary_json
            FROM analysis_runs ORDER BY rowid
            """
        ).fetchall()
        return [
            {
                "run_key": row["run_key"],
                "batch_id": row["batch_id"],
                "config_hash": row["config_hash"],
                "input_digest": row["input_digest"],
                "result_digest": row["result_digest"],
                "created_at": row["created_at"],
                "summary": json.loads(row["summary_json"]),
            }
            for row in rows
        ]
    finally:
        connection.close()


def query_batch(db_path: str | Path, batch_id: str) -> dict[str, Any]:
    connection = _connect(db_path)
    try:
        run = _latest_run(connection, batch_id)
        if run is None:
            return {"found": False, "batch_id": batch_id}
        run_key = run["run_key"]
        metrics = [
            json.loads(row["payload_json"])
            for row in connection.execute(
                """
                SELECT payload_json FROM consistency_metrics
                WHERE run_key = ? ORDER BY
                    CASE scope WHEN 'batch' THEN 0 WHEN 'class' THEN 1
                    WHEN 'photo' THEN 2 ELSE 3 END,
                    scope_key
                """,
                (run_key,),
            ).fetchall()
        ]
        cluster_rows = []
        for row in connection.execute(
            "SELECT * FROM clusters WHERE run_key = ? ORDER BY cluster_id",
            (run_key,),
        ).fetchall():
            members = [
                {
                    "photo_id": member["photo_id"],
                    "box_id": member["box_id"],
                    "annotator_id": member["annotator_id"],
                    "label": member["label"],
                    "x1": member["x1"],
                    "y1": member["y1"],
                    "x2": member["x2"],
                    "y2": member["y2"],
                    "contexts": json.loads(member["contexts_json"]),
                }
                for member in connection.execute(
                    """
                    SELECT * FROM cluster_members
                    WHERE run_key = ? AND cluster_id = ?
                    ORDER BY photo_id, annotator_id, box_id
                    """,
                    (run_key, row["cluster_id"]),
                ).fetchall()
            ]
            cluster_rows.append(
                {
                    "cluster_id": row["cluster_id"],
                    "attribution": row["attribution"],
                    "conclusion": row["conclusion"],
                    "member_count": row["member_count"],
                    "distinct_photo_count": row["distinct_photo_count"],
                    "photo_ids": json.loads(row["photo_ids_json"]),
                    "annotators": json.loads(row["annotators_json"]),
                    "class_labels": json.loads(row["class_labels_json"]),
                    "pair_contexts": json.loads(row["pair_contexts_json"]),
                    "members": members,
                }
            )
        annotators = [
            json.loads(row["payload_json"])
            for row in connection.execute(
                """
                SELECT payload_json FROM annotator_summary
                WHERE run_key = ? ORDER BY annotator_id
                """,
                (run_key,),
            ).fetchall()
        ]
        ranking = [
            json.loads(row["payload_json"])
            for row in connection.execute(
                """
                SELECT payload_json FROM photo_rankings
                WHERE run_key = ? ORDER BY difficulty_rank
                """,
                (run_key,),
            ).fetchall()
        ]
        anomalies = [
            dict(row)
            for row in connection.execute(
                """
                SELECT ordinal, code, description, photo_id, annotator_id,
                       box_id, record_id, field, message
                FROM parse_anomalies WHERE run_key = ? ORDER BY ordinal
                """,
                (run_key,),
            ).fetchall()
        ]
        latest_check_row = connection.execute(
            """
            SELECT attempt_number, checked_at, identical, previous_digest,
                   current_digest, difference_count, differences_json
            FROM rerun_checks WHERE run_key = ?
            ORDER BY attempt_number DESC LIMIT 1
            """,
            (run_key,),
        ).fetchone()
        latest_check = (
            {
                "attempt_number": latest_check_row["attempt_number"],
                "checked_at": latest_check_row["checked_at"],
                "identical": bool(latest_check_row["identical"]),
                "previous_digest": latest_check_row["previous_digest"],
                "current_digest": latest_check_row["current_digest"],
                "difference_count": latest_check_row["difference_count"],
                "differences": json.loads(latest_check_row["differences_json"]),
            }
            if latest_check_row is not None
            else None
        )
        return {
            "found": True,
            "run_key": run_key,
            "batch_id": run["batch_id"],
            "config_hash": run["config_hash"],
            "input_digest": run["input_digest"],
            "result_digest": run["result_digest"],
            "created_at": run["created_at"],
            "summary": json.loads(run["summary_json"]),
            "metrics": metrics,
            "clusters": cluster_rows,
            "annotator_summary": annotators,
            "photo_rankings": ranking,
            "parse_anomalies": anomalies,
            "latest_rerun_check": latest_check,
        }
    finally:
        connection.close()


def query_photo(
    db_path: str | Path,
    batch_id: str,
    photo_id: str,
) -> dict[str, Any]:
    connection = _connect(db_path)
    try:
        run = _latest_run(connection, batch_id)
        if run is None:
            return {"found": False, "batch_id": batch_id, "photo_id": photo_id}
        run_key = run["run_key"]
        photo_baseline = connection.execute(
            "SELECT * FROM photo_baselines WHERE run_key = ? AND photo_id = ?",
            (run_key, photo_id),
        ).fetchone()
        ranking_row = connection.execute(
            "SELECT payload_json FROM photo_rankings WHERE run_key = ? AND photo_id = ?",
            (run_key, photo_id),
        ).fetchone()
        if photo_baseline is None and ranking_row is None:
            return {
                "found": False,
                "run_key": run_key,
                "batch_id": batch_id,
                "photo_id": photo_id,
            }
        baseline = {
            "photo_id": photo_baseline["photo_id"],
            "baseline_annotator": photo_baseline["baseline_annotator"],
            "annotator_ids": json.loads(photo_baseline["annotator_ids_json"]),
            "annotator_box_counts": json.loads(photo_baseline["annotator_box_counts_json"]),
            "peer_annotator_count": photo_baseline["peer_annotator_count"],
            "single_annotator_branch": bool(photo_baseline["single_annotator_branch"]),
        } if photo_baseline is not None else None
        matches = [
            dict(row)
            for row in connection.execute(
                """
                SELECT pair_id, baseline_annotator, peer_annotator,
                       baseline_box_id, peer_box_id, baseline_label, peer_label,
                       label, iou
                FROM box_matches WHERE run_key = ? AND photo_id = ?
                ORDER BY baseline_annotator, peer_annotator, baseline_box_id
                """,
                (run_key, photo_id),
            ).fetchall()
        ]
        unmatched = [
            dict(row)
            for row in connection.execute(
                """
                SELECT baseline_annotator, peer_annotator, side, box_id,
                       annotator_id, label, x1, y1, x2, y2, reason
                FROM unmatched_boxes WHERE run_key = ? AND photo_id = ?
                ORDER BY baseline_annotator, peer_annotator, side, box_id
                """,
                (run_key, photo_id),
            ).fetchall()
        ]
        confusions = [
            dict(row)
            for row in connection.execute(
                """
                SELECT baseline_annotator, peer_annotator, baseline_box_id,
                       peer_box_id, baseline_label, peer_label, iou
                FROM category_confusions WHERE run_key = ? AND photo_id = ?
                ORDER BY baseline_annotator, peer_annotator, baseline_box_id
                """,
                (run_key, photo_id),
            ).fetchall()
        ]
        metrics = [
            json.loads(row["payload_json"])
            for row in connection.execute(
                """
                SELECT payload_json FROM consistency_metrics
                WHERE run_key = ? AND (
                    photo_id = ? OR scope_key = ? OR scope_key LIKE ?
                )
                ORDER BY scope, scope_key
                """,
                (run_key, photo_id, photo_id, f"{photo_id}|%"),
            ).fetchall()
        ]
        anomalies = [
            dict(row)
            for row in connection.execute(
                """
                SELECT ordinal, code, description, photo_id, annotator_id,
                       box_id, record_id, field, message
                FROM parse_anomalies
                WHERE run_key = ? AND photo_id = ?
                ORDER BY ordinal
                """,
                (run_key, photo_id),
            ).fetchall()
        ]
        clusters = []
        for row in connection.execute(
            """
            SELECT DISTINCT c.* FROM clusters c
            JOIN cluster_members m
              ON c.run_key = m.run_key AND c.cluster_id = m.cluster_id
            WHERE c.run_key = ? AND m.photo_id = ?
            ORDER BY c.cluster_id
            """,
            (run_key, photo_id),
        ).fetchall():
            members = [
                {
                    "photo_id": member["photo_id"],
                    "box_id": member["box_id"],
                    "annotator_id": member["annotator_id"],
                    "label": member["label"],
                    "x1": member["x1"],
                    "y1": member["y1"],
                    "x2": member["x2"],
                    "y2": member["y2"],
                    "contexts": json.loads(member["contexts_json"]),
                }
                for member in connection.execute(
                    """
                    SELECT * FROM cluster_members
                    WHERE run_key = ? AND cluster_id = ?
                    ORDER BY photo_id, annotator_id, box_id
                    """,
                    (run_key, row["cluster_id"]),
                ).fetchall()
            ]
            clusters.append(
                {
                    "cluster_id": row["cluster_id"],
                    "attribution": row["attribution"],
                    "conclusion": row["conclusion"],
                    "member_count": row["member_count"],
                    "distinct_photo_count": row["distinct_photo_count"],
                    "photo_ids": json.loads(row["photo_ids_json"]),
                    "annotators": json.loads(row["annotators_json"]),
                    "class_labels": json.loads(row["class_labels_json"]),
                    "pair_contexts": json.loads(row["pair_contexts_json"]),
                    "members": members,
                }
            )
        return {
            "found": True,
            "run_key": run_key,
            "batch_id": batch_id,
            "photo_id": photo_id,
            "baseline": baseline,
            "ranking": json.loads(ranking_row["payload_json"]) if ranking_row else None,
            "matches": matches,
            "unmatched_boxes": unmatched,
            "category_confusions": confusions,
            "parse_anomalies": anomalies,
            "metrics": metrics,
            "clusters": clusters,
        }
    finally:
        connection.close()
