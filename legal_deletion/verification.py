"""Post-reclamation graph traversal and snapshot comparison."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .storage import refresh_current_visibility
from .traversal import walk
from .util import canonical_json, sha256_text


def _next_report_key(connection: sqlite3.Connection) -> str:
    count = connection.execute(
        "SELECT COUNT(*) AS n FROM verification_runs"
    ).fetchone()["n"]
    number = int(count) + 1
    while connection.execute(
        "SELECT 1 FROM verification_runs WHERE report_key = ?",
        (f"VERIFY-{number:06d}",),
    ).fetchone():
        number += 1
    return f"VERIFY-{number:06d}"


def _baseline_snapshot(
    connection: sqlite3.Connection, baseline_snapshot_no: int | None
) -> sqlite3.Row | None:
    if baseline_snapshot_no is not None:
        return connection.execute(
            "SELECT * FROM visibility_snapshots WHERE snapshot_no = ?",
            (baseline_snapshot_no,),
        ).fetchone()
    return connection.execute(
        "SELECT * FROM visibility_snapshots ORDER BY snapshot_no DESC LIMIT 1"
    ).fetchone()


def verify(
    connection: sqlite3.Connection,
    *,
    logical_time: int,
    baseline_snapshot_no: int | None = None,
) -> dict[str, Any]:
    """Traverse every version, validate chain pointers and compare visibility."""

    baseline = _baseline_snapshot(connection, baseline_snapshot_no)
    baseline_objects: dict[str, dict[str, Any]] = {}
    baseline_versions: dict[str, dict[str, Any]] = {}
    if baseline is not None:
        baseline_objects = {
            row["object_id"]: dict(row)
            for row in connection.execute(
                """
                SELECT * FROM visibility_snapshot_objects
                WHERE snapshot_no = ? ORDER BY object_id
                """,
                (baseline["snapshot_no"],),
            ).fetchall()
        }
        baseline_versions = {
            row["version_id"]: dict(row)
            for row in connection.execute(
                """
                SELECT * FROM visibility_snapshot_versions
                WHERE snapshot_no = ? ORDER BY object_id, version_no, version_id
                """,
                (baseline["snapshot_no"],),
            ).fetchall()
        }

    # Ensure the materialized view passed to verification is current.
    refresh_current_visibility(connection, logical_time)
    current_objects = {
        row["object_id"]: dict(row)
        for row in connection.execute(
            "SELECT * FROM current_visibility ORDER BY object_id"
        ).fetchall()
    }
    docs = {
        row["object_id"]: dict(row)
        for row in connection.execute(
            "SELECT * FROM documents ORDER BY object_id"
        ).fetchall()
    }
    versions = {
        row["version_id"]: dict(row)
        for row in connection.execute(
            "SELECT * FROM versions ORDER BY object_id, version_no, version_id"
        ).fetchall()
    }

    report_key = _next_report_key(connection)
    object_items: list[dict[str, Any]] = []
    version_items: list[dict[str, Any]] = []
    protection_items: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    item_no = 0

    for object_id in sorted(docs):
        expected = baseline_objects.get(object_id, {})
        actual = current_objects.get(object_id, {})
        expected_visible = bool(expected.get("visible", 0))
        actual_visible = bool(actual.get("visible", 0))
        expected_current = expected.get("current_version_id")
        actual_current = actual.get("current_version_id")
        passed = expected_visible == actual_visible and expected_current == actual_current
        item = {
            "item_type": "object",
            "object_id": object_id,
            "version_id": None,
            "passed": passed,
            "expected": {
                "visible": expected_visible,
                "current_version_id": expected_current,
            },
            "actual": {
                "visible": actual_visible,
                "current_version_id": actual_current,
                "state": actual.get("state"),
                "live_versions": actual.get("live_versions"),
                "tombstone_versions": actual.get("tombstone_versions"),
                "reclaimed_versions": actual.get("reclaimed_versions"),
            },
            "details": {
                "document_status": docs[object_id]["status"],
                "snapshot_object_present": object_id in baseline_objects,
            },
        }
        object_items.append(item)
        if not passed:
            differences.append(
                {
                    "scope": "object_visibility",
                    "object_id": object_id,
                    "version_id": None,
                    "expected": item["expected"],
                    "actual": item["actual"],
                    "reason": "baseline_visibility_mismatch",
                }
            )

    for version_id in sorted(versions, key=lambda item: (
        versions[item]["object_id"],
        versions[item]["version_no"],
        item,
    )):
        version = versions[version_id]
        baseline_version = baseline_versions.get(version_id, {})
        traversal = walk(connection, version_id, max_nodes=5000)
        start_node = traversal["nodes"][0]
        expected_visible = bool(baseline_version.get("visible", 0))
        actual_visible = bool(start_node.get("content_readable"))
        expected_state = baseline_version.get("state")
        actual_state = version["state"]

        chain_errors = []
        if version["state"] == "reclaimed":
            if version["prev_version_id"] is not None:
                chain_errors.append(
                    {
                        "pointer": "prev_version_id",
                        "target": version["prev_version_id"],
                        "reason": "reclaimed_node_retains_pointer",
                    }
                )
            if version["next_version_id"] is not None:
                chain_errors.append(
                    {
                        "pointer": "next_version_id",
                        "target": version["next_version_id"],
                        "reason": "reclaimed_node_retains_pointer",
                    }
                )
        for pointer in ("prev_version_id", "next_version_id"):
            target = version[pointer]
            if target is not None:
                target_row = versions.get(target)
                if target_row is None:
                    chain_errors.append(
                        {
                            "pointer": pointer,
                            "target": target,
                            "reason": "pointer_target_missing",
                        }
                    )
                elif target_row["state"] == "reclaimed":
                    chain_errors.append(
                        {
                            "pointer": pointer,
                            "target": target,
                            "reason": "pointer_target_reclaimed",
                        }
                    )

        adjacency_errors = []
        for edge in traversal["edges"]:
            target = edge["target_node"]
            target_row = versions.get(target["version_id"])
            if target_row is None:
                adjacency_errors.append(
                    {
                        "reference_id": edge["reference_id"],
                        "target_version_id": target["version_id"],
                        "reason": "edge_target_missing",
                    }
                )
            elif target_row["state"] == "reclaimed":
                if not target["missing"] or target.get("content_readable"):
                    adjacency_errors.append(
                        {
                            "reference_id": edge["reference_id"],
                            "target_version_id": target["version_id"],
                            "reason": "reclaimed_target_not_missing",
                        }
                    )
            elif target_row["state"] == "tombstone":
                if not target["missing"] or target.get("content_readable"):
                    adjacency_errors.append(
                        {
                            "reference_id": edge["reference_id"],
                            "target_version_id": target["version_id"],
                            "reason": "tombstone_target_exposed_content",
                        }
                    )
            elif target_row["state"] == "live":
                if not target.get("content_readable"):
                    adjacency_errors.append(
                        {
                            "reference_id": edge["reference_id"],
                            "target_version_id": target["version_id"],
                            "reason": "live_target_not_readable",
                        }
                    )

        passed = (
            expected_visible == actual_visible
            and (actual_visible == (actual_state == "live"))
            and not chain_errors
            and not adjacency_errors
        )
        item = {
            "item_type": "version",
            "object_id": version["object_id"],
            "version_id": version_id,
            "passed": passed,
            "expected": {
                "visible": expected_visible,
                "state": expected_state,
                "content_readable": expected_visible,
            },
            "actual": {
                "visible": actual_visible,
                "state": actual_state,
                "missing": bool(start_node.get("missing")),
                "missing_reason": start_node.get("reason"),
                "content_sha256": (
                    sha256_text(start_node["content"])
                    if start_node.get("content") is not None
                    else None
                ),
                "chain_prev_version_id": version["prev_version_id"],
                "chain_next_version_id": version["next_version_id"],
                "adjacent_targets": [
                    edge["target_node"] for edge in traversal["edges"]
                ],
            },
            "details": {
                "chain_errors": chain_errors,
                "adjacency_errors": adjacency_errors,
                "traversal_visited_count": traversal["visited_count"],
                "traversal_truncated": traversal["truncated"],
            },
        }
        version_items.append(item)
        if not passed:
            differences.append(
                {
                    "scope": "version_visibility_or_graph",
                    "object_id": version["object_id"],
                    "version_id": version_id,
                    "expected": item["expected"],
                    "actual": item["actual"],
                    "chain_errors": chain_errors,
                    "adjacency_errors": adjacency_errors,
                    "reason": "version_visibility_graph_mismatch",
                }
            )

    protected_rows = connection.execute(
        """
        SELECT request_id, target_version_id, decision, decision_code,
               protected_refs_json
        FROM deletion_requests
        WHERE processed = 1 AND decision IN (
            'protected_snapshot', 'protected_collaborator'
        )
        ORDER BY request_id
        """
    ).fetchall()
    for row in protected_rows:
        target = row["target_version_id"]
        version = versions.get(target)
        traversal = walk(connection, target, max_nodes=5000) if version else None
        actual_readable = bool(
            version
            and version["state"] == "live"
            and version["content"] is not None
            and traversal
            and traversal["nodes"][0].get("content_readable")
        )
        passed = actual_readable
        item = {
            "item_type": "protection",
            "object_id": version["object_id"] if version else None,
            "version_id": target,
            "passed": passed,
            "expected": {
                "decision": row["decision"],
                "readable": True,
            },
            "actual": {
                "readable": actual_readable,
                "state": version["state"] if version else "missing",
                "protected_refs": json.loads(row["protected_refs_json"] or "[]"),
            },
            "details": {"request_id": row["request_id"]},
        }
        protection_items.append(item)
        if not passed:
            differences.append(
                {
                    "scope": "protected_version",
                    "object_id": item["object_id"],
                    "version_id": target,
                    "request_id": row["request_id"],
                    "expected": item["expected"],
                    "actual": item["actual"],
                    "reason": "protected_version_not_readable",
                }
            )

    counts = {
        "objects": len(object_items),
        "versions": len(version_items),
        "protected_versions": len(protection_items),
        "differences": len(differences),
    }
    consistent = not differences
    report = {
        "schema_version": 1,
        "report_key": report_key,
        "logical_time": logical_time,
        "baseline_snapshot_no": baseline["snapshot_no"] if baseline else None,
        "baseline_snapshot_key": baseline["snapshot_key"] if baseline else None,
        "consistent": consistent,
        "counts": counts,
        "objects": object_items,
        "versions": version_items,
        "protected_versions": protection_items,
        "differences": differences,
    }

    connection.execute("BEGIN IMMEDIATE")
    try:
        connection.execute(
            """
            INSERT INTO verification_runs(
                report_key, logical_time, baseline_snapshot_no, consistent,
                object_count, version_count, protection_count, diff_count,
                report_json
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                report_key,
                logical_time,
                baseline["snapshot_no"] if baseline else None,
                1 if consistent else 0,
                len(object_items),
                len(version_items),
                len(protection_items),
                len(differences),
                canonical_json(report),
            ),
        )
        entries = [
            *object_items,
            *version_items,
            *protection_items,
        ]
        for index, item in enumerate(entries, start=1):
            connection.execute(
                """
                INSERT INTO verification_items(
                    report_key, item_no, item_type, object_id, version_id,
                    passed, expected_json, actual_json, details_json
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    report_key,
                    index,
                    item["item_type"],
                    item.get("object_id"),
                    item.get("version_id"),
                    1 if item["passed"] else 0,
                    canonical_json(item.get("expected")),
                    canonical_json(item.get("actual")),
                    canonical_json(item.get("details", {})),
                ),
            )
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    return report

