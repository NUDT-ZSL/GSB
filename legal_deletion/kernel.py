"""End-to-end orchestration for the local deletion-protection kernel."""

from __future__ import annotations

import json
import sqlite3
from collections import Counter
from pathlib import Path
from typing import Any

from . import reference
from .generator import DEFAULT_BATCH_SIZE, DEFAULT_RETENTION
from .model import build_index
from .protection import main_decisions, process_request
from .reclamation import reclaim_until_stable
from .storage import (
    connect,
    fetch_batches,
    fetch_snapshots,
    fetch_tombstones,
    get_meta,
    initialize_schema,
    persist_index,
    set_meta,
)
from .util import read_json, sha256_json, write_json
from .verification import verify

_VERSION_FILES = ("version_objects.json", "versions.json", "objects.json")
_REFERENCE_FILES = (
    "reference_adjacency.json",
    "references.json",
    "adjacency.json",
)
_REQUEST_FILES = ("deletion_requests.json", "deletion_events.json", "requests.json")
_TRUTH_FILES = ("protected_truth.json", "truth.json")


def _find_file(directory: Path, names: tuple[str, ...], label: str) -> Path:
    for name in names:
        candidate = directory / name
        if candidate.exists():
            return candidate
    raise FileNotFoundError(
        f"{label} input not found in {directory}; tried: {', '.join(names)}"
    )


def load_inputs(data_dir: str | Path) -> dict[str, Any]:
    directory = Path(data_dir)
    version_path = _find_file(directory, _VERSION_FILES, "version object")
    reference_path = _find_file(directory, _REFERENCE_FILES, "reference adjacency")
    request_path = _find_file(directory, _REQUEST_FILES, "deletion request")
    truth_path = None
    for name in _TRUTH_FILES:
        candidate = directory / name
        if candidate.exists():
            truth_path = candidate
            break
    manifest_path = directory / "manifest.json"
    return {
        "version_objects": read_json(version_path),
        "reference_adjacency": read_json(reference_path),
        "deletion_requests": read_json(request_path),
        "protected_truth": read_json(truth_path) if truth_path else None,
        "manifest": read_json(manifest_path) if manifest_path.exists() else None,
        "paths": {
            "version_objects": str(version_path),
            "reference_adjacency": str(reference_path),
            "deletion_requests": str(request_path),
            "protected_truth": str(truth_path) if truth_path else None,
            "manifest": str(manifest_path) if manifest_path.exists() else None,
        },
    }


def _snapshot_comparison(
    connection: sqlite3.Connection,
) -> dict[str, Any]:
    row = connection.execute(
        "SELECT MAX(snapshot_no) AS n FROM visibility_snapshots"
    ).fetchone()
    return {"baseline_snapshot_no": int(row["n"]) if row and row["n"] else None}


def _truth_set_comparison(
    main_result: dict[str, Any], truth: dict[str, Any] | None
) -> dict[str, Any]:
    if truth is None:
        return {
            "available": False,
            "consistent": True,
            "differences": [],
        }
    by_request = main_result.get("by_request", {})
    actual_snapshot = sorted(
        request["target_version_id"]
        for request in by_request.values()
        if request.get("decision") == "protected_snapshot"
    )
    actual_collaborator = sorted(
        request["target_version_id"]
        for request in by_request.values()
        if request.get("decision") == "protected_collaborator"
    )
    actual_union = sorted(
        request["target_version_id"]
        for request in by_request.values()
        if request.get("decision")
        in {"protected_snapshot", "protected_collaborator"}
    )
    expected = truth.get("protected_version_sets", {})
    expected_sets = {
        "snapshot": sorted(expected.get("snapshot", [])),
        "collaborator": sorted(expected.get("collaborator", [])),
        "union": sorted(expected.get("union", [])),
    }
    actual_sets = {
        "snapshot": actual_snapshot,
        "collaborator": actual_collaborator,
        "union": actual_union,
    }
    differences = []
    for category in ("snapshot", "collaborator", "union"):
        if expected_sets[category] != actual_sets[category]:
            differences.append(
                {
                    "field": f"protected_version_sets.{category}",
                    "expected": expected_sets[category],
                    "actual": actual_sets[category],
                }
            )
    return {
        "available": True,
        "consistent": not differences,
        "expected": expected_sets,
        "actual": actual_sets,
        "differences": differences,
    }


def _build_comparison(
    raw_inputs: dict[str, Any],
    main_result: dict[str, Any],
    truth: dict[str, Any] | None,
) -> dict[str, Any]:
    independent = reference.adjudicate(
        raw_inputs["version_objects"],
        raw_inputs["reference_adjacency"],
        raw_inputs["deletion_requests"],
    )
    reference_vs_main = reference.compare(independent, main_result)
    truth_vs_main = (
        reference.compare(truth, main_result) if truth is not None else None
    )
    truth_vs_reference = (
        reference.compare(truth, independent) if truth is not None else None
    )
    truth_sets = _truth_set_comparison(main_result, truth)
    checks = [
        reference_vs_main["consistent"],
        truth_sets["consistent"],
    ]
    if truth_vs_main is not None:
        checks.append(truth_vs_main["consistent"])
    if truth_vs_reference is not None:
        checks.append(truth_vs_reference["consistent"])
    return {
        "schema_version": 1,
        "consistent": all(checks),
        "reference_vs_main": reference_vs_main,
        "truth_vs_main": truth_vs_main,
        "truth_vs_reference": truth_vs_reference,
        "truth_protected_version_sets": truth_sets,
        "trace": {
            "reference": "legal_deletion.reference (does not import main adjudicator)",
            "truth": "generator embedded inbound-direction truth",
        },
    }


def _write_runtime_outputs(
    connection: sqlite3.Connection,
    out_dir: Path,
    *,
    main_result: dict[str, Any],
    comparison: dict[str, Any],
    verification_report: dict[str, Any],
    run_summary: dict[str, Any],
) -> dict[str, str]:
    paths = {
        "protection_decisions": out_dir / "protection_decisions.json",
        "tombstones": out_dir / "tombstones.json",
        "visibility_snapshots": out_dir / "visibility_snapshots.json",
        "reclamation_batches": out_dir / "reclamation_batches.json",
        "adjudication_comparison": out_dir / "adjudication_comparison.json",
        "verification_report": out_dir / "verification_report.json",
        "current_visibility": out_dir / "current_visibility.json",
        "run_summary": out_dir / "run_summary.json",
    }
    snapshots = fetch_snapshots(connection)
    batches = fetch_batches(connection)
    tombstones = fetch_tombstones(connection)
    visibility = [
        {
            **dict(row),
            "visible": bool(row["visible"]),
        }
        for row in connection.execute(
            "SELECT * FROM current_visibility ORDER BY object_id"
        ).fetchall()
    ]
    write_json(paths["protection_decisions"], main_result)
    write_json(
        paths["tombstones"],
        {
            "schema_version": 1,
            "count": len(tombstones),
            "active_count": sum(
                1 for item in tombstones if item["state"] == "active"
            ),
            "reclaimed_count": sum(
                1 for item in tombstones if item["state"] == "reclaimed"
            ),
            "tombstones": tombstones,
        },
    )
    write_json(
        paths["visibility_snapshots"],
        {"schema_version": 1, "snapshots": snapshots},
    )
    write_json(
        paths["reclamation_batches"],
        {"schema_version": 1, "batches": batches},
    )
    write_json(paths["adjudication_comparison"], comparison)
    write_json(paths["verification_report"], verification_report)
    write_json(paths["current_visibility"], {"objects": visibility})
    write_json(paths["run_summary"], run_summary)
    return {key: str(value) for key, value in paths.items()}


def run_kernel(
    data_dir: str | Path,
    out_dir: str | Path,
    *,
    db_path: str | Path | None = None,
    retention: int | None = None,
    batch_size: int | None = None,
    resume: bool = False,
    max_logical_time: int | None = None,
) -> dict[str, Any]:
    raw_inputs = load_inputs(data_dir)
    request_doc = raw_inputs["deletion_requests"]
    if retention is None:
        retention = (
            int(request_doc.get("retention_period", DEFAULT_RETENTION))
            if isinstance(request_doc, dict)
            else DEFAULT_RETENTION
        )
    if batch_size is None:
        batch_size = (
            int(request_doc.get("batch_size_max", DEFAULT_BATCH_SIZE))
            if isinstance(request_doc, dict)
            else DEFAULT_BATCH_SIZE
        )
    if retention < 0:
        raise ValueError("retention must be non-negative")
    if batch_size <= 0:
        raise ValueError("batch_size must be positive")

    index = build_index(
        raw_inputs["version_objects"],
        raw_inputs["reference_adjacency"],
        raw_inputs["deletion_requests"],
    )
    input_digest = sha256_json(
        {
            "version_objects": raw_inputs["version_objects"],
            "reference_adjacency": raw_inputs["reference_adjacency"],
            "deletion_requests": raw_inputs["deletion_requests"],
        }
    )

    output = Path(out_dir)
    output.mkdir(parents=True, exist_ok=True)
    ledger_path = Path(db_path) if db_path is not None else output / "ledger.sqlite"
    connection = connect(ledger_path)
    try:
        if resume:
            existing = connection.execute(
                """
                SELECT name FROM sqlite_master
                WHERE type = 'table' AND name = 'meta'
                """
            ).fetchone()
            if existing is None:
                raise FileNotFoundError(
                    f"cannot resume: ledger schema not found at {ledger_path}"
                )
            previous_digest = get_meta(connection, "input_digest")
            if previous_digest != input_digest:
                raise ValueError(
                    "cannot resume: input digest differs from the persisted run"
                )
            persisted_retention = get_meta(connection, "retention_period")
            persisted_batch_size = get_meta(connection, "batch_size_max")
            if persisted_retention is not None and int(persisted_retention) != retention:
                raise ValueError(
                    "cannot resume: retention differs from the persisted run"
                )
            if (
                persisted_batch_size is not None
                and int(persisted_batch_size) != batch_size
            ):
                raise ValueError(
                    "cannot resume: batch size differs from the persisted run"
                )
        else:
            initialize_schema(connection, reset=True)
            persist_index(
                connection,
                index,
                input_digest=input_digest,
                retention=retention,
                batch_size=batch_size,
            )

        requests = sorted(
            index["requests"],
            key=lambda item: (item["requested_at"], item["request_id"]),
        )
        processed_now = []
        skipped_existing = []
        for request in requests:
            request_id = request["request_id"]
            row = connection.execute(
                "SELECT processed FROM deletion_requests WHERE request_id = ?",
                (request_id,),
            ).fetchone()
            if resume and row is not None and row["processed"]:
                skipped_existing.append(request_id)
                continue
            connection.execute("BEGIN IMMEDIATE")
            try:
                result = process_request(
                    connection,
                    request_id,
                    logical_time=int(request["requested_at"]),
                    retention=retention,
                )
                connection.commit()
            except Exception:
                connection.rollback()
                raise
            processed_now.append(result)

        baseline = _snapshot_comparison(connection)
        if baseline["baseline_snapshot_no"] is not None:
            set_meta(
                connection,
                "baseline_snapshot_no",
                baseline["baseline_snapshot_no"],
            )

        reclamation = reclaim_until_stable(
            connection,
            batch_limit=batch_size,
            max_logical_time=max_logical_time,
        )
        final_logical_time = int(
            reclamation.get("end_logical_time")
            or max((request["requested_at"] for request in requests), default=0)
        )
        verification_report = verify(
            connection,
            logical_time=final_logical_time,
            baseline_snapshot_no=baseline["baseline_snapshot_no"],
        )
        main_result = main_decisions(connection)
        comparison = _build_comparison(
            raw_inputs,
            main_result,
            raw_inputs["protected_truth"],
        )
        tombstones = fetch_tombstones(connection)
        batches = fetch_batches(connection)
        decision_counts = Counter(
            request["decision"]
            for request in main_result["by_request"].values()
        )
        run_summary = {
            "schema_version": 1,
            "ledger_path": str(ledger_path),
            "inputs": raw_inputs["paths"],
            "input_digest": input_digest,
            "retention": retention,
            "batch_size": batch_size,
            "build": index["stats"],
            "build_errors": index["errors"],
            "requests_processed_this_run": len(processed_now),
            "requests_skipped_as_already_processed": len(skipped_existing),
            "decision_counts": dict(sorted(decision_counts.items())),
            "accepted_deletions": sum(
                1 for item in main_result["by_request"].values() if item["accepted"]
            ),
            "tombstones": {
                "total": len(tombstones),
                "active": sum(1 for item in tombstones if item["state"] == "active"),
                "reclaimed": sum(
                    1 for item in tombstones if item["state"] == "reclaimed"
                ),
            },
            "reclamation": {
                "batch_count": len(batches),
                "released_objects": sum(
                    int(item["reclaimed_count"]) for item in batches
                ),
                "released_bytes": sum(
                    int(item["released_bytes"]) for item in batches
                ),
                "remaining_tombstones": reclamation["remaining_tombstones"],
                "stopped_reason": reclamation["stopped_reason"],
            },
            "verification": {
                "report_key": verification_report["report_key"],
                "consistent": verification_report["consistent"],
                "counts": verification_report["counts"],
            },
            "adjudication_comparison_consistent": comparison["consistent"],
            "artifacts": {},
        }
        artifacts = _write_runtime_outputs(
            connection,
            output,
            main_result=main_result,
            comparison=comparison,
            verification_report=verification_report,
            run_summary=run_summary,
        )
        run_summary["artifacts"] = artifacts
        write_json(output / "run_summary.json", run_summary)
        set_meta(connection, "run_status", "complete")
        return run_summary
    finally:
        connection.close()


def _json_column(value: str | None, default: Any) -> Any:
    if not value:
        return default
    return json.loads(value)


def _query_history(
    connection: sqlite3.Connection,
    *,
    request_id: str | None = None,
    logical_time: int | None = None,
    object_id: str | None = None,
) -> dict[str, Any]:
    """Query persisted decisions, tombstones, batches and snapshots by filters."""

    filters = {
        "request_id": request_id,
        "logical_time": logical_time,
        "object_id": object_id,
    }
    request_target_version_id = None
    request_target_object_id = None
    if request_id is not None:
        target_row = connection.execute(
            "SELECT target_version_id FROM deletion_requests WHERE request_id = ?",
            (request_id,),
        ).fetchone()
        if target_row is not None:
            request_target_version_id = target_row["target_version_id"]
            version_row = connection.execute(
                "SELECT object_id FROM versions WHERE version_id = ?",
                (request_target_version_id,),
            ).fetchone()
            request_target_object_id = version_row["object_id"] if version_row else None
    requests = []
    request_sql = "SELECT * FROM deletion_requests WHERE 1=1"
    params: list[Any] = []
    if request_id is not None:
        request_sql += " AND request_id = ?"
        params.append(request_id)
    if logical_time is not None:
        request_sql += " AND logical_time = ?"
        params.append(logical_time)
    if object_id is not None:
        request_sql += " AND target_version_id IN (SELECT version_id FROM versions WHERE object_id = ?)"
        params.append(object_id)
    request_sql += " ORDER BY request_id"
    for row in connection.execute(request_sql, params).fetchall():
        item = dict(row)
        item["metadata"] = _json_column(item.pop("metadata_json"), {})
        item["protected_refs"] = _json_column(
            item.pop("protected_refs_json"), []
        )
        item["protected_ref_ids"] = _json_column(
            item.pop("protected_ref_ids_json"), []
        )
        item["protected_ref_sources"] = _json_column(
            item.pop("protected_sources_json"), []
        )
        item["accepted"] = bool(item["accepted"])
        item["processed"] = bool(item["processed"])
        item["target_missing"] = bool(item["target_missing"])
        requests.append(item)

    tombstone_sql = "SELECT * FROM tombstones WHERE 1=1"
    params = []
    if request_id is not None:
        tombstone_sql += " AND request_id = ?"
        params.append(request_id)
    if logical_time is not None:
        tombstone_sql += " AND (tombstoned_at = ? OR reclaimed_at = ?)"
        params.extend([logical_time, logical_time])
    if object_id is not None:
        tombstone_sql += " AND object_id = ?"
        params.append(object_id)
    tombstone_sql += " ORDER BY tombstoned_at, tombstone_id"
    tombstones = [
        dict(row) for row in connection.execute(tombstone_sql, params).fetchall()
    ]

    snapshot_sql = "SELECT * FROM visibility_snapshots WHERE 1=1"
    params = []
    if request_id is not None:
        snapshot_sql += " AND source_request_id = ?"
        params.append(request_id)
    if logical_time is not None:
        snapshot_sql += " AND logical_time = ?"
        params.append(logical_time)
    snapshot_sql += " ORDER BY snapshot_no"
    snapshots = []
    for row in connection.execute(snapshot_sql, params).fetchall():
        snapshot = dict(row)
        object_sql = """
            SELECT object_id, visible, current_version_id, live_versions,
                   tombstone_versions, reclaimed_versions
            FROM visibility_snapshot_objects WHERE snapshot_no = ?
        """
        object_params: list[Any] = [row["snapshot_no"]]
        if object_id is not None:
            object_sql += " AND object_id = ?"
            object_params.append(object_id)
        snapshot["objects"] = [
            {**dict(item), "visible": bool(item["visible"])}
            for item in connection.execute(
                object_sql + " ORDER BY object_id", object_params
            ).fetchall()
        ]
        snapshot["versions"] = [
            {
                **dict(item),
                "visible": bool(item["visible"]),
                "is_current_head": bool(item["is_current_head"]),
            }
            for item in connection.execute(
                """
                SELECT version_id, object_id, version_no, state, visible,
                       is_current_head, prev_version_id, next_version_id
                FROM visibility_snapshot_versions
                WHERE snapshot_no = ? AND (? IS NULL OR object_id = ?)
                ORDER BY object_id, version_no, version_id
                """,
                (row["snapshot_no"], object_id, object_id),
            ).fetchall()
        ]
        snapshots.append(snapshot)

    batch_sql = "SELECT * FROM reclamation_batches WHERE 1=1"
    params = []
    if logical_time is not None:
        batch_sql += " AND logical_time = ?"
        params.append(logical_time)
    if request_id is not None:
        batch_sql += (
            " AND batch_no IN ("
            "SELECT batch_no FROM reclamation_batch_items "
            "WHERE tombstone_id IN ("
            "SELECT tombstone_id FROM tombstones WHERE request_id = ?"
            ")"
            ")"
        )
        params.append(request_id)
    if object_id is not None:
        batch_sql += (
            " AND batch_no IN ("
            "SELECT batch_no FROM reclamation_batch_items WHERE object_id = ?"
            ")"
        )
        params.append(object_id)
    batch_sql += " ORDER BY batch_no"
    batches = []
    for row in connection.execute(batch_sql, params).fetchall():
        item = dict(row)
        item["reclaimed_versions"] = _json_column(
            item.pop("reclaimed_versions_json"), []
        )
        item["items"] = [
            dict(batch_item)
            for batch_item in connection.execute(
                """
                SELECT version_id, object_id, tombstone_id, released_bytes
                FROM reclamation_batch_items
                WHERE batch_no = ? AND (? IS NULL OR object_id = ?)
                ORDER BY version_id
                """,
                (row["batch_no"], object_id, object_id),
            ).fetchall()
        ]
        batches.append(item)

    verification_sql = "SELECT * FROM verification_runs WHERE 1=1"
    params = []
    if logical_time is not None:
        verification_sql += " AND logical_time = ?"
        params.append(logical_time)
    if object_id is not None:
        verification_sql += (
            " AND report_key IN ("
            "SELECT report_key FROM verification_items WHERE object_id = ?"
            ")"
        )
        params.append(object_id)
    if request_id is not None:
        if request_target_version_id is not None:
            verification_sql += (
                " AND report_key IN ("
                "SELECT report_key FROM verification_items WHERE version_id = ?"
                ")"
            )
            params.append(request_target_version_id)
        else:
            verification_sql += " AND 0"
    verification_sql += " ORDER BY report_key"
    verifications = []
    for row in connection.execute(verification_sql, params).fetchall():
        item = dict(row)
        report = json.loads(item.pop("report_json"))
        if object_id is not None:
            report["objects"] = [
                entry
                for entry in report.get("objects", [])
                if entry.get("object_id") == object_id
            ]
            report["versions"] = [
                entry
                for entry in report.get("versions", [])
                if entry.get("object_id") == object_id
            ]
            report["protected_versions"] = [
                entry
                for entry in report.get("protected_versions", [])
                if entry.get("object_id") == object_id
            ]
            report["differences"] = [
                entry
                for entry in report.get("differences", [])
                if entry.get("object_id") == object_id
            ]
        if request_id is not None:
            report["objects"] = [
                entry
                for entry in report.get("objects", [])
                if entry.get("object_id") == request_target_object_id
            ]
            report["versions"] = [
                entry
                for entry in report.get("versions", [])
                if entry.get("version_id") == request_target_version_id
            ]
            report["protected_versions"] = [
                entry
                for entry in report.get("protected_versions", [])
                if entry.get("version_id") == request_target_version_id
                and entry.get("details", {}).get("request_id") == request_id
            ]
            report["differences"] = [
                entry
                for entry in report.get("differences", [])
                if entry.get("version_id") == request_target_version_id
                or entry.get("request_id") == request_id
            ]
        verifications.append(
            {
                **item,
                "consistent": bool(row["consistent"]),
                "report": report,
            }
        )

    object_record = None
    if object_id is not None:
        document = connection.execute(
            "SELECT * FROM documents WHERE object_id = ?", (object_id,)
        ).fetchone()
        if document is not None:
            object_record = {
                **dict(document),
                "rejection": _json_column(document["rejection_json"], {}),
                "versions": [
                    dict(row)
                    for row in connection.execute(
                        """
                        SELECT * FROM versions WHERE object_id = ?
                        ORDER BY version_no, version_id
                        """,
                        (object_id,),
                    ).fetchall()
                ],
                "build_errors": [
                    {
                        **dict(row),
                        "details": _json_column(row["details_json"], {}),
                    }
                    for row in connection.execute(
                        """
                        SELECT * FROM build_errors
                        WHERE object_id = ? OR object_id IS NULL
                        ORDER BY error_no
                        """,
                        (object_id,),
                    ).fetchall()
                ],
                "current_visibility": (
                    {
                        **dict(
                            connection.execute(
                                """
                                SELECT * FROM current_visibility
                                WHERE object_id = ?
                                """,
                                (object_id,),
                            ).fetchone()
                        ),
                        "visible": bool(
                            connection.execute(
                                """
                                SELECT visible FROM current_visibility
                                WHERE object_id = ?
                                """,
                                (object_id,),
                            ).fetchone()["visible"]
                        ),
                    }
                    if connection.execute(
                        "SELECT 1 FROM current_visibility WHERE object_id = ?",
                        (object_id,),
                    ).fetchone()
                    else None
                ),
            }

    return {
        "filters": filters,
        "requests": requests,
        "tombstones": tombstones,
        "visibility_snapshots": snapshots,
        "reclamation_batches": batches,
        "verification_runs": verifications,
        "object": object_record,
    }


def query_history(
    db_path_or_connection: sqlite3.Connection | str | Path,
    *,
    request_id: str | None = None,
    logical_time: int | None = None,
    object_id: str | None = None,
) -> dict[str, Any]:
    """Public history query accepting either a path or an open connection."""

    owns_connection = not isinstance(db_path_or_connection, sqlite3.Connection)
    connection = (
        connect(db_path_or_connection)
        if owns_connection
        else db_path_or_connection
    )
    try:
        return _query_history(
            connection,
            request_id=request_id,
            logical_time=logical_time,
            object_id=object_id,
        )
    finally:
        if owns_connection:
            connection.close()

