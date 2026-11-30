"""Human-readable reports derived from persisted records."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

from .snapshots import canonical_json


def build_report(
    record: dict[str, Any],
    *,
    verification: dict[str, Any] | None = None,
) -> dict[str, Any]:
    savepoints = record.get("savepoints", [])
    savepoint_trace = [
        {
            "event": event.get("event"),
            "savepoint": event.get("savepoint"),
            "instance_id": event.get("instance_id", event.get("target_instance")),
            "step_id": event.get("step_id"),
            "stack": event.get("stack")
            or event.get("stack_after")
            or event.get("stack_before"),
            "snapshot": event.get("snapshot") or event.get("data_after"),
            "locks": event.get("locks"),
            "cursors": event.get("cursors"),
            "data_diff": event.get("data_diff", event.get("segment_diff", [])),
            "locks_released": (
                event.get("locks", {}).get("released", [])
                if isinstance(event.get("locks"), dict)
                else []
            ),
            "locks_restored": (
                event.get("locks", {}).get("restored", [])
                if isinstance(event.get("locks"), dict)
                else []
            ),
            "cursor_changes": (
                event.get("cursors", {}).get("changes", [])
                if isinstance(event.get("cursors"), dict)
                else []
            ),
        }
        for event in record.get("savepoint_events", [])
    ]
    lock_summary = {
        "transaction_locks_final": record.get("locks", {}).get(
            "transaction_locks", []
        ),
        "holders_final": record.get("locks", {}).get("holders", {}),
        "pending_final": record.get("locks", {}).get("pending", []),
        "concurrent_decisions": record.get("concurrent_results", []),
        "events": record.get("lock_events", []),
    }
    cursor_summary = {
        "final": record.get("cursors", {}).get("final", []),
        "events": record.get("cursors", {}).get("events", []),
        "checkpoint_positions": [
            {
                "instance_id": checkpoint["instance_id"],
                "savepoint": checkpoint["name"],
                "cursors": checkpoint["cursors"],
            }
            for checkpoint in record.get("savepoint_checkpoints", [])
        ],
    }
    report = {
        "format": "cold-chain-txmanager/report-v1",
        "case": record.get("case_summary"),
        "outcome": record.get("outcome"),
        "record_digest": record.get("record_digest"),
        "initial_snapshot": record.get("initial_snapshot"),
        "final_snapshot": record.get("final_snapshot"),
        "data_snapshot_diff": record.get("data_snapshot_diff", []),
        "sequence_diff": record.get("sequence_diff", []),
        "continuity_checks": record.get("continuity_checks", []),
        "savepoint_trace": savepoint_trace,
        "savepoint_summaries": savepoints,
        "failure_recovery": record.get("failures", []),
        "statement_log": record.get("statement_log", []),
        "locks": lock_summary,
        "cursors": cursor_summary,
        "verification": verification,
        "replay": {
            "required": True,
            "record_contains_full_case": True,
            "record_contains_initial_and_final_snapshots": True,
            "journal_event_count": len(record.get("data_change_journal", [])),
        },
    }
    return report


def write_json(path: str | Path, payload: dict[str, Any]) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    temporary = target.with_suffix(target.suffix + ".tmp")
    temporary.write_text(
        json.dumps(
            payload,
            ensure_ascii=False,
            sort_keys=True,
            indent=2,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    os.replace(temporary, target)


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))
