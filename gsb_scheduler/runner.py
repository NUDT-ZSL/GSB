from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

from tools.reference_scorer import compute_reference

from .generator import generate_dataset
from .kernel import Kernel, load_latest_snapshot
from .snapshot_diff import diff_snapshots
from .util import read_json, stable_hash, write_json
from .views import build_views


GENERATED_FILES = (
    "dataset.json",
    "estimates.json",
    "scheduling_scores.json",
    "placements.json",
    "diagnostics.json",
    "preemptions.json",
    "local_vs_full.json",
    "reference_verification.json",
    "views.json",
    "snapshot_diff.json",
    "final_snapshot.json",
    "latest_snapshot.json",
    "run_manifest.json",
)


def _prepare_fresh_output(out_dir: Path) -> None:
    snapshots = out_dir / "snapshots"
    if snapshots.exists():
        shutil.rmtree(snapshots)
    for filename in GENERATED_FILES:
        path = out_dir / filename
        if path.exists():
            path.unlink()
    snapshots.mkdir(parents=True, exist_ok=True)


def _load_or_create_dataset(out_dir: Path, seed: int, resume: bool) -> dict[str, Any]:
    dataset_path = out_dir / "dataset.json"
    rebuilt = generate_dataset(seed)
    if resume and dataset_path.exists():
        stored = read_json(dataset_path)
        if stored.get("seed") != seed:
            raise ValueError("stored dataset seed does not match --seed")
        if stored.get("dataset_hash") != rebuilt.get("dataset_hash"):
            raise ValueError("stored dataset differs from deterministic rebuild")
        return stored
    write_json(dataset_path, rebuilt)
    return rebuilt


def _last_two_state_snapshots(out_dir: Path) -> tuple[dict[str, Any] | None, dict[str, Any] | None]:
    states = sorted((out_dir / "snapshots").glob("state_*.json"))
    if len(states) < 2:
        return None, None
    return read_json(states[-2]), read_json(states[-1])


def _write_snapshot_index(out_dir: Path) -> None:
    entries = []
    for path in sorted((out_dir / "snapshots").glob("state_*.json")):
        snapshot = read_json(path)
        entries.append(
            {
                "file": str(path.relative_to(out_dir)),
                "sequence": int(path.stem.split("_")[-1]),
                "event_index": snapshot.get("event_index"),
                "logical_time": snapshot.get("logical_time"),
                "event_id": (snapshot.get("current_event") or {}).get("event_id"),
                "snapshot_checksum": snapshot.get("snapshot_checksum"),
            }
        )
    pre_events = []
    for path in sorted((out_dir / "snapshots").glob("pre_*.json")):
        snapshot = read_json(path)
        pre_events.append(
            {
                "file": str(path.relative_to(out_dir)),
                "event_index_before": snapshot.get("event_index"),
                "logical_time_before": snapshot.get("logical_time"),
                "next_event": snapshot.get("next_event"),
                "snapshot_checksum": snapshot.get("snapshot_checksum"),
            }
        )
    write_json(
        out_dir / "snapshots" / "index.json",
        {
            "seed": read_json(out_dir / "dataset.json")["seed"],
            "state_snapshots": entries,
            "pre_event_snapshots": pre_events,
        },
    )


def run_kernel(
    *,
    seed: int,
    out_dir: str | Path,
    resume: bool = False,
    max_events: int | None = None,
) -> dict[str, Any]:
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    if not resume:
        _prepare_fresh_output(out)
    else:
        (out / "snapshots").mkdir(parents=True, exist_ok=True)

    dataset = _load_or_create_dataset(out, seed, resume)
    snapshot_dir = out / "snapshots"
    if resume:
        latest = load_latest_snapshot(snapshot_dir)
        if latest is None:
            raise FileNotFoundError(f"no resumable snapshot under {snapshot_dir}")
        kernel = Kernel.from_snapshot(dataset, latest, snapshot_dir=snapshot_dir)
        resumed_from = {
            "event_index": latest.get("event_index"),
            "logical_time": latest.get("logical_time"),
            "event_id": (latest.get("current_event") or {}).get("event_id"),
            "snapshot_checksum": latest.get("snapshot_checksum"),
        }
    else:
        kernel = Kernel(dataset, snapshot_dir=snapshot_dir, persist=True)
        resumed_from = None

    final = kernel.run(max_events=max_events)
    write_json(out / "final_snapshot.json", final)
    write_json(out / "latest_snapshot.json", final)

    jobs = {job["job_id"]: job for job in final["jobs"]}
    estimates = {
        "seed": seed,
        "dataset_hash": dataset["dataset_hash"],
        "formula_version": 1,
        "jobs": [
            {
                "job_id": job_id,
                **job["estimate"],
            }
            for job_id, job in sorted(jobs.items())
        ],
        "overdeclared_jobs": [
            job_id
            for job_id, job in sorted(jobs.items())
            if job["estimate"].get("recommendation")
        ],
    }
    write_json(out / "estimates.json", estimates)

    current_scores: dict[str, Any] = {}
    for job_id, scores in final.get("evaluations", {}).items():
        current_scores[job_id] = scores
    node_centered: dict[str, list[dict[str, Any]]] = {
        node["node_id"]: [] for node in final["nodes"]
    }
    for job_id, scores in final.get("evaluations", {}).items():
        for score in scores:
            node_centered[score["node_id"]].append(score)
    for node_id in node_centered:
        node_centered[node_id].sort(
            key=lambda score: (-int(score["total_score"]), score["job_id"])
        )
    score_output = {
        "seed": seed,
        "formula": {
            "total": "quota_points + affinity_points + load_points",
            "quota": (
                "round(220*max(0,remaining_cpu_after_job)/cpu_slots + "
                "180*max(0,remaining_mem_after_job)/mem_limit_mb)"
            ),
            "affinity": (
                "300 if all required tags match; 240 neutral without requirement; "
                "60 for unconstrained request on label-less node; 0 on missing required tags"
            ),
            "load": (
                "round(130*(1-sample_cpu/cpu_slots) + "
                "70*(1-sample_mem/mem_limit_mb)); stale/unavailable samples score 0 "
                "with explicit downweight reason"
            ),
            "tie_break": "total_score descending, then node_id ascending",
        },
        "current_evaluations": current_scores,
        "node_centered_current": node_centered,
        "placement_score_breakdowns": [
            {
                "job_id": placement["job_id"],
                "node_id": placement["node_id"],
                "decision_event_id": placement["placement_decision_event"],
                "placed_at": placement["placed_at"],
                "placement_kind": placement["placement_kind"],
                "score": placement["placement_score"],
            }
            for placement in final.get("placement_history", [])
        ],
    }
    write_json(out / "scheduling_scores.json", score_output)

    write_json(
        out / "placements.json",
        {
            "seed": seed,
            "current_placements": final.get("placements", []),
            "placement_history": final.get("placement_history", []),
        },
    )
    write_json(
        out / "diagnostics.json",
        {
            "seed": seed,
            "open_diagnostics": final.get("open_diagnostics", {}),
            "diagnostic_history": final.get("diagnostic_history", []),
            "categories": {
                category: sum(
                    1
                    for diagnostic in final.get("diagnostic_history", [])
                    if diagnostic["category"] == category
                )
                for category in ("AFFINITY_NO_MATCH", "QUOTA_INSUFFICIENT")
            },
        },
    )
    write_json(
        out / "preemptions.json",
        {
            "seed": seed,
            "preemptions": final.get("preemption_history", []),
            "requeues": final.get("requeue_history", []),
        },
    )
    write_json(
        out / "local_vs_full.json",
        {
            "seed": seed,
            "events_checked": len(final.get("verification_history", [])),
            "all_identical": all(
                record["identical"]
                for record in final.get("verification_history", [])
            ),
            "verification_history": final.get("verification_history", []),
        },
    )

    reference = compute_reference(dataset, final)
    reference["snapshot_used"] = "final_snapshot.json"
    reference["snapshot_event_index"] = final.get("event_index")
    write_json(out / "reference_verification.json", reference)

    views = build_views(final)
    write_json(out / "views.json", views)

    _write_snapshot_index(out)

    before, after = _last_two_state_snapshots(out)
    if before is not None and after is not None:
        diff = diff_snapshots(before, after)
    else:
        diff = {
            "identical": True,
            "message": "fewer than two persisted state snapshots",
            "changed_jobs": [],
            "changed_nodes": [],
        }
    write_json(out / "snapshot_diff.json", diff)

    history = final.get("diagnostic_history", [])
    preemptions = final.get("preemption_history", [])
    overdeclared_jobs = estimates["overdeclared_jobs"]
    protected_candidates = [
        entry
        for record in preemptions
        for entry in record.get("protected_candidates", [])
        if entry.get("reason") == "group_guarantee_protected"
    ]
    protected_diagnostic_candidates = [
        entry
        for diagnostic in history
        for candidate in (diagnostic.get("preemption_attempt") or {}).get(
            "candidate_nodes", []
        )
        for entry in candidate.get("protected_candidates", [])
        if entry.get("reason") == "group_guarantee_protected"
    ]
    migrations = [
        migration
        for record in preemptions
        for migration in record.get("victim_migrations", [])
        if migration.get("migration_status") == "migrated"
    ]
    acceptance = {
        "overdeclared_branch": bool(overdeclared_jobs),
        "overdeclared_job_ids": overdeclared_jobs,
        "affinity_diagnostic_branch": any(
            diagnostic["category"] == "AFFINITY_NO_MATCH"
            for diagnostic in history
        ),
        "quota_diagnostic_branch": any(
            diagnostic["category"] == "QUOTA_INSUFFICIENT"
            for diagnostic in history
        ),
        "high_priority_preemption_branch": any(
            int(record.get("incoming_priority", 0)) >= 4
            or int(jobs[record["incoming_job_id"]]["priority"]) >= 4
            for record in preemptions
        ),
        "preemption_migration_branch": bool(migrations),
        "group_guarantee_protected_branch": bool(
            protected_candidates or protected_diagnostic_candidates
        ),
        "group_guarantee_protected_candidates": (
            protected_candidates + protected_diagnostic_candidates
        )[:8],
        "local_vs_full_placement_identical": all(
            record["identical"]
            for record in final.get("verification_history", [])
        ),
        "reference_scorer_ranking_identical": reference["identical"],
    }
    manifest = {
        "seed": seed,
        "dataset_hash": dataset["dataset_hash"],
        "events_total": len(dataset["events"]),
        "events_processed": int(final["event_index"]) + 1,
        "last_logical_time": final["logical_time"],
        "run_status": (
            "complete"
            if int(final["event_index"]) + 1 >= len(dataset["events"])
            else "partial"
        ),
        "resumed_from": resumed_from,
        "outputs": {
            "dataset": "dataset.json",
            "estimates": "estimates.json",
            "scores": "scheduling_scores.json",
            "placements": "placements.json",
            "diagnostics": "diagnostics.json",
            "preemptions": "preemptions.json",
            "local_vs_full": "local_vs_full.json",
            "reference": "reference_verification.json",
            "views": "views.json",
            "snapshot_diff": "snapshot_diff.json",
            "latest_snapshot": "latest_snapshot.json",
            "snapshots_dir": "snapshots",
            "snapshot_index": "snapshots/index.json",
        },
        "acceptance": acceptance,
        "final_status_counts": {
            status: sum(1 for job in jobs.values() if job["status"] == status)
            for status in ("not_submitted", "pending", "running", "completed")
        },
        "open_diagnostics": len(final.get("open_diagnostics", {})),
        "preemption_count": len(preemptions),
        "migration_count": len(migrations),
        "snapshot_checksum": final.get("snapshot_checksum"),
        "artifact_checksum": stable_hash(
            {
                "seed": seed,
                "dataset_hash": dataset["dataset_hash"],
                "events_processed": int(final["event_index"]) + 1,
            }
        ),
    }
    write_json(out / "run_manifest.json", manifest)
    return manifest
