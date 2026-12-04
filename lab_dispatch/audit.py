import json
from typing import Any

from .events import sorted_events
from .tasks import TaskManifest, build_idempotency_key


def _request_key(event: dict[str, Any], manifest: TaskManifest | None) -> str:
    if event.get("idempotency_key"):
        return str(event["idempotency_key"])
    shard_key = str(event.get("shard_key", "") or "")
    task_id = str(event["task_id"])
    task = manifest.lookup(shard_key, task_id) if manifest is not None and shard_key else None
    if task is None and manifest is not None:
        matches = manifest.lookup_by_task_id(task_id)
        if len(matches) == 1:
            task = matches[0]
    prefix = task.idempotency_prefix if task is not None else str(event.get("idempotency_prefix", "UNKNOWN"))
    return build_idempotency_key(prefix, task_id, event["exec_seq"])


def audit_idempotency(
    events: list[dict[str, Any]],
    manifest: TaskManifest | None = None,
) -> list[dict[str, Any]]:
    """Recompute duplicate/new verdicts from request order and successful receipts only."""
    ordered = sorted_events(events)
    request_info: dict[str, dict[str, Any]] = {}
    for event in ordered:
        if event.get("type") == "request":
            request_id = str(event["request_id"])
            request_info[request_id] = {
                "request_id": request_id,
                "event_id": str(event.get("event_id", "")),
                "time": int(event["time"]),
                "node_id": str(event["node_id"]),
                "idempotency_key": _request_key(event, manifest),
            }

    executed: dict[str, dict[str, Any]] = {}
    rows: list[dict[str, Any]] = []

    for event in ordered:
        event_type = event.get("type")
        if event_type == "request":
            request = request_info[str(event["request_id"])]
            key = request["idempotency_key"]
            first = executed.get(key)
            rows.append(
                {
                    "request_id": request["request_id"],
                    "idempotency_key": key,
                    "expected_idem_result": "duplicate" if first else "new",
                    "first_request_id": first["first_request_id"] if first else None,
                    "first_node_id": first["first_node_id"] if first else None,
                    "first_time": first["first_time"] if first else None,
                    "first_receipt_id": first["first_receipt_id"] if first else None,
                    "first_receipt_no": first["first_receipt_no"] if first else None,
                }
            )
        elif event_type == "receipt" and str(event.get("status", "success")) == "success":
            request_id = str(event["request_id"])
            request = request_info.get(request_id)
            key = request["idempotency_key"] if request else str(event.get("idempotency_key", ""))
            if key and key not in executed:
                executed[key] = {
                    "idempotency_key": key,
                    "first_request_id": request_id,
                    "first_node_id": str(event.get("node_id") or (request["node_id"] if request else "")),
                    "first_time": request["time"] if request else int(event["time"]),
                    "first_receipt_id": str(event["receipt_id"]),
                    "first_receipt_no": str(event.get("receipt_no", event["receipt_id"])),
                    "receipt_time": int(event["time"]),
                }

    return rows


def audit_from_database(conn: Any) -> list[dict[str, Any]]:
    from .tasks import Task

    task_rows = conn.execute("SELECT * FROM tasks").fetchall()
    tasks = [
        Task(
            task_id=row["task_id"],
            shard_key=row["shard_key"],
            period_seconds=int(row["period_seconds"]),
            priority=int(row["priority"]),
            idempotency_prefix=row["idempotency_prefix"],
            source_file=row["source_file"],
            source_line=int(row["source_line"]),
        )
        for row in task_rows
    ]
    manifest = TaskManifest(tasks=tasks, rejections=[], source_file="sqlite:tasks")
    events = [
        json.loads(row["payload_json"])
        for row in conn.execute("SELECT payload_json FROM event_log ORDER BY seq, event_time")
    ]
    return audit_idempotency(events, manifest)
