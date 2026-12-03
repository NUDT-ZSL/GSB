"""Main deletion adjudicator and tombstone/snapshot writer.

The main module reads persisted graph edges.  The independent reference
implementation lives in ``legal_deletion.reference`` and intentionally does
not share this classification function.
"""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from . import errors
from .storage import (
    fetch_inbound_edges,
    fetch_versions,
    refresh_current_visibility,
)
from .util import canonical_json


def classify_inbound(inbound: list[dict[str, Any]]) -> dict[str, Any]:
    protected_refs = []
    for edge in inbound:
        protected_refs.append(
            {
                "reference_id": edge["reference_id"],
                "source_version_id": edge["source_version_id"],
                "target_version_id": edge["target_version_id"],
                "kind": edge["kind"],
                "category": edge["category"],
                "actor_id": edge.get("actor_id"),
                "context": edge.get("context", ""),
            }
        )
    categories = sorted({item["category"] for item in protected_refs})
    if "snapshot" in categories:
        return {
            "decision": "protected_snapshot",
            "decision_code": 1,
            "protection_priority": "snapshot",
            "protected_refs": protected_refs,
            "protected_ref_ids": [item["reference_id"] for item in protected_refs],
            "protected_sources": sorted(
                {item["source_version_id"] for item in protected_refs}
            ),
        }
    if categories:
        return {
            "decision": "protected_collaborator",
            "decision_code": 2,
            "protection_priority": "collaborator",
            "protected_refs": protected_refs,
            "protected_ref_ids": [item["reference_id"] for item in protected_refs],
            "protected_sources": sorted(
                {item["source_version_id"] for item in protected_refs}
            ),
        }
    return {
        "decision": "deletable",
        "decision_code": 0,
        "protection_priority": "none",
        "protected_refs": [],
        "protected_ref_ids": [],
        "protected_sources": [],
    }


def _next_identifier(
    connection: sqlite3.Connection, table: str, column: str, prefix: str
) -> str:
    count = connection.execute(f"SELECT COUNT(*) AS n FROM {table}").fetchone()["n"]
    candidate_number = int(count) + 1
    while True:
        candidate = f"{prefix}-{candidate_number:06d}"
        exists = connection.execute(
            f"SELECT 1 FROM {table} WHERE {column} = ?", (candidate,)
        ).fetchone()
        if exists is None:
            return candidate
        candidate_number += 1


def _create_snapshot(
    connection: sqlite3.Connection,
    *,
    logical_time: int,
    request_id: str | None,
    reason: str,
) -> dict[str, Any]:
    snapshot_key = _next_identifier(
        connection, "visibility_snapshots", "snapshot_key", "SNAP"
    )
    cursor = connection.execute(
        """
        INSERT INTO visibility_snapshots(
            snapshot_key, logical_time, source_request_id, reason
        ) VALUES (?, ?, ?, ?)
        """,
        (snapshot_key, logical_time, request_id, reason),
    )
    snapshot_no = int(cursor.lastrowid)
    documents = connection.execute(
        """
        SELECT d.object_id, d.status, d.head_version_id
        FROM documents d
        ORDER BY d.object_id
        """
    ).fetchall()
    object_rows = []
    version_rows = []
    for document in documents:
        versions = connection.execute(
            """
            SELECT version_id, object_id, version_no, state,
                   prev_version_id, next_version_id
            FROM versions
            WHERE object_id = ?
            ORDER BY version_no, version_id
            """,
            (document["object_id"],),
        ).fetchall()
        live_versions = sum(1 for version in versions if version["state"] == "live")
        tombstone_versions = sum(
            1 for version in versions if version["state"] == "tombstone"
        )
        reclaimed_versions = sum(
            1 for version in versions if version["state"] == "reclaimed"
        )
        head = document["head_version_id"]
        head_live = any(
            version["version_id"] == head and version["state"] == "live"
            for version in versions
        )
        visible = 1 if document["status"] == "active" and head_live else 0
        connection.execute(
            """
            INSERT INTO visibility_snapshot_objects(
                snapshot_no, object_id, visible, current_version_id,
                live_versions, tombstone_versions, reclaimed_versions
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                snapshot_no,
                document["object_id"],
                visible,
                head,
                live_versions,
                tombstone_versions,
                reclaimed_versions,
            ),
        )
        object_rows.append(
            {
                "object_id": document["object_id"],
                "visible": bool(visible),
                "current_version_id": head,
                "live_versions": live_versions,
                "tombstone_versions": tombstone_versions,
                "reclaimed_versions": reclaimed_versions,
            }
        )
        for version in versions:
            visible_version = version["state"] == "live"
            is_head = version["version_id"] == head
            connection.execute(
                """
                INSERT INTO visibility_snapshot_versions(
                    snapshot_no, version_id, object_id, version_no,
                    state, visible, is_current_head,
                    prev_version_id, next_version_id
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    snapshot_no,
                    version["version_id"],
                    version["object_id"],
                    version["version_no"],
                    version["state"],
                    1 if visible_version else 0,
                    1 if is_head else 0,
                    version["prev_version_id"],
                    version["next_version_id"],
                ),
            )
            version_rows.append(
                {
                    "version_id": version["version_id"],
                    "object_id": version["object_id"],
                    "version_no": version["version_no"],
                    "state": version["state"],
                    "visible": visible_version,
                    "is_current_head": is_head,
                    "prev_version_id": version["prev_version_id"],
                    "next_version_id": version["next_version_id"],
                }
            )
    return {
        "snapshot_no": snapshot_no,
        "snapshot_key": snapshot_key,
        "logical_time": logical_time,
        "source_request_id": request_id,
        "reason": reason,
        "objects": object_rows,
        "versions": version_rows,
    }


def _move_head_to_latest_live(
    connection: sqlite3.Connection, object_id: str
) -> str | None:
    row = connection.execute(
        """
        SELECT version_id FROM versions
        WHERE object_id = ? AND state = 'live'
        ORDER BY version_no DESC, version_id DESC
        LIMIT 1
        """,
        (object_id,),
    ).fetchone()
    head = row["version_id"] if row else None
    connection.execute(
        "UPDATE documents SET head_version_id = ? WHERE object_id = ?",
        (head, object_id),
    )
    return head


def process_request(
    connection: sqlite3.Connection,
    request_id: str,
    *,
    logical_time: int,
    retention: int,
    create_snapshot: bool = True,
) -> dict[str, Any]:
    """Adjudicate one persisted deletion request inside the caller's transaction."""

    request = connection.execute(
        "SELECT * FROM deletion_requests WHERE request_id = ?", (request_id,)
    ).fetchone()
    if request is None:
        raise KeyError(f"unknown request: {request_id}")

    target = request["target_version_id"]
    version = connection.execute(
        "SELECT * FROM versions WHERE version_id = ?", (target,)
    ).fetchone()
    if version is None:
        result = {
            "request_id": request_id,
            "target_version_id": target,
            "logical_time": logical_time,
            "decision": "target_missing",
            "decision_code": errors.TARGET_NOT_FOUND,
            "protection_priority": "none",
            "protected_refs": [],
            "protected_ref_ids": [],
            "protected_sources": [],
            "accepted": False,
            "tombstone_id": None,
            "snapshot_key": None,
        }
        connection.execute(
            """
            UPDATE deletion_requests
            SET processed = 1, logical_time = ?, decision = ?,
                decision_code = ?, protection_priority = 'none',
                protected_refs_json = '[]', protected_ref_ids_json = '[]',
                protected_sources_json = '[]', accepted = 0,
                target_missing = 1
            WHERE request_id = ?
            """,
            (logical_time, result["decision"], result["decision_code"], request_id),
        )
        if create_snapshot:
            snapshot = _create_snapshot(
                connection,
                logical_time=logical_time,
                request_id=request_id,
                reason="request_target_missing",
            )
            result["snapshot_key"] = snapshot["snapshot_key"]
        refresh_current_visibility(connection, logical_time)
        return result

    inbound = fetch_inbound_edges(connection, target)
    classification = classify_inbound(inbound)
    accepted = False
    tombstone_id = None

    if classification["decision"] == "deletable":
        if version["state"] == "live":
            tombstone_id = _next_identifier(
                connection, "tombstones", "tombstone_id", "TMB"
            )
            connection.execute(
                """
                INSERT INTO tombstones(
                    tombstone_id, version_id, object_id, request_id,
                    tombstoned_at, retention_until, state,
                    content_bytes
                ) VALUES (?, ?, ?, ?, ?, ?, 'active', ?)
                """,
                (
                    tombstone_id,
                    target,
                    version["object_id"],
                    request_id,
                    logical_time,
                    logical_time + retention,
                    version["size_bytes"],
                ),
            )
            connection.execute(
                """
                UPDATE versions
                SET state = 'tombstone', tombstoned_at = ?,
                    protected_class = 'none'
                WHERE version_id = ?
                """,
                (logical_time, target),
            )
            connection.execute(
                """
                UPDATE version_chains SET state = 'tombstone'
                WHERE object_id = ? AND version_id = ?
                """,
                (version["object_id"], target),
            )
            connection.execute(
                """
                UPDATE documents
                SET head_version_id = CASE
                    WHEN head_version_id = ? THEN (
                        SELECT version_id FROM versions
                        WHERE object_id = ? AND state = 'live'
                        ORDER BY version_no DESC, version_id DESC
                        LIMIT 1
                    )
                    ELSE head_version_id
                END
                WHERE object_id = ?
                """,
                (target, version["object_id"], version["object_id"]),
            )
            accepted = True
        elif version["state"] == "tombstone":
            row = connection.execute(
                "SELECT tombstone_id FROM tombstones WHERE version_id = ?", (target,)
            ).fetchone()
            tombstone_id = row["tombstone_id"] if row else None
            accepted = True

    connection.execute(
        """
        UPDATE deletion_requests
        SET processed = 1, logical_time = ?, decision = ?, decision_code = ?,
            protection_priority = ?, protected_refs_json = ?,
            protected_ref_ids_json = ?, protected_sources_json = ?,
            accepted = ?, tombstone_id = ?, target_missing = 0
        WHERE request_id = ?
        """,
        (
            logical_time,
            classification["decision"],
            classification["decision_code"],
            classification["protection_priority"],
            canonical_json(classification["protected_refs"]),
            canonical_json(classification["protected_ref_ids"]),
            canonical_json(classification["protected_sources"]),
            1 if accepted else 0,
            tombstone_id,
            request_id,
        ),
    )

    snapshot_key = None
    if create_snapshot:
        snapshot = _create_snapshot(
            connection,
            logical_time=logical_time,
            request_id=request_id,
            reason=(
                "accepted_deletion"
                if accepted
                else f"protected_{classification['protection_priority']}"
            ),
        )
        snapshot_key = snapshot["snapshot_key"]
    refresh_current_visibility(connection, logical_time)

    return {
        "request_id": request_id,
        "target_version_id": target,
        "logical_time": logical_time,
        "decision": classification["decision"],
        "decision_code": classification["decision_code"],
        "protection_priority": classification["protection_priority"],
        "protected_refs": classification["protected_refs"],
        "protected_ref_ids": classification["protected_ref_ids"],
        "protected_ref_sources": classification["protected_sources"],
        "protected_versions": (
            [target] if classification["protected_refs"] else []
        ),
        "accepted": accepted,
        "tombstone_id": tombstone_id,
        "snapshot_key": snapshot_key,
    }


def main_decisions(connection: sqlite3.Connection) -> dict[str, Any]:
    by_request = {}
    for row in connection.execute(
        """
        SELECT request_id, target_version_id, decision, decision_code,
               protection_priority, protected_refs_json,
               protected_ref_ids_json, protected_sources_json,
               accepted, tombstone_id, logical_time, target_missing
        FROM deletion_requests
        WHERE processed = 1
        ORDER BY request_id
        """
    ).fetchall():
        by_request[row["request_id"]] = {
            "request_id": row["request_id"],
            "target_version_id": row["target_version_id"],
            "decision": row["decision"],
            "decision_code": row["decision_code"],
            "protection_priority": row["protection_priority"],
            "protected_refs": json.loads(row["protected_refs_json"] or "[]"),
            "protected_ref_ids": json.loads(row["protected_ref_ids_json"] or "[]"),
            "protected_ref_sources": json.loads(
                row["protected_sources_json"] or "[]"
            ),
            "protected_versions": (
                [row["target_version_id"]]
                if json.loads(row["protected_refs_json"] or "[]")
                and row["target_missing"] == 0
                else []
            ),
            "accepted": bool(row["accepted"]),
            "tombstone_id": row["tombstone_id"],
            "logical_time": row["logical_time"],
        }
    return {
        "implementation": "main_adjudicator",
        "by_request": by_request,
    }

