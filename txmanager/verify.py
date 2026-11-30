"""Replay and independent verification for persisted run records."""

from __future__ import annotations

import json
import tempfile
from copy import deepcopy
from pathlib import Path
from typing import Any

from .case import case_from_embedded
from .engine import TransactionManager, reconstruct_snapshot_from_journal
from .errors import INVALID_SCRIPT, ScriptError
from .reference import (
    checkpoint_digest_sequence,
    execute_reference,
    reference_checkpoint_sequence,
)
from .snapshots import canonical_json, capture_snapshot, snapshot_digest


def _check(name: str, passed: bool, **details: Any) -> dict[str, Any]:
    return {"name": name, "status": "PASS" if passed else "FAIL", **details}


def _normalized_locks(record: dict[str, Any]) -> dict[str, Any]:
    locks = record.get("locks", {})
    return {
        "transaction_locks": locks.get("transaction_locks", []),
        "holders": locks.get("holders", {}),
        "pending": locks.get("pending", []),
    }


def _normalized_cursors(record: dict[str, Any]) -> dict[str, Any]:
    return {
        "final": record.get("cursors", {}).get("final", []),
        "events": record.get("cursors", {}).get("events", []),
    }


def replay_record(
    record: dict[str, Any],
    *,
    workdir: str | Path | None = None,
    materialize_db: str | Path | None = None,
) -> dict[str, Any]:
    if record.get("format") != "cold-chain-txmanager/record-v1":
        raise ScriptError(INVALID_SCRIPT, "unsupported record format")
    checks: list[dict[str, Any]] = []
    expected_final = record["final_snapshot"]

    replayed = reconstruct_snapshot_from_journal(record)
    journal_pass = (
        replayed["digest"] == expected_final["digest"]
        and replayed["tables"] == expected_final["tables"]
        and replayed["sequences"] == expected_final.get("sequences", {})
    )
    checks.append(
        _check(
            "journal_reconstruction",
            journal_pass,
            expected_digest=expected_final["digest"],
            actual_digest=replayed["digest"],
            event_count=len(record.get("data_change_journal", [])),
        )
    )

    checkpoints_pass = True
    checkpoint_details: list[dict[str, Any]] = []
    for checkpoint in record.get("savepoint_checkpoints", []):
        actual = snapshot_digest(checkpoint["snapshot"])
        expected = checkpoint["snapshot_summary"]["digest"]
        ok = actual == expected
        checkpoints_pass = checkpoints_pass and ok
        checkpoint_details.append(
            {
                "instance_id": checkpoint["instance_id"],
                "savepoint": checkpoint["name"],
                "status": "PASS" if ok else "FAIL",
                "expected_digest": expected,
                "actual_digest": actual,
            }
        )
    checks.append(
        _check(
            "checkpoint_snapshot_integrity",
            checkpoints_pass,
            checkpoints=checkpoint_details,
        )
    )

    case = case_from_embedded(record["case"])
    temporary: tempfile.TemporaryDirectory[str] | None = None
    if workdir is None:
        temporary = tempfile.TemporaryDirectory(prefix="txmanager-replay-")
        replay_dir = Path(temporary.name)
    else:
        replay_dir = Path(workdir).resolve()
        replay_dir.mkdir(parents=True, exist_ok=True)
    rerun_path = replay_dir / "replay.db"
    rerun_record = TransactionManager(case, rerun_path).run()

    rerun_outcome = {
        "decision": rerun_record["outcome"]["decision"],
        "reason": rerun_record["outcome"].get("reason"),
        "business_code": rerun_record["outcome"].get("business_code"),
    }
    recorded_outcome = {
        "decision": record["outcome"]["decision"],
        "reason": record["outcome"].get("reason"),
        "business_code": record["outcome"].get("business_code"),
    }
    checks.append(
        _check(
            "embedded_case_rerun_outcome",
            rerun_outcome == recorded_outcome,
            expected=recorded_outcome,
            actual=rerun_outcome,
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_final_snapshot",
            rerun_record["final_snapshot"]["digest"] == expected_final["digest"],
            expected_digest=expected_final["digest"],
            actual_digest=rerun_record["final_snapshot"]["digest"],
        )
    )

    expected_sequence = checkpoint_digest_sequence(record)
    actual_sequence = checkpoint_digest_sequence(rerun_record)
    checks.append(
        _check(
            "embedded_case_rerun_savepoint_sequence",
            expected_sequence == actual_sequence,
            expected=expected_sequence,
            actual=actual_sequence,
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_failures",
            record.get("failures", []) == rerun_record.get("failures", []),
            expected_count=len(record.get("failures", [])),
            actual_count=len(rerun_record.get("failures", [])),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_locks",
            _normalized_locks(record) == _normalized_locks(rerun_record),
            expected=_normalized_locks(record),
            actual=_normalized_locks(rerun_record),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_lock_events",
            record.get("lock_events", []) == rerun_record.get("lock_events", []),
            expected_count=len(record.get("lock_events", [])),
            actual_count=len(rerun_record.get("lock_events", [])),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_concurrent_decisions",
            record.get("concurrent_results", [])
            == rerun_record.get("concurrent_results", []),
            expected_count=len(record.get("concurrent_results", [])),
            actual_count=len(rerun_record.get("concurrent_results", [])),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_cursors",
            _normalized_cursors(record) == _normalized_cursors(rerun_record),
            expected=_normalized_cursors(record),
            actual=_normalized_cursors(rerun_record),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_statements",
            record.get("statement_log", []) == rerun_record.get("statement_log", []),
            expected_count=len(record.get("statement_log", [])),
            actual_count=len(rerun_record.get("statement_log", [])),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_savepoints",
            record.get("savepoints", []) == rerun_record.get("savepoints", []),
            expected_count=len(record.get("savepoints", [])),
            actual_count=len(rerun_record.get("savepoints", [])),
        )
    )
    checks.append(
        _check(
            "embedded_case_rerun_savepoint_events",
            record.get("savepoint_events", [])
            == rerun_record.get("savepoint_events", []),
            expected_count=len(record.get("savepoint_events", [])),
            actual_count=len(rerun_record.get("savepoint_events", [])),
        )
    )

    materialized: dict[str, Any] | None = None
    if materialize_db is not None:
        materialized = materialize_snapshot(
            record, materialize_db, final_snapshot=expected_final
        )
        checks.append(
            _check(
                "materialized_database",
                materialized["snapshot_digest"] == expected_final["digest"],
                path=materialized["path"],
                expected_digest=expected_final["digest"],
                actual_digest=materialized["snapshot_digest"],
            )
        )

    status = "PASS" if all(item["status"] == "PASS" for item in checks) else "FAIL"
    report = {
        "format": "cold-chain-txmanager/replay-v1",
        "status": status,
        "source_record_digest": record.get("record_digest"),
        "case": record.get("case_summary"),
        "outcome": record.get("outcome"),
        "checks": checks,
        "recomputed_final_digest": replayed["digest"],
        "recorded_final_digest": expected_final["digest"],
        "checkpoint_count": len(record.get("savepoint_checkpoints", [])),
        "journal_event_count": len(record.get("data_change_journal", [])),
        "materialized": materialized,
    }
    if temporary is not None:
        temporary.cleanup()
    return report


def materialize_snapshot(
    record: dict[str, Any],
    database_path: str | Path,
    *,
    final_snapshot: dict[str, Any],
) -> dict[str, Any]:
    import sqlite3

    from .snapshots import quote_identifier

    path = Path(database_path).resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        path.unlink()
    conn = sqlite3.connect(str(path), isolation_level=None)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = OFF")
    schema_sql = record["case"].get("schema_sql", "")
    if schema_sql:
        conn.executescript(schema_sql)
    for table, payload in sorted(final_snapshot.get("tables", {}).items()):
        rows = payload.get("rows", {})
        for row in rows.values():
            columns = list(row)
            conn.execute(
                f"INSERT INTO {quote_identifier(table)} "
                f"({', '.join(quote_identifier(column) for column in columns)}) "
                f"VALUES ({', '.join('?' for _ in columns)})",
                [row[column] for column in columns],
            )
    for table, sequence in final_snapshot.get("sequences", {}).items():
        try:
            conn.execute(
                "INSERT OR REPLACE INTO sqlite_sequence(name, seq) VALUES (?, ?)",
                [table, int(sequence)],
            )
        except sqlite3.Error:
            pass
    conn.execute("PRAGMA foreign_keys = ON")
    materialized_snapshot = capture_snapshot(conn)
    conn.close()
    return {
        "path": str(path),
        "snapshot_digest": materialized_snapshot["digest"],
        "summary": {
            "row_counts": {
                table: len(payload.get("rows", {}))
                for table, payload in materialized_snapshot["tables"].items()
            },
            "sequences": materialized_snapshot["sequences"],
        },
    }


def verify_case(
    case: Any,
    record: dict[str, Any],
    *,
    workdir: str | Path,
    replay_report: dict[str, Any] | None = None,
) -> dict[str, Any]:
    workdir = Path(workdir).resolve()
    workdir.mkdir(parents=True, exist_ok=True)
    checks: list[dict[str, Any]] = []

    reference = execute_reference(case, workdir / "reference.db")
    recorded_outcome = {
        "decision": record["outcome"]["decision"],
        "reason": record["outcome"].get("reason"),
        "business_code": record["outcome"].get("business_code"),
    }
    reference_outcome = {
        "decision": reference["decision"],
        "reason": reference["reason"],
        "business_code": reference.get("business_code"),
    }
    checks.append(
        _check(
            "reference_terminal_state",
            record["final_snapshot"]["digest"]
            == reference["final_snapshot"]["digest"],
            expected_digest=record["final_snapshot"]["digest"],
            actual_digest=reference["final_snapshot"]["digest"],
            expected_summary=reference["final_snapshot"]["digest"],
        )
    )
    checks.append(
        _check(
            "reference_outcome",
            recorded_outcome == reference_outcome,
            expected=recorded_outcome,
            actual=reference_outcome,
        )
    )

    official_checkpoints = checkpoint_digest_sequence(record)
    reference_checkpoints = reference_checkpoint_sequence(reference)
    checks.append(
        _check(
            "reference_savepoint_checkpoints",
            official_checkpoints == reference_checkpoints,
            expected=official_checkpoints,
            actual=reference_checkpoints,
        )
    )

    rollback_reference = execute_reference(
        case, workdir / "full_rollback.db", force_final_rollback=True
    )
    checks.append(
        _check(
            "full_transaction_rollback_isolation",
            rollback_reference["decision"] == "ROLLBACK"
            and rollback_reference["final_snapshot"]["digest"]
            == record["initial_snapshot"]["digest"],
            expected_digest=record["initial_snapshot"]["digest"],
            actual_digest=rollback_reference["final_snapshot"]["digest"],
            decision=rollback_reference["decision"],
        )
    )

    if replay_report is None:
        replay_report = replay_record(record, workdir=workdir / "replay")
    checks.append(
        _check(
            "persisted_record_replay",
            replay_report["status"] == "PASS",
            replay_status=replay_report["status"],
            checks=replay_report["checks"],
        )
    )
    checks.append(
        _check(
            "data_diff_reconstructs_final",
            _diff_reconstruction_matches(record),
            diff_entry_count=len(record.get("data_snapshot_diff", [])),
        )
    )
    continuity_ok = all(
        item.get("snapshot_match")
        and item.get("sequences_match")
        and all(
            table["primary_key_sets_match"]
            and all(
                version["match"]
                for version in item.get("preserved_row_versions", [])
                if version["table"] == table_name
            )
            for table_name, table in item.get("tables", {}).items()
        )
        for item in record.get("continuity_checks", [])
    )
    checks.append(
        _check(
            "savepoint_rollback_continuity",
            continuity_ok,
            checks=record.get("continuity_checks", []),
        )
    )

    status = "PASS" if all(item["status"] == "PASS" for item in checks) else "FAIL"
    return {
        "format": "cold-chain-txmanager/verification-v1",
        "status": status,
        "checks": checks,
        "reference": {
            "decision": reference["decision"],
            "reason": reference["reason"],
            "final_digest": reference["final_snapshot"]["digest"],
        },
        "full_rollback": {
            "decision": rollback_reference["decision"],
            "final_digest": rollback_reference["final_snapshot"]["digest"],
        },
    }


def _diff_reconstruction_matches(record: dict[str, Any]) -> bool:
    from .snapshots import apply_changes, snapshot_core

    state = snapshot_core(record["initial_snapshot"])
    state = apply_changes(state, record.get("data_snapshot_diff", []))
    for item in record.get("sequence_diff", []):
        if item.get("after") is None:
            state["sequences"].pop(item["sequence"], None)
        else:
            state["sequences"][item["sequence"]] = item["after"]
    state["digest"] = snapshot_digest(state)
    return (
        state["digest"] == record["final_snapshot"]["digest"]
        and state["tables"] == record["final_snapshot"]["tables"]
    )
