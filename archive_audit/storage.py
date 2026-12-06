"""SQLite 持久化、按批次原子提交与本地查询支持。"""

from __future__ import annotations

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Iterable

from .kernel import verification_signature


SCHEMA_SQL = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS schema_meta (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS runs (
    run_id TEXT PRIMARY KEY,
    mode TEXT NOT NULL,
    started_at TEXT NOT NULL,
    finished_at TEXT,
    status TEXT NOT NULL,
    input_fingerprint TEXT,
    total_batches INTEGER NOT NULL DEFAULT 0,
    committed_batches INTEGER NOT NULL DEFAULT 0,
    affected_batch_ids_json TEXT
);

CREATE TABLE IF NOT EXISTS batch_commits (
    run_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    fingerprint TEXT,
    committed_at TEXT NOT NULL,
    PRIMARY KEY (run_id, batch_id)
);

CREATE TABLE IF NOT EXISTS batches (
    batch_id TEXT PRIMARY KEY,
    title TEXT,
    declared_page_count INTEGER,
    expected_pages_json TEXT,
    observed_pages_json TEXT,
    data_defect INTEGER NOT NULL DEFAULT 0,
    defect_reasons_json TEXT,
    owner_cluster_id TEXT,
    ownership_basis TEXT,
    ownership_basis_label TEXT,
    assembly_complete INTEGER,
    owner_rank_json TEXT,
    input_fingerprint TEXT,
    updated_run_id TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS page_map (
    batch_id TEXT NOT NULL,
    page_no TEXT NOT NULL,
    is_declared INTEGER NOT NULL,
    clusters_json TEXT NOT NULL,
    PRIMARY KEY (batch_id, page_no)
);

CREATE TABLE IF NOT EXISTS page_coverage (
    batch_id TEXT NOT NULL,
    cluster_id TEXT NOT NULL,
    covered_page_count INTEGER NOT NULL,
    declared_page_count INTEGER NOT NULL,
    completeness REAL NOT NULL,
    observed_page_count INTEGER NOT NULL,
    actual_completeness REAL NOT NULL,
    replica_total INTEGER NOT NULL,
    is_full INTEGER NOT NULL,
    pages_json TEXT NOT NULL,
    missing_pages_json TEXT NOT NULL,
    extra_pages_json TEXT NOT NULL,
    node_ids_json TEXT NOT NULL,
    effective_covered_page_count INTEGER,
    effective_completeness REAL,
    effective_is_full INTEGER,
    effective_pages_json TEXT,
    PRIMARY KEY (batch_id, cluster_id)
);

CREATE INDEX IF NOT EXISTS idx_page_coverage_cluster
    ON page_coverage(cluster_id, batch_id);

CREATE TABLE IF NOT EXISTS task_findings (
    task_id TEXT PRIMARY KEY,
    batch_id TEXT NOT NULL,
    cluster_id TEXT NOT NULL,
    node_id TEXT,
    task_status TEXT,
    progress_pages INTEGER NOT NULL DEFAULT 0,
    exec_covered_page_count INTEGER NOT NULL DEFAULT 0,
    exec_is_full INTEGER NOT NULL DEFAULT 0,
    exec_effective_covered_page_count INTEGER NOT NULL DEFAULT 0,
    conflict_flags_json TEXT NOT NULL,
    verdict TEXT NOT NULL,
    verdict_label TEXT NOT NULL,
    reason_codes_json TEXT NOT NULL,
    reason TEXT,
    recommended_cluster_id TEXT,
    run_id TEXT,
    updated_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_task_findings_batch ON task_findings(batch_id, task_id);
CREATE INDEX IF NOT EXISTS idx_task_findings_verdict ON task_findings(verdict);

CREATE TABLE IF NOT EXISTS fault_impacts (
    batch_id TEXT PRIMARY KEY,
    paths_json TEXT NOT NULL,
    trigger_event_ids_json TEXT NOT NULL,
    offline_nodes_json TEXT NOT NULL,
    faulty_clusters_json TEXT NOT NULL,
    run_id TEXT,
    updated_at TEXT
);

CREATE TABLE IF NOT EXISTS migration_recommendations (
    batch_id TEXT PRIMARY KEY,
    action TEXT NOT NULL,
    action_label TEXT NOT NULL,
    target_cluster_id TEXT,
    rollback_cluster_id TEXT,
    complete_coverage_pages INTEGER,
    batch_progress_pages INTEGER NOT NULL DEFAULT 0,
    current_coverage_pages INTEGER NOT NULL DEFAULT 0,
    effective_current_coverage_pages INTEGER NOT NULL DEFAULT 0,
    target_gap_pages_json TEXT NOT NULL,
    gap_pages_json TEXT NOT NULL,
    missing_pages_json TEXT NOT NULL,
    trigger_event_ids_json TEXT NOT NULL,
    rationale TEXT,
    details_json TEXT,
    run_id TEXT,
    updated_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_recommendations_action ON migration_recommendations(action);
CREATE INDEX IF NOT EXISTS idx_recommendations_target ON migration_recommendations(target_cluster_id);

CREATE TABLE IF NOT EXISTS change_history (
    history_id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_id TEXT NOT NULL,
    run_id TEXT,
    changed_at TEXT NOT NULL,
    change_kind TEXT NOT NULL,
    trigger_type TEXT,
    trigger_event_id TEXT,
    trigger_event_ids_json TEXT NOT NULL,
    changed_fields_json TEXT NOT NULL,
    before_json TEXT,
    after_json TEXT
);

CREATE INDEX IF NOT EXISTS idx_change_history_batch
    ON change_history(batch_id, changed_at, history_id);

CREATE TABLE IF NOT EXISTS history_triggers (
    history_id INTEGER NOT NULL,
    trigger_type TEXT NOT NULL,
    trigger_event_id TEXT NOT NULL,
    PRIMARY KEY (history_id, trigger_event_id)
);

CREATE INDEX IF NOT EXISTS idx_history_triggers_event
    ON history_triggers(trigger_event_id);

CREATE TABLE IF NOT EXISTS coverage_check_runs (
    check_run_id TEXT PRIMARY KEY,
    checked_at TEXT NOT NULL,
    batch_count INTEGER NOT NULL,
    difference_count INTEGER NOT NULL,
    report_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS coverage_check_diffs (
    check_run_id TEXT NOT NULL,
    batch_id TEXT NOT NULL,
    field_name TEXT NOT NULL,
    main_value TEXT,
    checker_value TEXT,
    PRIMARY KEY (check_run_id, batch_id, field_name)
);

CREATE VIEW IF NOT EXISTS v_batch_ownership AS
SELECT
    b.batch_id,
    b.title,
    b.declared_page_count,
    b.data_defect,
    b.defect_reasons_json,
    b.owner_cluster_id,
    b.ownership_basis,
    b.ownership_basis_label,
    b.assembly_complete,
    pc.covered_page_count AS owner_covered_page_count,
    pc.completeness AS owner_completeness,
    pc.is_full AS owner_is_full,
    pc.effective_covered_page_count AS owner_effective_covered_page_count
FROM batches b
LEFT JOIN page_coverage pc
    ON pc.batch_id = b.batch_id AND pc.cluster_id = b.owner_cluster_id;

CREATE VIEW IF NOT EXISTS v_page_coverage AS
SELECT
    batch_id,
    cluster_id,
    covered_page_count,
    declared_page_count,
    completeness,
    replica_total,
    is_full,
    pages_json,
    missing_pages_json,
    extra_pages_json,
    node_ids_json,
    effective_covered_page_count,
    effective_completeness,
    effective_is_full,
    effective_pages_json
FROM page_coverage;

CREATE VIEW IF NOT EXISTS v_task_conflicts AS
SELECT
    task_id,
    batch_id,
    cluster_id,
    node_id,
    task_status,
    progress_pages,
    conflict_flags_json,
    verdict,
    verdict_label,
    reason,
    recommended_cluster_id
FROM task_findings
WHERE conflict_flags_json <> '[]';

CREATE VIEW IF NOT EXISTS v_migration_recommendations AS
SELECT
    batch_id,
    action,
    action_label,
    target_cluster_id,
    rollback_cluster_id,
    complete_coverage_pages,
    batch_progress_pages,
    current_coverage_pages,
    gap_pages_json,
    target_gap_pages_json,
    missing_pages_json,
    trigger_event_ids_json,
    rationale,
    updated_at
FROM migration_recommendations;

CREATE VIEW IF NOT EXISTS v_batch_history AS
SELECT
    h.history_id,
    h.batch_id,
    h.run_id,
    h.changed_at,
    h.change_kind,
    h.trigger_type,
    h.trigger_event_id,
    h.trigger_event_ids_json,
    h.changed_fields_json,
    ht.trigger_event_id AS normalized_trigger_event_id
FROM change_history h
LEFT JOIN history_triggers ht ON ht.history_id = h.history_id;
"""


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


def new_run_id(prefix: str) -> str:
    return f"{prefix}-{datetime.now().strftime('%Y%m%dT%H%M%S')}-{uuid.uuid4().hex[:8]}"


def file_fingerprint(paths: Iterable[str | Path]) -> str:
    digest = hashlib.sha256()
    for path in paths:
        digest.update(Path(path).read_bytes())
        digest.update(b"\0")
    return digest.hexdigest()


def connect(db_path: str | Path, read_only: bool = False) -> sqlite3.Connection:
    path = Path(db_path)
    if read_only:
        if not path.exists():
            raise FileNotFoundError(f"SQLite 数据库不存在: {path}")
        uri = f"file:{path.resolve()}?mode=ro"
        conn = sqlite3.connect(uri, uri=True, isolation_level=None)
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(path, isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    if not read_only:
        init_db(conn)
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA_SQL)
    conn.execute(
        "INSERT OR IGNORE INTO schema_meta(key, value) VALUES('schema_version', '1')"
    )


def create_run(
    conn: sqlite3.Connection,
    run_id: str,
    mode: str,
    fingerprint: str,
    total_batches: int,
    affected_batch_ids: list[str] | None = None,
) -> None:
    conn.execute(
        """
        INSERT INTO runs(
            run_id, mode, started_at, status, input_fingerprint,
            total_batches, committed_batches, affected_batch_ids_json
        ) VALUES (?, ?, ?, 'running', ?, ?, 0, ?)
        """,
        (
            run_id,
            mode,
            now_iso(),
            fingerprint,
            total_batches,
            json.dumps(affected_batch_ids or [], ensure_ascii=False),
        ),
    )


def find_resumable_verify_run(conn: sqlite3.Connection, fingerprint: str) -> str | None:
    row = conn.execute(
        """
        SELECT run_id FROM runs
        WHERE mode = 'verify' AND status = 'running' AND input_fingerprint = ?
        ORDER BY started_at DESC, rowid DESC
        LIMIT 1
        """,
        (fingerprint,),
    ).fetchone()
    return row["run_id"] if row else None


def committed_batch_ids(conn: sqlite3.Connection, run_id: str) -> set[str]:
    rows = conn.execute(
        "SELECT batch_id FROM batch_commits WHERE run_id = ? ORDER BY seq",
        (run_id,),
    ).fetchall()
    return {row["batch_id"] for row in rows}


def update_run_progress(conn: sqlite3.Connection, run_id: str, committed_count: int) -> None:
    conn.execute(
        "UPDATE runs SET committed_batches = ? WHERE run_id = ?",
        (committed_count, run_id),
    )


def complete_run(conn: sqlite3.Connection, run_id: str, total: int, committed: int) -> None:
    conn.execute(
        """
        UPDATE runs
        SET finished_at = ?, status = 'completed', total_batches = ?, committed_batches = ?
        WHERE run_id = ?
        """,
        (now_iso(), total, committed, run_id),
    )


def _trigger_type(trigger_id: str) -> str:
    upper = trigger_id.upper()
    if "COPY" in upper or "REPLICA" in upper or "CHANGE" in upper:
        return "replica_change"
    if "EVT" in upper or "FAULT" in upper or "NODE" in upper or "RECOVER" in upper:
        return "node_event"
    return "manual_trigger"


def _fetch_prior_signature(conn: sqlite3.Connection, batch_id: str) -> dict[str, Any] | None:
    batch = conn.execute(
        "SELECT * FROM batches WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    if batch is None:
        return None
    coverage = {
        row["cluster_id"]: int(row["covered_page_count"])
        for row in conn.execute(
            "SELECT cluster_id, covered_page_count FROM page_coverage WHERE batch_id = ?",
            (batch_id,),
        )
    }
    tasks = {
        row["task_id"]: row["verdict"]
        for row in conn.execute(
            "SELECT task_id, verdict FROM task_findings WHERE batch_id = ? ORDER BY task_id",
            (batch_id,),
        )
    }
    recommendation = conn.execute(
        "SELECT action FROM migration_recommendations WHERE batch_id = ?",
        (batch_id,),
    ).fetchone()
    return {
        "owner_cluster_id": batch["owner_cluster_id"],
        "ownership_basis": batch["ownership_basis"],
        "page_coverage_count": coverage,
        "task_conclusions": tasks,
        "recommendation_action": recommendation["action"] if recommendation else None,
    }


def _changed_fields(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    fields: list[str] = []
    for key in (
        "owner_cluster_id",
        "ownership_basis",
        "page_coverage_count",
        "task_conclusions",
        "recommendation_action",
    ):
        if before.get(key) != after.get(key):
            fields.append(key)
    return fields


def _insert_history(
    conn: sqlite3.Connection,
    batch_id: str,
    run_id: str,
    change_kind: str,
    changed_fields: list[str],
    before: dict[str, Any] | None,
    after: dict[str, Any],
    trigger_ids: list[str],
) -> int:
    primary_trigger = trigger_ids[0] if trigger_ids else None
    cursor = conn.execute(
        """
        INSERT INTO change_history(
            batch_id, run_id, changed_at, change_kind, trigger_type,
            trigger_event_id, trigger_event_ids_json, changed_fields_json,
            before_json, after_json
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            run_id,
            now_iso(),
            change_kind,
            _trigger_type(primary_trigger) if primary_trigger else "scheduled_verification",
            primary_trigger,
            json.dumps(trigger_ids, ensure_ascii=False),
            json.dumps(changed_fields, ensure_ascii=False),
            json.dumps(before, ensure_ascii=False) if before is not None else None,
            json.dumps(after, ensure_ascii=False),
        ),
    )
    history_id = int(cursor.lastrowid)
    for trigger_id in trigger_ids:
        conn.execute(
            "INSERT OR IGNORE INTO history_triggers(history_id, trigger_type, trigger_event_id) VALUES (?, ?, ?)",
            (history_id, _trigger_type(trigger_id), trigger_id),
        )
    return history_id


def persist_batch_result(
    conn: sqlite3.Connection,
    run_id: str,
    result: dict[str, Any],
    seq: int,
    fingerprint: str,
    extra_trigger_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """在单个事务内替换一个批次的全部视图并提交批次提交记录。"""
    batch_id = result["batch_id"]
    owner = result.get("owner") or {}
    impact = result.get("fault_impact") or {}
    recommendation = result.get("recommendation")
    trigger_ids = sorted(
        set(result.get("trigger_event_ids", [])) | set(extra_trigger_ids or [])
    )

    conn.execute("BEGIN IMMEDIATE")
    try:
        prior_signature = _fetch_prior_signature(conn, batch_id)

        for table in (
            "page_map",
            "page_coverage",
            "task_findings",
            "fault_impacts",
            "migration_recommendations",
        ):
            conn.execute(f"DELETE FROM {table} WHERE batch_id = ?", (batch_id,))

        conn.execute(
            """
            INSERT INTO batches(
                batch_id, title, declared_page_count, expected_pages_json, observed_pages_json,
                data_defect, defect_reasons_json, owner_cluster_id, ownership_basis,
                ownership_basis_label, assembly_complete, owner_rank_json,
                input_fingerprint, updated_run_id, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(batch_id) DO UPDATE SET
                title=excluded.title,
                declared_page_count=excluded.declared_page_count,
                expected_pages_json=excluded.expected_pages_json,
                observed_pages_json=excluded.observed_pages_json,
                data_defect=excluded.data_defect,
                defect_reasons_json=excluded.defect_reasons_json,
                owner_cluster_id=excluded.owner_cluster_id,
                ownership_basis=excluded.ownership_basis,
                ownership_basis_label=excluded.ownership_basis_label,
                assembly_complete=excluded.assembly_complete,
                owner_rank_json=excluded.owner_rank_json,
                input_fingerprint=excluded.input_fingerprint,
                updated_run_id=excluded.updated_run_id,
                updated_at=excluded.updated_at
            """,
            (
                batch_id,
                result.get("title", ""),
                result.get("declared_page_count", 0),
                json.dumps(result.get("expected_pages", []), ensure_ascii=False),
                json.dumps(result.get("observed_pages", []), ensure_ascii=False),
                1 if result.get("data_defect") else 0,
                json.dumps(result.get("defect_reasons", []), ensure_ascii=False),
                owner.get("owner_cluster_id"),
                owner.get("ownership_basis"),
                owner.get("ownership_basis_label"),
                1 if owner.get("assembly_complete") else 0,
                json.dumps(owner.get("ranked_clusters", []), ensure_ascii=False),
                fingerprint,
                run_id,
                now_iso(),
            ),
        )

        for page in result.get("page_map", []):
            conn.execute(
                "INSERT INTO page_map(batch_id, page_no, is_declared, clusters_json) VALUES (?, ?, ?, ?)",
                (
                    batch_id,
                    str(page["page"]),
                    1 if page.get("declared") else 0,
                    json.dumps(page.get("clusters", []), ensure_ascii=False),
                ),
            )

        effective_by_id = {
            metric["cluster_id"]: metric
            for metric in result.get("effective_cluster_coverage", [])
        }
        for metric in result.get("cluster_coverage", []):
            effective = effective_by_id.get(metric["cluster_id"]) or {
                "covered_page_count": 0,
                "completeness": 0.0,
                "is_full": False,
                "pages": [],
            }
            conn.execute(
                """
                INSERT INTO page_coverage(
                    batch_id, cluster_id, covered_page_count, declared_page_count,
                    completeness, observed_page_count, actual_completeness, replica_total,
                    is_full, pages_json, missing_pages_json, extra_pages_json, node_ids_json,
                    effective_covered_page_count, effective_completeness, effective_is_full,
                    effective_pages_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    metric["cluster_id"],
                    metric["covered_page_count"],
                    metric["declared_page_count"],
                    metric["completeness"],
                    metric["observed_page_count"],
                    metric["actual_completeness"],
                    metric["replica_total"],
                    1 if metric["is_full"] else 0,
                    json.dumps(metric["pages"], ensure_ascii=False),
                    json.dumps(metric["missing_pages"], ensure_ascii=False),
                    json.dumps(metric["extra_pages"], ensure_ascii=False),
                    json.dumps(metric["node_ids"], ensure_ascii=False),
                    effective.get("covered_page_count"),
                    effective.get("completeness"),
                    1 if effective.get("is_full") else 0,
                    json.dumps(effective.get("pages", []), ensure_ascii=False),
                ),
            )

        for task in result.get("task_findings", []):
            conn.execute(
                """
                INSERT INTO task_findings(
                    task_id, batch_id, cluster_id, node_id, task_status, progress_pages,
                    exec_covered_page_count, exec_is_full, exec_effective_covered_page_count,
                    conflict_flags_json, verdict, verdict_label, reason_codes_json, reason,
                    recommended_cluster_id, run_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(task_id) DO UPDATE SET
                    batch_id=excluded.batch_id,
                    cluster_id=excluded.cluster_id,
                    node_id=excluded.node_id,
                    task_status=excluded.task_status,
                    progress_pages=excluded.progress_pages,
                    exec_covered_page_count=excluded.exec_covered_page_count,
                    exec_is_full=excluded.exec_is_full,
                    exec_effective_covered_page_count=excluded.exec_effective_covered_page_count,
                    conflict_flags_json=excluded.conflict_flags_json,
                    verdict=excluded.verdict,
                    verdict_label=excluded.verdict_label,
                    reason_codes_json=excluded.reason_codes_json,
                    reason=excluded.reason,
                    recommended_cluster_id=excluded.recommended_cluster_id,
                    run_id=excluded.run_id,
                    updated_at=excluded.updated_at
                """,
                (
                    task["task_id"],
                    batch_id,
                    task["cluster_id"],
                    task.get("node_id"),
                    task.get("task_status"),
                    task.get("progress_pages", 0),
                    task.get("exec_covered_page_count", 0),
                    1 if task.get("exec_is_full") else 0,
                    task.get("exec_effective_covered_page_count", 0),
                    json.dumps(task.get("conflict_flags", []), ensure_ascii=False),
                    task["verdict"],
                    task["verdict_label"],
                    json.dumps(task.get("reason_codes", []), ensure_ascii=False),
                    task.get("reason"),
                    task.get("recommended_cluster_id"),
                    run_id,
                    now_iso(),
                ),
            )

        if impact.get("affected"):
            conn.execute(
                """
                INSERT INTO fault_impacts(
                    batch_id, paths_json, trigger_event_ids_json, offline_nodes_json,
                    faulty_clusters_json, run_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    json.dumps(impact.get("paths", []), ensure_ascii=False),
                    json.dumps(impact.get("trigger_event_ids", []), ensure_ascii=False),
                    json.dumps(impact.get("offline_nodes", []), ensure_ascii=False),
                    json.dumps(impact.get("faulty_clusters", []), ensure_ascii=False),
                    run_id,
                    now_iso(),
                ),
            )

        if recommendation:
            conn.execute(
                """
                INSERT INTO migration_recommendations(
                    batch_id, action, action_label, target_cluster_id, rollback_cluster_id,
                    complete_coverage_pages, batch_progress_pages, current_coverage_pages,
                    effective_current_coverage_pages, target_gap_pages_json, gap_pages_json,
                    missing_pages_json, trigger_event_ids_json, rationale, details_json,
                    run_id, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    recommendation["action"],
                    recommendation["action_label"],
                    recommendation.get("target_cluster_id"),
                    recommendation.get("rollback_cluster_id"),
                    recommendation.get("complete_coverage_pages"),
                    recommendation.get("batch_progress_pages", 0),
                    recommendation.get("current_coverage_pages", 0),
                    recommendation.get("effective_current_coverage_pages", 0),
                    json.dumps(recommendation.get("target_gap_pages", []), ensure_ascii=False),
                    json.dumps(recommendation.get("gap_pages", []), ensure_ascii=False),
                    json.dumps(recommendation.get("missing_pages", []), ensure_ascii=False),
                    json.dumps(recommendation.get("trigger_event_ids", []), ensure_ascii=False),
                    recommendation.get("rationale"),
                    json.dumps(recommendation.get("details", {}), ensure_ascii=False),
                    run_id,
                    now_iso(),
                ),
            )

        conn.execute(
            """
            INSERT INTO batch_commits(run_id, batch_id, seq, fingerprint, committed_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id, batch_id) DO UPDATE SET
                seq=excluded.seq,
                fingerprint=excluded.fingerprint,
                committed_at=excluded.committed_at
            """,
            (run_id, batch_id, seq, fingerprint, now_iso()),
        )

        full_signature = verification_signature(result)
        new_signature = {
            key: full_signature[key]
            for key in (
                "owner_cluster_id",
                "ownership_basis",
                "page_coverage_count",
                "task_conclusions",
                "recommendation_action",
            )
        }
        history_id: int | None = None
        changed_fields: list[str] = []
        if prior_signature is None:
            history_id = _insert_history(
                conn,
                batch_id,
                run_id,
                "initial_verification",
                ["all"],
                None,
                new_signature,
                trigger_ids,
            )
        elif prior_signature != new_signature:
            changed_fields = _changed_fields(prior_signature, new_signature)
            if changed_fields:
                history_id = _insert_history(
                    conn,
                    batch_id,
                    run_id,
                    "recompute_change",
                    changed_fields,
                    prior_signature,
                    new_signature,
                    trigger_ids,
                )

        conn.commit()
        return {
            "batch_id": batch_id,
            "history_id": history_id,
            "changed_fields": changed_fields,
            "trigger_event_ids": trigger_ids,
        }
    except Exception:
        conn.rollback()
        raise


def all_batch_ids(conn: sqlite3.Connection) -> set[str]:
    return {row["batch_id"] for row in conn.execute("SELECT batch_id FROM batches")}


def delete_batch_result(
    conn: sqlite3.Connection,
    run_id: str,
    batch_id: str,
    seq: int,
    fingerprint: str,
    extra_trigger_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    """在单个事务中删除批次当前视图，并保留删除历史与提交记录。"""
    trigger_ids = sorted(
        set(extra_trigger_ids or []) | {f"BATCH-DELETE-{batch_id}"}
    )
    conn.execute("BEGIN IMMEDIATE")
    try:
        prior_signature = _fetch_prior_signature(conn, batch_id)
        for table in (
            "page_map",
            "page_coverage",
            "task_findings",
            "fault_impacts",
            "migration_recommendations",
        ):
            conn.execute(f"DELETE FROM {table} WHERE batch_id = ?", (batch_id,))
        conn.execute("DELETE FROM batches WHERE batch_id = ?", (batch_id,))
        conn.execute(
            """
            INSERT INTO batch_commits(run_id, batch_id, seq, fingerprint, committed_at)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(run_id, batch_id) DO UPDATE SET
                seq=excluded.seq,
                fingerprint=excluded.fingerprint,
                committed_at=excluded.committed_at
            """,
            (run_id, batch_id, seq, fingerprint, now_iso()),
        )
        history_id = _insert_history(
            conn,
            batch_id,
            run_id,
            "batch_deleted",
            ["batch_presence"],
            prior_signature,
            None,
            trigger_ids,
        )
        conn.commit()
        return {
            "batch_id": batch_id,
            "history_id": history_id,
            "changed_fields": ["batch_presence"],
            "trigger_event_ids": trigger_ids,
        }
    except Exception:
        conn.rollback()
        raise


def db_summary(conn: sqlite3.Connection) -> dict[str, Any]:
    def scalar(sql: str, params: tuple[Any, ...] = ()) -> Any:
        row = conn.execute(sql, params).fetchone()
        return row[0] if row else 0

    verdict_rows = conn.execute(
        "SELECT verdict, COUNT(*) AS count FROM task_findings GROUP BY verdict"
    ).fetchall()
    action_rows = conn.execute(
        "SELECT action, COUNT(*) AS count FROM migration_recommendations GROUP BY action"
    ).fetchall()
    basis_rows = conn.execute(
        "SELECT ownership_basis, COUNT(*) AS count FROM batches GROUP BY ownership_basis"
    ).fetchall()
    return {
        "batch_count": scalar("SELECT COUNT(*) FROM batches"),
        "data_defect_count": scalar("SELECT COUNT(*) FROM batches WHERE data_defect = 1"),
        "owner_basis_counts": {row["ownership_basis"]: row["count"] for row in basis_rows},
        "task_count": scalar("SELECT COUNT(*) FROM task_findings"),
        "conflict_task_count": scalar(
            "SELECT COUNT(*) FROM task_findings WHERE conflict_flags_json <> '[]'"
        ),
        "verdict_counts": {row["verdict"]: row["count"] for row in verdict_rows},
        "affected_batch_count": scalar("SELECT COUNT(*) FROM fault_impacts"),
        "recommendation_count": scalar("SELECT COUNT(*) FROM migration_recommendations"),
        "recommendation_action_counts": {row["action"]: row["count"] for row in action_rows},
        "history_count": scalar("SELECT COUNT(*) FROM change_history"),
        "latest_run": dict(
            conn.execute(
                "SELECT run_id, mode, status, started_at, finished_at, total_batches, committed_batches "
                "FROM runs ORDER BY started_at DESC, rowid DESC LIMIT 1"
            ).fetchone()
        ) if conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] else None,
    }


def query_batch(conn: sqlite3.Connection, batch_id: str) -> dict[str, Any] | None:
    batch_row = conn.execute("SELECT * FROM batches WHERE batch_id = ?", (batch_id,)).fetchone()
    if batch_row is None:
        return None
    batch = dict(batch_row)
    for key in ("expected_pages_json", "observed_pages_json", "defect_reasons_json", "owner_rank_json"):
        if batch.get(key):
            batch[key.removesuffix("_json")] = json.loads(batch[key])
    coverage = [dict(row) for row in conn.execute(
        "SELECT * FROM page_coverage WHERE batch_id = ? ORDER BY cluster_id", (batch_id,)
    )]
    for row in coverage:
        for key in ("pages_json", "missing_pages_json", "extra_pages_json", "node_ids_json", "effective_pages_json"):
            if row.get(key):
                row[key.removesuffix("_json")] = json.loads(row[key])
    tasks = [dict(row) for row in conn.execute(
        "SELECT * FROM task_findings WHERE batch_id = ? ORDER BY task_id", (batch_id,)
    )]
    for task in tasks:
        task["conflict_flags"] = json.loads(task["conflict_flags_json"])
        task["reason_codes"] = json.loads(task["reason_codes_json"])
    impact_row = conn.execute("SELECT * FROM fault_impacts WHERE batch_id = ?", (batch_id,)).fetchone()
    impact = None
    if impact_row:
        impact = dict(impact_row)
        for key in ("paths_json", "trigger_event_ids_json", "offline_nodes_json", "faulty_clusters_json"):
            impact[key.removesuffix("_json")] = json.loads(impact[key])
    recommendation_row = conn.execute(
        "SELECT * FROM migration_recommendations WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    recommendation = None
    if recommendation_row:
        recommendation = dict(recommendation_row)
        for key in (
            "target_gap_pages_json", "gap_pages_json", "missing_pages_json",
            "trigger_event_ids_json", "details_json",
        ):
            if recommendation.get(key):
                recommendation[key.removesuffix("_json")] = json.loads(recommendation[key])
    history = [dict(row) for row in conn.execute(
        """
        SELECT h.*, GROUP_CONCAT(ht.trigger_event_id) AS normalized_trigger_ids
        FROM change_history h
        LEFT JOIN history_triggers ht ON ht.history_id = h.history_id
        WHERE h.batch_id = ?
        GROUP BY h.history_id
        ORDER BY h.changed_at, h.history_id
        """,
        (batch_id,),
    )]
    for item in history:
        item["trigger_event_ids"] = json.loads(item.pop("trigger_event_ids_json"))
        item["changed_fields"] = json.loads(item.pop("changed_fields_json"))
        if item.get("before_json"):
            item["before"] = json.loads(item.pop("before_json"))
        else:
            item.pop("before_json", None)
        if item.get("after_json"):
            item["after"] = json.loads(item.pop("after_json"))
        else:
            item.pop("after_json", None)
    return {
        "batch": batch,
        "page_coverage": coverage,
        "task_findings": tasks,
        "fault_impact": impact,
        "recommendation": recommendation,
        "history": history,
    }


def query_cluster(conn: sqlite3.Connection, cluster_id: str) -> dict[str, Any]:
    coverage_rows = conn.execute(
        """
        SELECT pc.*, b.title, b.owner_cluster_id, b.ownership_basis, b.data_defect
        FROM page_coverage pc
        JOIN batches b ON b.batch_id = pc.batch_id
        WHERE pc.cluster_id = ?
        ORDER BY pc.batch_id
        """,
        (cluster_id,),
    ).fetchall()
    batches: list[dict[str, Any]] = []
    batch_ids: list[str] = []
    for row in coverage_rows:
        item = dict(row)
        for key in ("pages_json", "missing_pages_json", "extra_pages_json", "node_ids_json", "effective_pages_json"):
            if item.get(key):
                item[key.removesuffix("_json")] = json.loads(item[key])
        batches.append(item)
        batch_ids.append(row["batch_id"])

    owner_rows = conn.execute(
        "SELECT * FROM batches WHERE owner_cluster_id = ? ORDER BY batch_id", (cluster_id,)
    ).fetchall()
    owner_batch_ids = [row["batch_id"] for row in owner_rows]

    recommendations: list[dict[str, Any]] = []
    initial_related_ids = sorted(set(batch_ids) | set(owner_batch_ids))
    if initial_related_ids:
        placeholders = ",".join("?" for _ in initial_related_ids)
        recommendation_rows = conn.execute(
            f"""
            SELECT * FROM migration_recommendations
            WHERE batch_id IN ({placeholders})
               OR target_cluster_id = ? OR rollback_cluster_id = ?
            ORDER BY batch_id
            """,
            (*initial_related_ids, cluster_id, cluster_id),
        ).fetchall()
        recommendations = [dict(row) for row in recommendation_rows]
        for rec in recommendations:
            for key in ("target_gap_pages_json", "gap_pages_json", "missing_pages_json", "trigger_event_ids_json"):
                if rec.get(key):
                    rec[key.removesuffix("_json")] = json.loads(rec[key])

    related_batch_ids = sorted(
        set(batch_ids)
        | set(owner_batch_ids)
        | {rec["batch_id"] for rec in recommendations}
    )
    history: list[dict[str, Any]] = []
    if related_batch_ids:
        placeholders = ",".join("?" for _ in related_batch_ids)
        history = [dict(row) for row in conn.execute(
            f"""
            SELECT h.*, GROUP_CONCAT(ht.trigger_event_id) AS normalized_trigger_ids
            FROM change_history h
            LEFT JOIN history_triggers ht ON ht.history_id = h.history_id
            WHERE h.batch_id IN ({placeholders})
            GROUP BY h.history_id
            ORDER BY h.changed_at, h.history_id
            """,
            related_batch_ids,
        )]
        for item in history:
            item["trigger_event_ids"] = json.loads(item.pop("trigger_event_ids_json"))
            item["changed_fields"] = json.loads(item.pop("changed_fields_json"))
    return {
        "cluster_id": cluster_id,
        "coverage_batches": batches,
        "owned_batches": [dict(row) for row in owner_rows],
        "recommendations": recommendations,
        "history": history,
    }
