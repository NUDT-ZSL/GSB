"""SQLite evidence ledger, deterministic export, query and replay."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path
from typing import Any, Iterable

from .canonical import canonical_json, sha256_bytes, sha256_json
from .policy import evaluate


class LedgerError(RuntimeError):
    """Raised for ledger lookup or integrity errors."""


SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS meta (
    batch_id TEXT PRIMARY KEY,
    schema_version TEXT NOT NULL,
    input_fingerprint TEXT NOT NULL,
    policy_sha256 TEXT NOT NULL,
    allowlist_sha256 TEXT NOT NULL,
    ledger_head TEXT NOT NULL,
    ledger_digest TEXT NOT NULL,
    summary_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS policy_snapshot (
    batch_id TEXT PRIMARY KEY,
    policy_json TEXT NOT NULL,
    allowlist_json TEXT NOT NULL,
    policy_sha256 TEXT NOT NULL,
    allowlist_sha256 TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS input_manifest (
    batch_id TEXT NOT NULL,
    path TEXT NOT NULL,
    sha256 TEXT NOT NULL,
    size INTEGER NOT NULL,
    PRIMARY KEY (batch_id, path)
);

CREATE TABLE IF NOT EXISTS artifact_facts (
    batch_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    facts_json TEXT NOT NULL,
    facts_digest TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact_id)
);

CREATE TABLE IF NOT EXISTS artifact_results (
    batch_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    decision TEXT NOT NULL,
    decision_rank INTEGER NOT NULL,
    conflict INTEGER NOT NULL,
    resolution TEXT NOT NULL DEFAULT 'single_outcome',
    clauses_json TEXT NOT NULL,
    findings_json TEXT NOT NULL,
    facts_digest TEXT NOT NULL,
    result_digest TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact_id)
);

CREATE TABLE IF NOT EXISTS evidence_steps (
    batch_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    step_no INTEGER NOT NULL,
    finding_index INTEGER NOT NULL,
    code TEXT NOT NULL,
    stage TEXT NOT NULL,
    error_code TEXT NOT NULL,
    field TEXT NOT NULL,
    rule_id TEXT NOT NULL,
    rule_outcome TEXT NOT NULL,
    rule_rank INTEGER NOT NULL,
    rule_clause TEXT NOT NULL,
    expected_json TEXT NOT NULL,
    actual_json TEXT NOT NULL,
    detail TEXT NOT NULL,
    dependency_json TEXT,
    fallback INTEGER NOT NULL,
    step_digest TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact_id, step_no)
);

CREATE TABLE IF NOT EXISTS dependency_risks (
    batch_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    risk_no INTEGER NOT NULL,
    dependency_name TEXT NOT NULL,
    version TEXT NOT NULL,
    license TEXT NOT NULL,
    code TEXT NOT NULL,
    error_code TEXT NOT NULL,
    admission_clause TEXT NOT NULL,
    admission_clauses_json TEXT NOT NULL,
    allowlist_clause TEXT,
    detail TEXT NOT NULL,
    risk_digest TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact_id, risk_no)
);

CREATE TABLE IF NOT EXISTS ledger_entries (
    batch_id TEXT NOT NULL,
    seq INTEGER NOT NULL,
    entry_type TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    payload_json TEXT NOT NULL,
    prev_hash TEXT NOT NULL,
    entry_hash TEXT NOT NULL,
    PRIMARY KEY (batch_id, seq)
);

CREATE TABLE IF NOT EXISTS replay_results (
    batch_id TEXT NOT NULL,
    artifact_id TEXT NOT NULL,
    recorded_decision TEXT NOT NULL,
    replayed_decision TEXT NOT NULL,
    match INTEGER NOT NULL,
    clauses_json TEXT NOT NULL,
    chain_valid INTEGER NOT NULL,
    ledger_head TEXT NOT NULL,
    PRIMARY KEY (batch_id, artifact_id)
);
"""


NORMALIZED_TABLES = [
    "artifact_facts",
    "artifact_results",
    "evidence_steps",
    "dependency_risks",
]

ALL_BATCH_TABLES = NORMALIZED_TABLES + [
    "meta",
    "policy_snapshot",
    "input_manifest",
    "ledger_entries",
    "replay_results",
]


def connect(path: Path) -> sqlite3.Connection:
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(str(path))
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA journal_mode = DELETE")
    connection.execute("PRAGMA synchronous = FULL")
    return connection


def init_schema(connection: sqlite3.Connection) -> None:
    connection.executescript(SCHEMA_SQL)
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(artifact_results)").fetchall()
    }
    if "resolution" not in columns:
        connection.execute(
            "ALTER TABLE artifact_results ADD COLUMN resolution TEXT NOT NULL DEFAULT 'single_outcome'"
        )
    connection.commit()


def _delete_batch(connection: sqlite3.Connection, batch_id: str, tables: Iterable[str]) -> None:
    for table in tables:
        connection.execute(f"DELETE FROM {table} WHERE batch_id = ?", (batch_id,))


def _build_evidence_steps(
    artifact_id: str,
    findings: list[dict[str, Any]],
    per_finding_rules: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    steps: list[dict[str, Any]] = []
    for rule_hit in per_finding_rules:
        finding = findings[rule_hit["finding_index"]]
        step = {
            "artifact_id": artifact_id,
            "finding_index": rule_hit["finding_index"],
            "code": finding.get("code", ""),
            "stage": finding.get("stage", ""),
            "error_code": finding.get("error_code", ""),
            "field": finding.get("field", ""),
            "rule_id": rule_hit["rule_id"],
            "rule_outcome": rule_hit["outcome"],
            "rule_rank": rule_hit["rank"],
            "rule_clause": rule_hit["clause"],
            "expected": finding.get("expected"),
            "actual": finding.get("actual"),
            "detail": finding.get("detail", ""),
            "dependency": finding.get("dependency"),
            "fallback": bool(rule_hit.get("fallback")),
        }
        step["step_digest"] = sha256_json(step)
        steps.append(step)
    for index, step in enumerate(steps, start=1):
        step["step_no"] = index
    return steps


def _build_dependency_risks(
    artifact_id: str,
    findings: list[dict[str, Any]],
    steps: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    steps_by_finding: dict[int, list[dict[str, Any]]] = {}
    for step in steps:
        steps_by_finding.setdefault(step["finding_index"], []).append(step)

    risks: list[dict[str, Any]] = []
    for finding_index, finding in enumerate(findings):
        dependency = finding.get("dependency")
        if not isinstance(dependency, dict):
            continue
        matching_steps = steps_by_finding.get(finding_index, [])
        ordered_clauses = sorted(
            {step["rule_id"] for step in matching_steps},
            key=lambda rule_id: (
                -max(
                    step["rule_rank"]
                    for step in matching_steps
                    if step["rule_id"] == rule_id
                ),
                rule_id,
            ),
        )
        admission_clause = ordered_clauses[0] if ordered_clauses else "POL-UNMAPPED-FAILCLOSED"
        risk = {
            "artifact_id": artifact_id,
            "dependency": {
                "name": dependency.get("name", ""),
                "version": dependency.get("version", ""),
                "license": dependency.get("license", ""),
            },
            "code": finding.get("code", ""),
            "error_code": finding.get("error_code", ""),
            "admission_clause": admission_clause,
            "admission_clauses": ordered_clauses,
            "allowlist_clause": dependency.get("allowlist_clause"),
            "detail": finding.get("detail", ""),
        }
        risk["risk_digest"] = sha256_json(risk)
        risks.append(risk)
    for index, risk in enumerate(risks, start=1):
        risk["risk_no"] = index
    return risks


def _insert_normalized(
    connection: sqlite3.Connection,
    batch_id: str,
    artifact: dict[str, Any],
) -> None:
    artifact_id = artifact["artifact_id"]
    facts = artifact["facts"]
    findings = artifact["findings"]
    steps = _build_evidence_steps(
        artifact_id, findings, artifact.get("per_finding_rules", [])
    )
    risks = _build_dependency_risks(artifact_id, findings, steps)

    connection.execute(
        """
        INSERT INTO artifact_facts(batch_id, artifact_id, facts_json, facts_digest)
        VALUES (?, ?, ?, ?)
        """,
        (batch_id, artifact_id, canonical_json(facts), artifact["facts_digest"]),
    )
    connection.execute(
        """
        INSERT INTO artifact_results(
            batch_id, artifact_id, decision, decision_rank, conflict, resolution,
            clauses_json, findings_json, facts_digest, result_digest
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            batch_id,
            artifact_id,
            artifact["decision"],
            int(artifact["decision_rank"]),
            1 if artifact["conflict"] else 0,
            artifact["resolution"],
            canonical_json(artifact["clauses"]),
            canonical_json(findings),
            artifact["facts_digest"],
            artifact["result_digest"],
        ),
    )
    for step in steps:
        connection.execute(
            """
            INSERT INTO evidence_steps(
                batch_id, artifact_id, step_no, finding_index, code, stage,
                error_code, field, rule_id, rule_outcome, rule_rank,
                rule_clause, expected_json, actual_json, detail,
                dependency_json, fallback, step_digest
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                artifact_id,
                step["step_no"],
                step["finding_index"],
                step["code"],
                step["stage"],
                step["error_code"],
                step["field"],
                step["rule_id"],
                step["rule_outcome"],
                step["rule_rank"],
                step["rule_clause"],
                canonical_json(step["expected"]),
                canonical_json(step["actual"]),
                step["detail"],
                canonical_json(step["dependency"]) if step["dependency"] is not None else None,
                1 if step["fallback"] else 0,
                step["step_digest"],
            ),
        )
    for risk in risks:
        connection.execute(
            """
            INSERT INTO dependency_risks(
                batch_id, artifact_id, risk_no, dependency_name, version,
                license, code, error_code, admission_clause,
                admission_clauses_json, allowlist_clause, detail, risk_digest
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                artifact_id,
                risk["risk_no"],
                risk["dependency"]["name"],
                risk["dependency"]["version"],
                risk["dependency"]["license"],
                risk["code"],
                risk["error_code"],
                risk["admission_clause"],
                canonical_json(risk["admission_clauses"]),
                risk["allowlist_clause"],
                risk["detail"],
                risk["risk_digest"],
            ),
        )


def _entry_hash(prev_hash: str, payload: dict[str, Any]) -> str:
    return sha256_bytes(prev_hash.encode("ascii") + b"\n" + canonical_json(payload).encode("utf-8"))


def _entry_hash_from_json(prev_hash: str, payload_json: str) -> str:
    return sha256_bytes(prev_hash.encode("ascii") + b"\n" + payload_json.encode("utf-8"))


def build_ledger_events(batch: dict[str, Any]) -> tuple[list[dict[str, Any]], str, str]:
    entries: list[dict[str, Any]] = []
    prev_hash = "0" * 64

    def append(entry_type: str, artifact_id: str, payload: dict[str, Any]) -> None:
        nonlocal prev_hash
        entry_hash = _entry_hash(prev_hash, payload)
        entries.append(
            {
                "seq": len(entries) + 1,
                "entry_type": entry_type,
                "artifact_id": artifact_id,
                "payload": payload,
                "prev_hash": prev_hash,
                "entry_hash": entry_hash,
            }
        )
        prev_hash = entry_hash

    append(
        "batch",
        "",
        {
            "type": "batch",
            "schema_version": batch["schema_version"],
            "batch_id": batch["batch_id"],
            "input_fingerprint": batch["input_fingerprint"],
            "policy_sha256": batch["policy_sha256"],
            "allowlist_sha256": batch["allowlist_sha256"],
            "input_manifest_digest": sha256_json(batch["input_manifest"]),
            "summary": batch["summary"],
        },
    )

    for artifact in batch["artifacts"]:
        artifact_id = artifact["artifact_id"]
        append(
            "artifact_fact",
            artifact_id,
            {
                "type": "artifact_fact",
                "artifact_id": artifact_id,
                "facts_digest": artifact["facts_digest"],
                "facts": artifact["facts"],
            },
        )
        for finding_index, finding in enumerate(artifact["findings"]):
            append(
                "finding",
                artifact_id,
                {
                    "type": "finding",
                    "artifact_id": artifact_id,
                    "finding_index": finding_index,
                    "finding": finding,
                },
            )
        append(
            "decision",
            artifact_id,
            {
                "type": "decision",
                "artifact_id": artifact_id,
                "decision": artifact["decision"],
                "decision_rank": artifact["decision_rank"],
                "clauses": artifact["clauses"],
                "conflict": artifact["conflict"],
                "resolution": artifact["resolution"],
                "result_digest": artifact["result_digest"],
            },
        )

    prior_digest = sha256_bytes(
        "".join(entry["entry_hash"] for entry in entries).encode("ascii")
    )
    append(
        "ledger_seal",
        "",
        {
            "type": "ledger_seal",
            "entry_count": len(entries),
            "prior_digest": prior_digest,
        },
    )
    ledger_head = entries[-1]["entry_hash"]
    ledger_digest = sha256_bytes(
        "".join(entry["entry_hash"] for entry in entries).encode("ascii")
    )
    return entries, ledger_head, ledger_digest


def store_batch(connection: sqlite3.Connection, batch: dict[str, Any]) -> dict[str, Any]:
    batch_id = batch["batch_id"]
    entries, ledger_head, ledger_digest = build_ledger_events(batch)
    connection.execute("BEGIN")
    try:
        _delete_batch(connection, batch_id, ALL_BATCH_TABLES)
        connection.execute(
            """
            INSERT INTO meta(
                batch_id, schema_version, input_fingerprint, policy_sha256,
                allowlist_sha256, ledger_head, ledger_digest, summary_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                batch["schema_version"],
                batch["input_fingerprint"],
                batch["policy_sha256"],
                batch["allowlist_sha256"],
                ledger_head,
                ledger_digest,
                canonical_json(batch["summary"]),
            ),
        )
        connection.execute(
            """
            INSERT INTO policy_snapshot(
                batch_id, policy_json, allowlist_json, policy_sha256, allowlist_sha256
            ) VALUES (?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                canonical_json(batch["policy"]),
                canonical_json(batch["allowlist"]),
                batch["policy_sha256"],
                batch["allowlist_sha256"],
            ),
        )
        for item in batch["input_manifest"]:
            connection.execute(
                """
                INSERT INTO input_manifest(batch_id, path, sha256, size)
                VALUES (?, ?, ?, ?)
                """,
                (batch_id, item["path"], item["sha256"], int(item["size"])),
            )
        for artifact in batch["artifacts"]:
            _insert_normalized(connection, batch_id, artifact)
        for entry in entries:
            connection.execute(
                """
                INSERT INTO ledger_entries(
                    batch_id, seq, entry_type, artifact_id, payload_json,
                    prev_hash, entry_hash
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    batch_id,
                    entry["seq"],
                    entry["entry_type"],
                    entry["artifact_id"],
                    canonical_json(entry["payload"]),
                    entry["prev_hash"],
                    entry["entry_hash"],
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return {
        "batch_id": batch_id,
        "ledger_head": ledger_head,
        "ledger_digest": ledger_digest,
        "ledger_entries": len(entries),
    }


def list_batches(connection: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = connection.execute(
        """
        SELECT batch_id, input_fingerprint, ledger_head, ledger_digest, summary_json
        FROM meta ORDER BY batch_id
        """
    ).fetchall()
    return [
        {
            "batch_id": row["batch_id"],
            "input_fingerprint": row["input_fingerprint"],
            "ledger_head": row["ledger_head"],
            "ledger_digest": row["ledger_digest"],
            "summary": json.loads(row["summary_json"]),
        }
        for row in rows
    ]


def _resolve_batch(connection: sqlite3.Connection, batch_id: str | None) -> str:
    if batch_id:
        row = connection.execute(
            "SELECT batch_id FROM meta WHERE batch_id = ?", (batch_id,)
        ).fetchone()
        if row is None:
            raise LedgerError(f"账本中不存在批次: {batch_id}")
        return batch_id
    rows = connection.execute("SELECT batch_id FROM meta ORDER BY batch_id").fetchall()
    if not rows:
        raise LedgerError("账本为空")
    if len(rows) > 1:
        raise LedgerError(
            "账本包含多个批次，请使用 --batch 指定: "
            + ", ".join(row["batch_id"] for row in rows)
        )
    return rows[0]["batch_id"]


def _meta_dict(connection: sqlite3.Connection, batch_id: str) -> dict[str, Any]:
    row = connection.execute("SELECT * FROM meta WHERE batch_id = ?", (batch_id,)).fetchone()
    if row is None:
        raise LedgerError(f"账本中不存在批次: {batch_id}")
    return {
        "batch_id": row["batch_id"],
        "schema_version": row["schema_version"],
        "input_fingerprint": row["input_fingerprint"],
        "policy_sha256": row["policy_sha256"],
        "allowlist_sha256": row["allowlist_sha256"],
        "ledger_head": row["ledger_head"],
        "ledger_digest": row["ledger_digest"],
        "summary": json.loads(row["summary_json"]),
    }


def export_batch(connection: sqlite3.Connection, batch_id: str | None = None) -> dict[str, Any]:
    batch_id = _resolve_batch(connection, batch_id)
    meta = _meta_dict(connection, batch_id)

    snapshot = connection.execute(
        "SELECT * FROM policy_snapshot WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    manifest_rows = connection.execute(
        "SELECT path, sha256, size FROM input_manifest WHERE batch_id = ? ORDER BY path",
        (batch_id,),
    ).fetchall()

    artifacts: list[dict[str, Any]] = []
    fact_rows = connection.execute(
        "SELECT artifact_id, facts_json, facts_digest FROM artifact_facts WHERE batch_id = ? ORDER BY artifact_id",
        (batch_id,),
    ).fetchall()
    result_rows = connection.execute(
        """
        SELECT * FROM artifact_results WHERE batch_id = ? ORDER BY artifact_id
        """,
        (batch_id,),
    ).fetchall()
    result_by_id = {row["artifact_id"]: row for row in result_rows}
    for fact_row in fact_rows:
        result = result_by_id.get(fact_row["artifact_id"])
        if result is None:
            raise LedgerError(f"制品缺少最终裁决: {fact_row['artifact_id']}")
        artifacts.append(
            {
                "artifact_id": fact_row["artifact_id"],
                "facts_digest": fact_row["facts_digest"],
                "facts": json.loads(fact_row["facts_json"]),
                "decision": result["decision"],
                "decision_rank": result["decision_rank"],
                "conflict": bool(result["conflict"]),
                "resolution": result["resolution"],
                "clauses": json.loads(result["clauses_json"]),
                "findings": json.loads(result["findings_json"]),
                "result_digest": result["result_digest"],
            }
        )

    step_rows = connection.execute(
        "SELECT * FROM evidence_steps WHERE batch_id = ? ORDER BY artifact_id, step_no",
        (batch_id,),
    ).fetchall()
    steps = [
        {
            "artifact_id": row["artifact_id"],
            "step_no": row["step_no"],
            "finding_index": row["finding_index"],
            "code": row["code"],
            "stage": row["stage"],
            "error_code": row["error_code"],
            "field": row["field"],
            "rule_id": row["rule_id"],
            "rule_outcome": row["rule_outcome"],
            "rule_rank": row["rule_rank"],
            "rule_clause": row["rule_clause"],
            "expected": json.loads(row["expected_json"]),
            "actual": json.loads(row["actual_json"]),
            "detail": row["detail"],
            "dependency": (
                json.loads(row["dependency_json"])
                if row["dependency_json"] is not None
                else None
            ),
            "fallback": bool(row["fallback"]),
            "step_digest": row["step_digest"],
        }
        for row in step_rows
    ]

    risk_rows = connection.execute(
        "SELECT * FROM dependency_risks WHERE batch_id = ? ORDER BY artifact_id, risk_no",
        (batch_id,),
    ).fetchall()
    risks = [
        {
            "artifact_id": row["artifact_id"],
            "risk_no": row["risk_no"],
            "dependency": {
                "name": row["dependency_name"],
                "version": row["version"],
                "license": row["license"],
            },
            "code": row["code"],
            "error_code": row["error_code"],
            "admission_clause": row["admission_clause"],
            "admission_clauses": json.loads(row["admission_clauses_json"]),
            "allowlist_clause": row["allowlist_clause"],
            "detail": row["detail"],
            "risk_digest": row["risk_digest"],
        }
        for row in risk_rows
    ]

    ledger_rows = connection.execute(
        "SELECT * FROM ledger_entries WHERE batch_id = ? ORDER BY seq", (batch_id,)
    ).fetchall()
    ledger = [
        {
            "seq": row["seq"],
            "entry_type": row["entry_type"],
            "artifact_id": row["artifact_id"],
            "payload": json.loads(row["payload_json"]),
            "prev_hash": row["prev_hash"],
            "entry_hash": row["entry_hash"],
        }
        for row in ledger_rows
    ]

    return {
        "schema_version": meta["schema_version"],
        "batch": {
            "batch_id": meta["batch_id"],
            "input_fingerprint": meta["input_fingerprint"],
            "policy_sha256": meta["policy_sha256"],
            "allowlist_sha256": meta["allowlist_sha256"],
            "ledger_head": meta["ledger_head"],
            "ledger_digest": meta["ledger_digest"],
            "summary": meta["summary"],
        },
        "policy": (
            json.loads(snapshot["policy_json"]) if snapshot is not None else None
        ),
        "allowlist": (
            json.loads(snapshot["allowlist_json"])
            if snapshot is not None
            else None
        ),
        "input_manifest": [
            {"path": row["path"], "sha256": row["sha256"], "size": row["size"]}
            for row in manifest_rows
        ],
        "artifacts": artifacts,
        "evidence_steps": steps,
        "dependency_risks": risks,
        "ledger": ledger,
    }


def query_artifact(
    connection: sqlite3.Connection,
    artifact_id: str,
    batch_id: str | None = None,
) -> dict[str, Any]:
    if batch_id:
        resolved = _resolve_batch(connection, batch_id)
        row = connection.execute(
            "SELECT batch_id FROM artifact_results WHERE batch_id = ? AND artifact_id = ?",
            (resolved, artifact_id),
        ).fetchone()
        if row is None:
            raise LedgerError(f"批次 {resolved} 中不存在制品: {artifact_id}")
    else:
        rows = connection.execute(
            "SELECT DISTINCT batch_id FROM artifact_results WHERE artifact_id = ? ORDER BY batch_id",
            (artifact_id,),
        ).fetchall()
        if not rows:
            raise LedgerError(f"账本中不存在制品: {artifact_id}")
        if len(rows) > 1:
            raise LedgerError(
                f"制品 {artifact_id} 出现在多个批次，请使用 --batch 指定: "
                + ", ".join(row["batch_id"] for row in rows)
            )
        resolved = rows[0]["batch_id"]

    exported = export_batch(connection, resolved)
    artifact = next(
        (item for item in exported["artifacts"] if item["artifact_id"] == artifact_id),
        None,
    )
    if artifact is None:
        raise LedgerError(f"账本中不存在制品: {artifact_id}")
    return {
        "batch": exported["batch"],
        "artifact": artifact,
        "evidence_steps": [
            item
            for item in exported["evidence_steps"]
            if item["artifact_id"] == artifact_id
        ],
        "dependency_risks": [
            item
            for item in exported["dependency_risks"]
            if item["artifact_id"] == artifact_id
        ],
        "ledger": [
            item for item in exported["ledger"] if item["artifact_id"] == artifact_id
        ],
    }


def clear_intermediate(
    connection: sqlite3.Connection, batch_id: str | None = None
) -> str:
    """Delete normalized review tables, leaving ledger events intact."""

    resolved = _resolve_batch(connection, batch_id)
    connection.execute("BEGIN")
    try:
        _delete_batch(connection, resolved, NORMALIZED_TABLES)
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    return resolved


def _load_ledger_rows(
    connection: sqlite3.Connection, batch_id: str
) -> list[dict[str, Any]]:
    rows = connection.execute(
        "SELECT * FROM ledger_entries WHERE batch_id = ? ORDER BY seq", (batch_id,)
    ).fetchall()
    return [
        {
            "seq": row["seq"],
            "entry_type": row["entry_type"],
            "artifact_id": row["artifact_id"],
            "payload_json": row["payload_json"],
            "payload": json.loads(row["payload_json"]),
            "prev_hash": row["prev_hash"],
            "entry_hash": row["entry_hash"],
        }
        for row in rows
    ]


def _verify_chain(
    entries: list[dict[str, Any]], meta: dict[str, Any]
) -> tuple[bool, str]:
    prev = "0" * 64
    hashes: list[str] = []
    for expected_seq, entry in enumerate(entries, start=1):
        if entry["seq"] != expected_seq:
            return False, f"账本序号不连续: 期望 {expected_seq}, 实际 {entry['seq']}"
        if entry["prev_hash"] != prev:
            return False, f"账本前序哈希不匹配: seq={entry['seq']}"
        recomputed = _entry_hash_from_json(prev, entry["payload_json"])
        if recomputed != entry["entry_hash"]:
            return False, f"账本条目哈希不匹配: seq={entry['seq']}"
        prev = entry["entry_hash"]
        hashes.append(entry["entry_hash"])
    if not entries:
        return False, "账本为空"
    seal = entries[-1]
    if seal["entry_type"] != "ledger_seal":
        return False, "账本缺少封存条目"
    payload = seal["payload"]
    if payload.get("entry_count") != len(entries) - 1:
        return False, "账本封存条目数量不匹配"
    prior_digest = sha256_bytes("".join(hashes[:-1]).encode("ascii"))
    if payload.get("prior_digest") != prior_digest:
        return False, "账本封存前序摘要不匹配"
    ledger_digest = sha256_bytes("".join(hashes).encode("ascii"))
    if ledger_digest != meta["ledger_digest"]:
        return False, "账本总摘要与批次元数据不一致"
    if entries[-1]["entry_hash"] != meta["ledger_head"]:
        return False, "账本头哈希与批次元数据不一致"
    return True, "ok"


def _reconstruct_from_events(
    entries: list[dict[str, Any]],
) -> dict[str, dict[str, Any]]:
    artifacts: dict[str, dict[str, Any]] = {}
    for entry in entries:
        payload = entry["payload"]
        event_type = payload.get("type")
        artifact_id = payload.get("artifact_id", entry["artifact_id"])
        if event_type == "artifact_fact":
            artifacts.setdefault(
                artifact_id,
                {
                    "artifact_id": artifact_id,
                    "facts": payload["facts"],
                    "facts_digest": payload["facts_digest"],
                    "findings": [],
                    "recorded_decision": None,
                },
            )
            artifacts[artifact_id]["facts"] = payload["facts"]
            artifacts[artifact_id]["facts_digest"] = payload["facts_digest"]
        elif event_type == "finding":
            artifacts.setdefault(
                artifact_id,
                {
                    "artifact_id": artifact_id,
                    "facts": {},
                    "facts_digest": None,
                    "findings": [],
                    "recorded_decision": None,
                },
            )
            artifacts[artifact_id]["findings"].append(
                {
                    "finding_index": payload.get("finding_index", 0),
                    "finding": payload["finding"],
                }
            )
        elif event_type == "decision":
            artifacts.setdefault(
                artifact_id,
                {
                    "artifact_id": artifact_id,
                    "facts": {},
                    "facts_digest": None,
                    "findings": [],
                    "recorded_decision": None,
                },
            )
            artifacts[artifact_id]["recorded_decision"] = payload
    for artifact in artifacts.values():
        artifact["findings"] = [
            item["finding"]
            for item in sorted(
                artifact["findings"], key=lambda item: item["finding_index"]
            )
        ]
    return artifacts


def _result_digest(
    artifact_id: str,
    facts_digest: str,
    findings: list[dict[str, Any]],
    decision: dict[str, Any],
) -> str:
    return sha256_json(
        {
            "artifact_id": artifact_id,
            "facts_digest": facts_digest,
            "findings": findings,
            "decision": decision["decision"],
            "decision_rank": decision["decision_rank"],
            "clauses": decision["clauses"],
            "conflict": decision["conflict"],
            "resolution": decision["resolution"],
        }
    )


def replay_batch(
    connection: sqlite3.Connection,
    batch_id: str | None = None,
    rebuild: bool = False,
) -> dict[str, Any]:
    batch_id = _resolve_batch(connection, batch_id)
    meta = _meta_dict(connection, batch_id)
    snapshot = connection.execute(
        "SELECT * FROM policy_snapshot WHERE batch_id = ?", (batch_id,)
    ).fetchone()
    if snapshot is None:
        raise LedgerError("账本缺少策略快照，无法重放")
    policy = json.loads(snapshot["policy_json"])
    entries = _load_ledger_rows(connection, batch_id)
    chain_valid, chain_message = _verify_chain(entries, meta)
    artifacts = _reconstruct_from_events(entries)

    replay_artifacts: list[dict[str, Any]] = []
    rebuilt_artifacts: list[dict[str, Any]] = []
    all_match = chain_valid
    for artifact_id in sorted(artifacts):
        item = artifacts[artifact_id]
        recorded = item.get("recorded_decision")
        if recorded is None:
            all_match = False
            replay_artifacts.append(
                {
                    "artifact_id": artifact_id,
                    "recorded_decision": None,
                    "replayed_decision": None,
                    "match": False,
                    "error": "制品缺少裁决事件",
                }
            )
            continue
        replayed = evaluate(
            policy,
            item["findings"],
            {
                "artifact_id": artifact_id,
                "artifact_class": item.get("facts", {}).get("artifact_class", "unknown"),
            },
        )
        clauses_match = canonical_json(recorded.get("clauses")) == canonical_json(
            replayed["clauses"]
        )
        match = (
            recorded.get("decision") == replayed["decision"]
            and int(recorded.get("decision_rank", -1)) == replayed["decision_rank"]
            and clauses_match
        )
        all_match = all_match and match
        replay_artifacts.append(
            {
                "artifact_id": artifact_id,
                "recorded_decision": recorded.get("decision"),
                "replayed_decision": replayed["decision"],
                "match": match,
                "clauses_match": clauses_match,
                "recorded_clauses": recorded.get("clauses"),
                "replayed_clauses": replayed["clauses"],
                "conflict": replayed["conflict"],
                "resolution": replayed["resolution"],
            }
        )
        if chain_valid:
            rebuilt_artifacts.append(
                {
                    "artifact_id": artifact_id,
                    "directory": item.get("facts", {}).get("directory", ""),
                    "facts": item["facts"],
                    "facts_digest": item["facts_digest"],
                    "findings": item["findings"],
                    "decision": replayed["decision"],
                    "decision_rank": replayed["decision_rank"],
                    "clauses": replayed["clauses"],
                    "conflict": replayed["conflict"],
                    "resolution": replayed["resolution"],
                    "per_finding_rules": replayed["per_finding_rules"],
                    "result_digest": _result_digest(
                        artifact_id,
                        item["facts_digest"],
                        item["findings"],
                        replayed,
                    ),
                }
            )

    if rebuild and chain_valid:
        connection.execute("BEGIN")
        try:
            _delete_batch(connection, batch_id, NORMALIZED_TABLES)
            for artifact in rebuilt_artifacts:
                _insert_normalized(connection, batch_id, artifact)
            connection.commit()
        except Exception:
            connection.rollback()
            raise

    connection.execute("DELETE FROM replay_results WHERE batch_id = ?", (batch_id,))
    for item in replay_artifacts:
        connection.execute(
            """
            INSERT OR REPLACE INTO replay_results(
                batch_id, artifact_id, recorded_decision, replayed_decision,
                match, clauses_json, chain_valid, ledger_head
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                batch_id,
                item["artifact_id"],
                str(item.get("recorded_decision")),
                str(item.get("replayed_decision")),
                1 if item.get("match") else 0,
                canonical_json(item.get("replayed_clauses", [])),
                1 if chain_valid else 0,
                meta["ledger_head"],
            ),
        )
    connection.commit()

    return {
        "batch_id": batch_id,
        "chain_valid": chain_valid,
        "chain_message": chain_message,
        "ledger_head": meta["ledger_head"],
        "ledger_digest": meta["ledger_digest"],
        "all_match": all_match,
        "rebuilt": bool(rebuild and chain_valid),
        "artifacts": replay_artifacts,
    }
