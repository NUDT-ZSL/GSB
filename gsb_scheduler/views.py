from __future__ import annotations

from typing import Any


def _current_placement(snapshot: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {
        placement["job_id"]: placement
        for placement in snapshot.get("placements", [])
    }


def build_views(snapshot: dict[str, Any]) -> dict[str, Any]:
    jobs = {job["job_id"]: job for job in snapshot["jobs"]}
    nodes = {node["node_id"]: node for node in snapshot["nodes"]}
    current_placements = _current_placement(snapshot)
    evaluations = snapshot.get("evaluations", {})
    diagnostics = snapshot.get("diagnostic_history", [])
    preemptions = snapshot.get("preemption_history", [])
    requeues = snapshot.get("requeue_history", [])
    placement_history = snapshot.get("placement_history", [])

    by_job: dict[str, dict[str, Any]] = {}
    for job_id, job in sorted(jobs.items()):
        job_diagnostics = [
            diagnostic
            for diagnostic in diagnostics
            if diagnostic["job_id"] == job_id
        ]
        incoming_preemptions = [
            record
            for record in preemptions
            if record["incoming_job_id"] == job_id
        ]
        victim_preemptions = []
        for record in preemptions:
            for migration in record.get("victim_migrations", []):
                if migration["job_id"] == job_id:
                    victim_preemptions.append(
                        {
                            "preemption_id": record["preemption_id"],
                            "time": record["time"],
                            "incoming_job_id": record["incoming_job_id"],
                            "target_node_id": record["target_node_id"],
                            **migration,
                        }
                    )
        by_job[job_id] = {
            "job_id": job_id,
            "status": job["status"],
            "priority": job["priority"],
            "preemptible": job["preemptible"],
            "group": job["group"],
            "affinity_tags": job["affinity_tags"],
            "declared_cpu": job["declared_cpu"],
            "declared_mem_mb": job["declared_mem_mb"],
            "estimate": job["estimate"],
            "scheduled_demand": job["scheduled_demand"],
            "current_placement": current_placements.get(job_id),
            "placement_history": [
                placement
                for placement in placement_history
                if placement["job_id"] == job_id
            ],
            "latest_placement": next(
                (
                    placement
                    for placement in reversed(placement_history)
                    if placement["job_id"] == job_id
                ),
                None,
            ),
            "current_node_scores": evaluations.get(job_id, []),
            "diagnostics": job_diagnostics,
            "latest_diagnostic": job_diagnostics[-1] if job_diagnostics else None,
            "open_diagnostic": snapshot.get("open_diagnostics", {}).get(job_id),
            "incoming_preemptions": incoming_preemptions,
            "victim_preemptions": victim_preemptions,
            "requeues": [record for record in requeues if record["job_id"] == job_id],
            "last_declaration_change": job.get("last_declaration_change"),
        }

    node_evaluations: dict[str, list[dict[str, Any]]] = {node_id: [] for node_id in nodes}
    for job_id, scores in evaluations.items():
        for score in scores:
            if score["node_id"] in node_evaluations:
                node_evaluations[score["node_id"]].append(score)

    by_node: dict[str, dict[str, Any]] = {}
    for node_id, node in sorted(nodes.items()):
        node_jobs = []
        for job_id in node.get("assigned_jobs", []):
            job = jobs[job_id]
            node_jobs.append(
                {
                    "job_id": job_id,
                    "status": job["status"],
                    "priority": job["priority"],
                    "preemptible": job["preemptible"],
                    "scheduled_cpu": job["scheduled_demand"]["cpu"],
                    "scheduled_mem_mb": job["scheduled_demand"]["mem_mb"],
                }
            )
        by_node[node_id] = {
            "node_id": node_id,
            "cpu_slots": node["cpu_slots"],
            "mem_limit_mb": node["mem_limit_mb"],
            "affinity_labels": node["affinity_labels"],
            "current_sample": node["current_sample"],
            "assigned_cpu": node["assigned_cpu"],
            "assigned_mem_mb": node["assigned_mem_mb"],
            "assigned_jobs": node_jobs,
            "current_job_scores": sorted(
                node_evaluations.get(node_id, []),
                key=lambda score: (-score["total_score"], score["job_id"]),
            ),
            "placement_history": [
                placement
                for placement in placement_history
                if placement["node_id"] == node_id
            ],
            "preemption_records": [
                {
                    "preemption_id": record["preemption_id"],
                    "time": record["time"],
                    "role": "incoming_target",
                    "incoming_job_id": record["incoming_job_id"],
                    "victim_jobs": record["victim_jobs"],
                }
                for record in preemptions
                if record["target_node_id"] == node_id
            ]
            + [
                {
                    "preemption_id": record["preemption_id"],
                    "time": record["time"],
                    "role": (
                        "victim_original_node"
                        if migration["original_node_id"] == node_id
                        else "victim_migration_target"
                    ),
                    "incoming_job_id": record["incoming_job_id"],
                    "job_id": migration["job_id"],
                    "migration_status": migration["migration_status"],
                }
                for record in preemptions
                for migration in record.get("victim_migrations", [])
                if node_id
                in (migration["original_node_id"], migration["target_node_id"])
            ],
            "diagnostics_related": [
                diagnostic
                for diagnostic in diagnostics
                if any(
                    evidence.get("node_id") == node_id
                    for evidence in diagnostic.get("candidate_evidence", [])
                )
            ],
            "requeues": [
                record for record in requeues if record["original_node_id"] == node_id
            ],
        }

    return {
        "snapshot_event_id": snapshot.get("current_event", {}).get("event_id")
        if snapshot.get("current_event")
        else None,
        "logical_time": snapshot.get("logical_time"),
        "by_job": by_job,
        "by_node": by_node,
    }


def filter_views(
    views: dict[str, Any],
    job_id: str | None = None,
    node_id: str | None = None,
) -> dict[str, Any]:
    result: dict[str, Any] = {
        "snapshot_event_id": views.get("snapshot_event_id"),
        "logical_time": views.get("logical_time"),
        "by_job": {},
        "by_node": {},
    }
    if job_id:
        if job_id not in views["by_job"]:
            raise KeyError(f"unknown job id: {job_id}")
        result["by_job"][job_id] = views["by_job"][job_id]
    else:
        result["by_job"] = views["by_job"]
    if node_id:
        if node_id not in views["by_node"]:
            raise KeyError(f"unknown node id: {node_id}")
        result["by_node"][node_id] = views["by_node"][node_id]
    else:
        result["by_node"] = views["by_node"]
    if job_id:
        related_nodes = {
            score["node_id"]
            for score in result["by_job"][job_id]["current_node_scores"]
        }
        related_nodes.update(
            placement["node_id"]
            for placement in result["by_job"][job_id]["placement_history"]
        )
        if not node_id:
            result["by_node"] = {
                key: value
                for key, value in result["by_node"].items()
                if key in related_nodes
            }
    if node_id:
        related_jobs = {
            score["job_id"]
            for score in result["by_node"][node_id]["current_job_scores"]
        }
        related_jobs.update(
            job["job_id"] for job in result["by_node"][node_id]["assigned_jobs"]
        )
        if not job_id:
            result["by_job"] = {
                key: value
                for key, value in result["by_job"].items()
                if key in related_jobs
            }
    return result
