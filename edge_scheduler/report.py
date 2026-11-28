"""Deterministic report construction and baseline comparison."""

from __future__ import annotations

from typing import Any

import numpy as np

from .engine import Engine
from .scenario import horizon_scenario_summary
from .scoring import COMPONENT_NAMES, SCORING_FORMULA, WEIGHTS


def _percentile(values: list[float], percentile: float) -> float | None:
    if not values:
        return None
    return round(float(np.percentile(np.asarray(values, dtype=float), percentile)), 6)


def _completion_distribution(
    engine: Engine,
    finishes: dict[str, float | None],
) -> dict[str, Any]:
    values = [float(value) for value in finishes.values() if value is not None]
    completed_ids = [job_id for job_id, value in finishes.items() if value is not None]
    incomplete_ids = [job_id for job_id, value in finishes.items() if value is None]
    late_jobs: list[str] = []
    overruns: list[float] = []
    slow_node_late_shards: dict[str, int] = {}
    for job_id in completed_ids:
        job = engine.jobs[job_id]
        finish = float(finishes[job_id])
        if finish > float(job["spec"]["deadline"]) + 1e-9:
            late_jobs.append(job_id)
            overruns.append(finish - float(job["spec"]["deadline"]))
        for shard in job["shards"]:
            if (
                shard.get("done_tick") is not None
                and float(shard["done_tick"]) > float(job["spec"]["deadline"]) + 1e-9
            ):
                node_id = shard["node_id"]
                slow_node_late_shards[node_id] = (
                    slow_node_late_shards.get(node_id, 0) + 1
                )
    median = _percentile(values, 50)
    p95 = _percentile(values, 95)
    tail_length = (
        round(max(0.0, max(values) - median), 6)
        if values and median is not None
        else 0.0
    )
    return {
        "definition": (
            "tail_length_ticks = max(completion) - median(completion); "
            "late jobs are completed jobs finishing after their deadline"
        ),
        "total_jobs": len(finishes),
        "completed_jobs": len(values),
        "incomplete_jobs": len(incomplete_ids),
        "completed_job_ids": completed_ids,
        "incomplete_job_ids": incomplete_ids,
        "completion_times_sorted": sorted(round(value, 6) for value in values),
        "mean": (
            round(float(np.mean(np.asarray(values, dtype=float))), 6)
            if values
            else None
        ),
        "median": median,
        "p90": _percentile(values, 90),
        "p95": p95,
        "max": round(max(values), 6) if values else None,
        "tail_length_ticks": tail_length,
        "p95_tail_ticks": (
            round(max(0.0, p95 - median), 6)
            if p95 is not None and median is not None
            else 0.0
        ),
        "late_job_count": len(late_jobs),
        "late_job_ids": late_jobs,
        "max_overrun_ticks": round(max(overruns), 6) if overruns else 0.0,
        "slow_node_late_shard_counts": dict(sorted(slow_node_late_shards.items())),
    }


def _node_summary(engine: Engine) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for node_id in sorted(engine.nodes):
        node = engine.nodes[node_id]
        spec = node["spec"]
        records.append(
            {
                "node_id": node_id,
                "region": spec["region"],
                "joined": node["joined"],
                "online": node["online"],
                "failed": node.get("failed", False),
                "sensor_missing": bool(spec.get("sensor_missing", False)),
                "history_degraded": bool(spec.get("history_degraded", False)),
                "current_load": (
                    None
                    if node.get("current_load") is None
                    else round(float(node["current_load"]), 6)
                ),
                "load_window": [
                    round(float(item), 6) for item in node.get("load_window", [])[-5:]
                ],
                "current_latency_ms": round(
                    float(node.get("current_latency_ms", 0.0)), 6
                ),
                "total_cpu_slots": int(spec["cpu_slots"]),
                "reserved_cpu_slots": int(node.get("reserved_slots", 0)),
                "memory_mb": float(spec["memory_mb"]),
                "reserved_memory_mb": round(
                    float(node.get("reserved_memory_mb", 0.0)), 6
                ),
                "completed_shards": int(node.get("completed_shards", 0)),
            }
        )
    return records


def _job_records(engine: Engine) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    for job_id in sorted(engine.jobs):
        job = engine.jobs[job_id]
        spec = job["spec"]
        records.append(
            {
                "job_id": job_id,
                "kind": spec["kind"],
                "region": spec["region"],
                "arrival": spec["arrival"],
                "scan_rows": spec["scan_rows"],
                "deadline": spec["deadline"],
                "status": job["status"],
                "initial_estimated_finish": (
                    None
                    if job["initial_plan"] is None
                    else job["initial_plan"]["estimated_finish"]
                ),
                "final_finish": job["final_finish"],
                "latest_eta": job["latest_eta"],
                "reschedule_count": job["reschedule_count"],
                "shards": [
                    {
                        "shard_id": shard["id"],
                        "node_id": shard["node_id"],
                        "rows_total": shard["rows_total"],
                        "rows_done": round(float(shard["rows_done"]), 6),
                        "done_tick": shard["done_tick"],
                        "migrations": shard["migrations"],
                    }
                    for shard in job["shards"]
                ],
            }
        )
    return records


def _comparison(
    adaptive: Engine,
    baseline: Engine,
) -> dict[str, Any]:
    adaptive_finishes = adaptive.job_finishes()
    baseline_finishes = baseline.job_finishes()
    rows: list[dict[str, Any]] = []
    manual_review: list[dict[str, Any]] = []
    improvements: list[float] = []
    adaptive_better = 0
    baseline_better = 0
    ties = 0

    for job_id in sorted(adaptive.jobs):
        spec = adaptive.jobs[job_id]["spec"]
        adaptive_finish = adaptive_finishes.get(job_id)
        baseline_finish = baseline_finishes.get(job_id)
        improvement = (
            round(float(baseline_finish) - float(adaptive_finish), 6)
            if adaptive_finish is not None and baseline_finish is not None
            else None
        )
        if improvement is not None:
            improvements.append(improvement)
            if improvement > 0.25:
                adaptive_better += 1
            elif improvement < -0.25:
                baseline_better += 1
            else:
                ties += 1

        adaptive_met = (
            adaptive_finish is not None
            and float(adaptive_finish) <= float(spec["deadline"]) + 1e-9
        )
        baseline_met = (
            baseline_finish is not None
            and float(baseline_finish) <= float(spec["deadline"]) + 1e-9
        )
        reasons: list[str] = []
        if adaptive_finish is None and baseline_finish is not None:
            reasons.append("ADAPTIVE_NOT_COMPLETED_BUT_BASELINE_COMPLETED")
        elif baseline_met and not adaptive_met:
            reasons.append("ADAPTIVE_DEADLINE_REGRESSION")
        if (
            adaptive_finish is not None
            and baseline_finish is not None
            and float(adaptive_finish) > float(baseline_finish) + 0.25
        ):
            reasons.append("ADAPTIVE_SLOWER_THAN_BASELINE")
        if adaptive_finish is None and baseline_finish is None:
            reasons.append("BOTH_POLICIES_INCOMPLETE")
        rows.append(
            {
                "job_id": job_id,
                "deadline": spec["deadline"],
                "adaptive_finish": adaptive_finish,
                "baseline_finish": baseline_finish,
                "adaptive_deadline_met": adaptive_met,
                "baseline_deadline_met": baseline_met,
                "improvement_ticks": improvement,
                "adaptive_speedup_over_baseline": (
                    round(float(baseline_finish) / float(adaptive_finish), 6)
                    if adaptive_finish not in {None, 0.0}
                    and baseline_finish is not None
                    else None
                ),
                "needs_manual_review": bool(reasons),
                "review_reasons": reasons,
            }
        )
        if reasons:
            manual_review.append(
                {
                    "job_id": job_id,
                    "reasons": reasons,
                    "adaptive_finish": adaptive_finish,
                    "baseline_finish": baseline_finish,
                    "deadline": spec["deadline"],
                }
            )

    adaptive_metrics = _completion_distribution(adaptive, adaptive_finishes)
    baseline_metrics = _completion_distribution(baseline, baseline_finishes)
    average_improvement = (
        round(float(np.mean(np.asarray(improvements, dtype=float))), 6)
        if improvements
        else None
    )
    median_improvement = _percentile(improvements, 50) if improvements else None
    p95_improvement = _percentile(improvements, 95) if improvements else None
    tail_reduction = round(
        baseline_metrics["tail_length_ticks"] - adaptive_metrics["tail_length_ticks"],
        6,
    )
    adaptive_late = int(adaptive_metrics["late_job_count"]) + int(
        adaptive_metrics["incomplete_jobs"]
    )
    baseline_late = int(baseline_metrics["late_job_count"]) + int(
        baseline_metrics["incomplete_jobs"]
    )
    return {
        "per_job": rows,
        "summary": {
            "jobs_compared": len(rows),
            "adaptive_completed_jobs": adaptive_metrics["completed_jobs"],
            "baseline_completed_jobs": baseline_metrics["completed_jobs"],
            "adaptive_deadline_met_jobs": sum(
                1 for row in rows if row["adaptive_deadline_met"]
            ),
            "baseline_deadline_met_jobs": sum(
                1 for row in rows if row["baseline_deadline_met"]
            ),
            "adaptive_faster_jobs": adaptive_better,
            "baseline_faster_jobs": baseline_better,
            "within_tolerance_jobs": ties,
            "mean_improvement_ticks": average_improvement,
            "median_improvement_ticks": median_improvement,
            "p95_improvement_ticks": p95_improvement,
            "adaptive_tail_length_ticks": adaptive_metrics["tail_length_ticks"],
            "baseline_tail_length_ticks": baseline_metrics["tail_length_ticks"],
            "tail_length_reduction_ticks": tail_reduction,
            "adaptive_late_or_incomplete_jobs": adaptive_late,
            "baseline_late_or_incomplete_jobs": baseline_late,
            "manual_review_job_count": len(manual_review),
            "comparison_tolerance_ticks": 0.25,
        },
        "manual_review_jobs": manual_review,
        "adaptive_distribution": adaptive_metrics,
        "baseline_distribution": baseline_metrics,
    }


def build_report(
    adaptive: Engine,
    baseline: Engine,
    *,
    checkpoint_time: float | None = None,
) -> dict[str, Any]:
    """Build a complete, JSON-compatible, deterministic report."""

    initial_schedule = [
        {
            "job_id": job_id,
            **adaptive.jobs[job_id]["initial_plan"],
        }
        for job_id in sorted(adaptive.jobs)
        if adaptive.jobs[job_id]["initial_plan"] is not None
    ]
    baseline_schedule = [
        {
            "job_id": job_id,
            **baseline.jobs[job_id]["initial_plan"],
        }
        for job_id in sorted(baseline.jobs)
        if baseline.jobs[job_id]["initial_plan"] is not None
    ]

    initial_finishes = adaptive.initial_projection_finishes()
    final_finishes = adaptive.job_finishes()
    before = _completion_distribution(adaptive, initial_finishes)
    after = _completion_distribution(adaptive, final_finishes)
    comparison = _comparison(adaptive, baseline)

    return {
        "schema_version": "1.0",
        "scenario": {
            **horizon_scenario_summary(adaptive.scenario),
            "events": adaptive.scenario["events"],
        },
        "scheduling_policy": {
            "name": "adaptive_explainable_greedy",
            "score_formula": SCORING_FORMULA,
            "weights": {
                name: float(weight) for name, weight in zip(COMPONENT_NAMES, WEIGHTS)
            },
            "shard_estimation": {
                "target_rows_per_shard": adaptive.scenario["meta"][
                    "target_rows_per_shard"
                ],
                "deadline_utilization": 0.78,
                "max_shards_per_job": 8,
                "min_shard_memory_mb": 16.0,
            },
            "reschedule": {
                "progress_window_ticks": adaptive.window_ticks,
                "cooldown_ticks": 4,
                "trigger": "projected five-tick window completion > deadline",
                "scope": "late or unavailable shards only",
                "progress_reuse": "rows_done is retained; scanning is not repeated",
            },
        },
        "validation": {
            "valid_job_count": adaptive.validation["valid_job_count"],
            "invalid_job_count": adaptive.validation["invalid_job_count"],
            "valid_job_ids": sorted(adaptive.jobs),
            "unschedulable_jobs": adaptive.validation["unschedulable_jobs"],
        },
        "initial_schedule": initial_schedule,
        "runtime": {
            "adaptive": {
                "reschedule_events": adaptive.reschedule_events,
                "diagnostics": adaptive.diagnostics,
                "nodes": _node_summary(adaptive),
                "jobs": _job_records(adaptive),
                "shards": adaptive.shard_records(),
                "allocation_trace": adaptive.allocation_trace,
                "completion_distribution_before_reschedule_projection": before,
                "completion_distribution_after_actual": after,
                "before_after_tail_comparison": {
                    "tail_before_ticks": before["tail_length_ticks"],
                    "tail_after_ticks": after["tail_length_ticks"],
                    "tail_change_ticks": round(
                        after["tail_length_ticks"] - before["tail_length_ticks"], 6
                    ),
                    "late_before": before["late_job_count"],
                    "late_after": after["late_job_count"],
                },
            },
            "static_round_robin": {
                "initial_schedule": baseline_schedule,
                "diagnostics": baseline.diagnostics,
                "nodes": _node_summary(baseline),
                "jobs": _job_records(baseline),
                "shards": baseline.shard_records(),
                "allocation_trace": baseline.allocation_trace,
                "completion_distribution_actual": comparison["baseline_distribution"],
            },
        },
        "comparison": comparison,
        "persistence": {
            "state_format": "edge-scheduler-state-v1",
            "checkpoint_time": (
                adaptive.time if checkpoint_time is None else checkpoint_time
            ),
            "resume_supported": True,
        },
    }
