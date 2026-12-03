"""Read-only traversal over the persisted reference graph."""

from __future__ import annotations

import sqlite3
from collections import deque
from typing import Any


def read_node(connection: sqlite3.Connection, version_id: str) -> dict[str, Any]:
    row = connection.execute(
        """
        SELECT version_id, object_id, version_no, state, content, checksum,
               prev_version_id, next_version_id
        FROM versions WHERE version_id = ?
        """,
        (version_id,),
    ).fetchone()
    if row is None:
        return {
            "version_id": version_id,
            "object_id": None,
            "state": "missing",
            "missing": True,
            "reason": "version_not_found",
            "content": None,
            "chain_prev_version_id": None,
            "chain_next_version_id": None,
        }
    state = row["state"]
    missing = state in {"tombstone", "reclaimed"}
    result = {
        "version_id": row["version_id"],
        "object_id": row["object_id"],
        "version_no": row["version_no"],
        "state": state,
        "missing": missing,
        "reason": (
            "tombstone_period"
            if state == "tombstone"
            else "physically_reclaimed"
            if state == "reclaimed"
            else None
        ),
        "content": row["content"] if state == "live" else None,
        "content_readable": state == "live" and row["content"] is not None,
        "checksum": row["checksum"],
        "chain_prev_version_id": row["prev_version_id"],
        "chain_next_version_id": row["next_version_id"],
    }
    return result


def walk(
    connection: sqlite3.Connection,
    start_version_id: str,
    *,
    max_nodes: int = 10000,
) -> dict[str, Any]:
    """Breadth-first adjacency walk.

    Reclaimed and tombstoned nodes are returned as missing markers with no
    content and are never expanded.  Live nodes expose their content and valid
    outbound edges.
    """

    queue = deque([start_version_id])
    seen: set[str] = set()
    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []
    truncated = False

    while queue:
        version_id = queue.popleft()
        if version_id in seen:
            continue
        seen.add(version_id)
        if len(nodes) >= max_nodes:
            truncated = True
            break

        node = read_node(connection, version_id)
        nodes.append(node)
        if node["missing"]:
            continue

        outbound = connection.execute(
            """
            SELECT reference_id, source_version_id, target_version_id,
                   kind, category, actor_id, context
            FROM reference_edges
            WHERE valid = 1 AND source_version_id = ?
            ORDER BY reference_id
            """,
            (version_id,),
        ).fetchall()
        for edge_row in outbound:
            edge = dict(edge_row)
            target = read_node(connection, edge["target_version_id"])
            linked_node = {
                "version_id": target["version_id"],
                "object_id": target["object_id"],
                "state": target["state"],
                "missing": target["missing"],
                "reason": target["reason"],
                "content_readable": target["content_readable"],
            }
            edges.append(
                {
                    **edge,
                    "target_node": linked_node,
                }
            )
            queue.append(edge["target_version_id"])

    return {
        "start_version_id": start_version_id,
        "nodes": nodes,
        "edges": edges,
        "visited_count": len(nodes),
        "truncated": truncated,
    }

