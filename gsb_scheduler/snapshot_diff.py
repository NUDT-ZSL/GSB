from __future__ import annotations

from typing import Any


def _job_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {job["job_id"]: job for job in snapshot["jobs"]}


def _placement_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        placement["job_id"]: placement
        for placement in snapshot.get("placements", [])
    }


def _node_map(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {node["node_id"]: node for node in snapshot["nodes"]}


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, Any]:
    before_jobs = _job_map(before)
    after_jobs = _job_map(after)
    before_placements = _placement_map(before)
    after_placements = _placement_map(after)
    before_nodes = _node_map(before)
    after_nodes = _node_map(after)

    changed_jobs: list[dict[str, Any]] = []
    for job_id in sorted(set(before_jobs) | set(after_jobs)):
        if job_id not in before_jobs or job_id not in after_jobs:
            changed_jobs.append(
                {
                    "job_id": job_id,
                    "change": "job_added_or_removed",
                    "before": before_jobs.get(job_id),
                    "after": after_jobs.get(job_id),
                }
            )
            continue
        b_job = before_jobs[job_id]
        a_job = after_jobs[job_id]
        b_place = before_placements.get(job_id)
        a_place = after_placements.get(job_id)
        fields = {
            "status": (b_job["status"], a_job["status"]),
            "node_id": (
                (b_place or {}).get("node_id"),
                (a_place or {}).get("node_id"),
            ),
            "scheduled_cpu": (
                (b_place or {}).get("scheduled_cpu"),
                (a_place or {}).get("scheduled_cpu"),
            ),
            "scheduled_mem_mb": (
                (b_place or {}).get("scheduled_mem_mb"),
                (a_place or {}).get("scheduled_mem_mb"),
            ),
            "placement_decision_event": (
                (b_place or {}).get("placement_decision_event"),
                (a_place or {}).get("placement_decision_event"),
            ),
            "placement_score_total": (
                ((b_place or {}).get("placement_score") or {}).get("total_score"),
                ((a_place or {}).get("placement_score") or {}).get("total_score"),
            ),
            "declared_cpu": (b_job["declared_cpu"], a_job["declared_cpu"]),
            "declared_mem_mb": (b_job["declared_mem_mb"], a_job["declared_mem_mb"]),
        }
        changed_fields = {
            field: {"before": pair[0], "after": pair[1]}
            for field, pair in fields.items()
            if pair[0] != pair[1]
        }
        if changed_fields:
            changed_jobs.append(
                {
                    "job_id": job_id,
                    "change": "decision_fields_changed",
                    "changed_fields": changed_fields,
                }
            )

    changed_nodes: list[dict[str, Any]] = []
    for node_id in sorted(set(before_nodes) | set(after_nodes)):
        if node_id not in before_nodes or node_id not in after_nodes:
            changed_nodes.append({"node_id": node_id, "change": "node_added_or_removed"})
            continue
        b_node = before_nodes[node_id]
        a_node = after_nodes[node_id]
        changed_fields = {}
        for field in ("assigned_cpu", "assigned_mem_mb", "assigned_jobs", "current_sample"):
            if b_node.get(field) != a_node.get(field):
                changed_fields[field] = {
                    "before": b_node.get(field),
                    "after": a_node.get(field),
                }
        if changed_fields:
            changed_nodes.append(
                {
                    "node_id": node_id,
                    "change": "node_state_changed",
                    "changed_fields": changed_fields,
                }
            )

    before_diags = before.get("diagnostic_history") or before.get(
        "current_diagnostics", []
    )
    after_diags = after.get("diagnostic_history") or after.get(
        "current_diagnostics", []
    )
    before_diag_ids = {
        diagnostic["diagnostic_id"]
        for diagnostic in before_diags
    }
    after_diag_ids = {
        diagnostic["diagnostic_id"]
        for diagnostic in after_diags
    }
    diagnostics_added = [
        diagnostic
        for diagnostic in after_diags
        if diagnostic["diagnostic_id"] not in before_diag_ids
    ]
    before_preemptions = before.get("preemption_history") or before.get(
        "current_preemptions", []
    )
    after_preemptions = after.get("preemption_history") or after.get(
        "current_preemptions", []
    )
    before_preempt_ids = {
        record["preemption_id"]
        for record in before_preemptions
    }
    after_preempt_ids = {
        record["preemption_id"]
        for record in after_preemptions
    }
    preemptions_added = [
        record
        for record in after_preemptions
        if record["preemption_id"] not in before_preempt_ids
    ]
    removed_preemptions = sorted(before_preempt_ids - after_preempt_ids)

    first_change = changed_jobs[0] if changed_jobs else None
    return {
        "before_event": before.get("current_event"),
        "after_event": after.get("current_event"),
        "before_event_index": before.get("event_index"),
        "after_event_index": after.get("event_index"),
        "identical": not changed_jobs and not changed_nodes and not diagnostics_added and not preemptions_added,
        "first_changed_job": first_change,
        "changed_jobs": changed_jobs,
        "changed_nodes": changed_nodes,
        "diagnostics_added": diagnostics_added,
        "preemptions_added": preemptions_added,
        "removed_preemption_ids": removed_preemptions,
        "counts": {
            "changed_jobs": len(changed_jobs),
            "changed_nodes": len(changed_nodes),
            "diagnostics_added": len(diagnostics_added),
            "preemptions_added": len(preemptions_added),
        },
    }
