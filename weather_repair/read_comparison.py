"""修复前后同一读取会话的要素取值对比。"""

from __future__ import annotations

import json
from typing import Any

from .db import Database


def read_value_comparison(db: Database, phase: str) -> dict[str, Any]:
    sessions = db.query(
        "SELECT * FROM read_sessions WHERE phase=? ORDER BY record_key", (phase,)
    )
    entries: list[dict[str, Any]] = []
    for session in sessions:
        before = db.query(
            "SELECT * FROM read_observations WHERE session_id=? AND read_phase='before' "
            "ORDER BY replica_id",
            (session["session_id"],),
        )
        after = db.query(
            "SELECT * FROM read_observations WHERE session_id=? AND read_phase='after' "
            "ORDER BY replica_id",
            (session["session_id"],),
        )
        before_by_replica = {str(row["replica_id"]): row for row in before}
        after_by_replica = {str(row["replica_id"]): row for row in after}
        replicas = sorted(set(before_by_replica) | set(after_by_replica))
        changes = []
        for replica_id in replicas:
            before_row = before_by_replica.get(replica_id)
            after_row = after_by_replica.get(replica_id)
            before_value = json.loads(before_row["value_json"]) if before_row else None
            after_value = json.loads(after_row["value_json"]) if after_row else None
            changed = before_value != after_value
            changes.append(
                {
                    "replica_id": replica_id,
                    "before_readable": bool(before_row["readable"]) if before_row else False,
                    "after_readable": bool(after_row["readable"]) if after_row else False,
                    "before_version_id": before_row["version_id"] if before_row else None,
                    "after_version_id": after_row["version_id"] if after_row else None,
                    "before_vector": json.loads(before_row["vector_json"])
                    if before_row
                    else None,
                    "after_vector": json.loads(after_row["vector_json"])
                    if after_row
                    else None,
                    "before_value": before_value,
                    "after_value": after_value,
                    "changed": changed,
                }
            )
        entries.append(
            {
                "session_id": session["session_id"],
                "record_key": session["record_key"],
                "station_id": session["station_id"],
                "observed_at": session["observed_at"],
                "reason": session["reason"],
                "replicas": changes,
            }
        )
    return {
        "phase": phase,
        "session_count": len(entries),
        "changed_replica_count": sum(
            1
            for entry in entries
            for replica in entry["replicas"]
            if replica["changed"]
        ),
        "sessions": entries,
    }
