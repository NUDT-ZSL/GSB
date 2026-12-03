"""Tombstone retention and delayed physical reclamation."""

from __future__ import annotations

import json
import sqlite3
from typing import Any

from .storage import (
    fetch_inbound_edges,
    fetch_tombstones,
    refresh_current_visibility,
)
from .util import canonical_json


def _next_batch_key(connection: sqlite3.Connection) -> str:
    count = connection.execute(
        "SELECT COUNT(*) AS n FROM reclamation_batches"
    ).fetchone()["n"]
    number = int(count) + 1
    while connection.execute(
        "SELECT 1 FROM reclamation_batches WHERE batch_key = ?",
        (f"REC-{number:06d}",),
    ).fetchone():
        number += 1
    return f"REC-{number:06d}"


def _eligible_unprotected(
    connection: sqlite3.Connection, logical_time: int
) -> tuple[list[dict[str, Any]], int, list[dict[str, Any]]]:
    eligible = []
    protected_skips = []
    for tombstone in fetch_tombstones(connection, active_only=True):
        if int(tombstone["retention_until"]) > logical_time:
            continue
        inbound = fetch_inbound_edges(connection, tombstone["version_id"])
        if inbound:
            protected_skips.append(
                {
                    "version_id": tombstone["version_id"],
                    "tombstone_id": tombstone["tombstone_id"],
                    "protected_ref_ids": [
                        edge["reference_id"] for edge in inbound
                    ],
                }
            )
            continue
        eligible.append(tombstone)
    return eligible, len(protected_skips), protected_skips


def reclaim_batch(
    connection: sqlite3.Connection,
    *,
    logical_time: int,
    batch_limit: int,
    record_empty: bool = True,
) -> dict[str, Any]:
    """Physically release at most ``batch_limit`` expired unprotected tombstones.

    The state changes, batch ledger and current visibility refresh are committed
    in one transaction.  A repeated call at the same logical time simply sees
    the remaining active tombstones, never already reclaimed versions.
    """

    if batch_limit <= 0:
        raise ValueError("batch_limit must be a positive integer")

    connection.execute("BEGIN IMMEDIATE")
    try:
        eligible, protected_skips_count, protected_skips = _eligible_unprotected(
            connection, logical_time
        )
        selected = eligible[:batch_limit]
        if not selected and not record_empty:
            connection.rollback()
            return {
                "batch_no": None,
                "batch_key": None,
                "logical_time": logical_time,
                "batch_limit": batch_limit,
                "candidate_count": len(eligible),
                "protected_skips": protected_skips_count,
                "protected_skip_details": protected_skips,
                "reclaimed_versions": [],
                "reclaimed_objects": [],
                "released_objects": 0,
                "released_bytes": 0,
                "remaining_tombstones": len(
                    fetch_tombstones(connection, active_only=True)
                ),
                "current_visibility": [],
            }
        batch_key = _next_batch_key(connection)
        batch_cursor = connection.execute(
            """
            INSERT INTO reclamation_batches(
                batch_key, logical_time, batch_limit, candidate_count,
                reclaimed_count, released_bytes, protected_skips,
                remaining_tombstones, reclaimed_versions_json
            ) VALUES (?, ?, ?, ?, 0, 0, ?, 0, '[]')
            """,
            (
                batch_key,
                logical_time,
                batch_limit,
                len(eligible),
                protected_skips_count,
            ),
        )
        batch_no = int(batch_cursor.lastrowid)
        reclaimed = []
        released_total = 0
        for tombstone in selected:
            version_id = tombstone["version_id"]
            version = connection.execute(
                "SELECT * FROM versions WHERE version_id = ?", (version_id,)
            ).fetchone()
            if version is None or version["state"] != "tombstone":
                continue
            released_bytes = int(tombstone["content_bytes"] or version["size_bytes"])
            prev_id = version["prev_version_id"]
            next_id = version["next_version_id"]

            connection.execute(
                """
                UPDATE versions
                SET content = NULL, state = 'reclaimed', reclaimed_at = ?,
                    prev_version_id = NULL, next_version_id = NULL
                WHERE version_id = ?
                """,
                (logical_time, version_id),
            )
            if prev_id:
                connection.execute(
                    """
                    UPDATE versions SET next_version_id = ?
                    WHERE version_id = ? AND state != 'reclaimed'
                    """,
                    (next_id, prev_id),
                )
            if next_id:
                connection.execute(
                    """
                    UPDATE versions SET prev_version_id = ?
                    WHERE version_id = ? AND state != 'reclaimed'
                    """,
                    (prev_id, next_id),
                )
            connection.execute(
                """
                UPDATE version_chains
                SET state = 'reclaimed',
                    prev_version_id = NULL,
                    next_version_id = NULL
                WHERE object_id = ? AND version_id = ?
                """,
                (version["object_id"], version_id),
            )
            if prev_id:
                connection.execute(
                    """
                    UPDATE version_chains SET next_version_id = ?
                    WHERE object_id = ? AND version_id = ?
                    """,
                    (next_id, version["object_id"], prev_id),
                )
            if next_id:
                connection.execute(
                    """
                    UPDATE version_chains SET prev_version_id = ?
                    WHERE object_id = ? AND version_id = ?
                    """,
                    (prev_id, version["object_id"], next_id),
                )
            connection.execute(
                """
                UPDATE tombstones
                SET state = 'reclaimed', reclaimed_at = ?, batch_id = ?
                WHERE tombstone_id = ?
                """,
                (logical_time, batch_key, tombstone["tombstone_id"]),
            )
            head_row = connection.execute(
                "SELECT head_version_id FROM documents WHERE object_id = ?",
                (version["object_id"],),
            ).fetchone()
            if head_row and head_row["head_version_id"] == version_id:
                live_row = connection.execute(
                    """
                    SELECT version_id FROM versions
                    WHERE object_id = ? AND state = 'live'
                    ORDER BY version_no DESC, version_id DESC
                    LIMIT 1
                    """,
                    (version["object_id"],),
                ).fetchone()
                connection.execute(
                    "UPDATE documents SET head_version_id = ? WHERE object_id = ?",
                    (
                        live_row["version_id"] if live_row else None,
                        version["object_id"],
                    ),
                )
            connection.execute(
                """
                INSERT INTO reclamation_batch_items(
                    batch_no, version_id, object_id, tombstone_id, released_bytes
                ) VALUES (?, ?, ?, ?, ?)
                """,
                (
                    batch_no,
                    version_id,
                    version["object_id"],
                    tombstone["tombstone_id"],
                    released_bytes,
                ),
            )
            released_total += released_bytes
            reclaimed.append(
                {
                    "version_id": version_id,
                    "object_id": version["object_id"],
                    "tombstone_id": tombstone["tombstone_id"],
                    "released_bytes": released_bytes,
                }
            )

        remaining = connection.execute(
            "SELECT COUNT(*) AS n FROM tombstones WHERE state = 'active'"
        ).fetchone()["n"]
        connection.execute(
            """
            UPDATE reclamation_batches
            SET reclaimed_count = ?, released_bytes = ?,
                remaining_tombstones = ?, reclaimed_versions_json = ?
            WHERE batch_no = ?
            """,
            (
                len(reclaimed),
                released_total,
                int(remaining),
                canonical_json([item["version_id"] for item in reclaimed]),
                batch_no,
            ),
        )
        visibility = refresh_current_visibility(connection, logical_time)
        connection.commit()
    except Exception:
        connection.rollback()
        raise

    return {
        "batch_no": batch_no,
        "batch_key": batch_key,
        "logical_time": logical_time,
        "batch_limit": batch_limit,
        "candidate_count": len(eligible),
        "protected_skips": protected_skips_count,
        "protected_skip_details": protected_skips,
        "reclaimed_versions": [item["version_id"] for item in reclaimed],
        "reclaimed_objects": reclaimed,
        "released_objects": len(reclaimed),
        "released_bytes": released_total,
        "remaining_tombstones": int(remaining),
        "current_visibility": visibility,
    }


def reclaim_until_stable(
    connection: sqlite3.Connection,
    *,
    batch_limit: int,
    start_time: int | None = None,
    max_logical_time: int | None = None,
) -> dict[str, Any]:
    """Advance deterministic logical time until no reclaimable tombstone remains."""

    active = fetch_tombstones(connection, active_only=True)
    if not active:
        return {
            "batches": [],
            "start_logical_time": start_time,
            "end_logical_time": start_time,
            "remaining_tombstones": 0,
            "stopped_reason": "no_active_tombstones",
        }

    minimum_retention = min(int(item["retention_until"]) for item in active)
    logical_time = (
        minimum_retention if start_time is None else max(int(start_time), minimum_retention)
    )
    maximum_retention = max(int(item["retention_until"]) for item in active)
    limit_time = (
        int(max_logical_time)
        if max_logical_time is not None
        else maximum_retention + len(active) + 1
    )

    batches = []
    stopped_reason = "reached_max_logical_time"
    while logical_time <= limit_time:
        active = fetch_tombstones(connection, active_only=True)
        if not active:
            stopped_reason = "no_active_tombstones"
            break
        progressed = False
        while True:
            result = reclaim_batch(
                connection,
                logical_time=logical_time,
                batch_limit=batch_limit,
                record_empty=False,
            )
            if result["released_objects"] == 0:
                break
            progressed = True
            batches.append(result)
            active = fetch_tombstones(connection, active_only=True)
            if not active:
                break
        if not active:
            stopped_reason = "no_active_tombstones"
            break
        if logical_time >= maximum_retention and not progressed:
            stopped_reason = "remaining_tombstones_still_protected"
            break
        logical_time += 1

    return {
        "batches": batches,
        "start_logical_time": batches[0]["logical_time"] if batches else logical_time,
        "end_logical_time": batches[-1]["logical_time"] if batches else logical_time,
        "remaining_tombstones": len(fetch_tombstones(connection, active_only=True)),
        "stopped_reason": stopped_reason,
    }

