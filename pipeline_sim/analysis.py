"""End-to-end combination analysis and recommendation ranking."""

from __future__ import annotations

from typing import Any

from .errors import issue
from .memory import account_memory
from .metrics import compute_metrics
from .model import validate_plan
from .scheduler import build_schedule
from .training import account_training


def analyze_combination(
    project: dict[str, Any],
    plan: dict[str, Any],
    microbatch_count: int,
    include_details: bool = True,
) -> dict[str, Any]:
    """Analyze one stage-plan and micro-batch combination."""

    plan_issues = validate_plan(project, plan)
    if plan_issues:
        result = {
            "plan_id": plan.get("id"),
            "micro_batch_count": microbatch_count,
            "feasible": False,
            "reasons": plan_issues,
            "memory": None,
            "schedule": None,
            "metrics": None,
            "training": None,
        }
        result["summary"] = summarize_analysis(result, plan)
        return result

    memory = account_memory(project, plan, microbatch_count)
    schedule = build_schedule(project, plan, microbatch_count)
    metrics = compute_metrics(schedule)
    training = account_training(project, schedule)

    reasons = list(memory["issues"])
    if not schedule["verification"]["ok"]:
        reasons.append(
            issue(
                "SCHEDULE_VERIFICATION_FAILED",
                "The generated schedule violates one or more dependencies.",
                errors=schedule["verification"]["errors"],
            )
        )
    if not metrics["ok"]:
        reasons.append(
            issue(
                "METRICS_VERIFICATION_FAILED",
                "Timeline metrics could not be reconciled with the schedule.",
                checks=metrics["checks"],
            )
        )
    if not training["ok"]:
        reasons.append(
            issue(
                "TRAINING_VERIFICATION_FAILED",
                "Training-round accumulation is inconsistent with the single-round schedule.",
                checks=training["checks"],
            )
        )
    feasible = memory["feasible"] and not any(
        reason["code"].endswith("VERIFICATION_FAILED") for reason in reasons
    )

    result = {
        "plan_id": plan["id"],
        "micro_batch_count": microbatch_count,
        "feasible": feasible,
        "reasons": reasons,
        "memory": memory,
        "schedule": schedule if include_details else _schedule_summary(schedule),
        "metrics": metrics,
        "training": training,
    }
    result["summary"] = summarize_analysis(result, plan)
    return result


def _schedule_summary(schedule: dict[str, Any]) -> dict[str, Any]:
    return {
        "plan_id": schedule["plan_id"],
        "micro_batch_count": schedule["micro_batch_count"],
        "total_duration_units": schedule["total_duration_units"],
        "scheduled_task_count": schedule["scheduled_task_count"],
        "stage_durations": schedule["stage_durations"],
        "verification": schedule["verification"],
    }


def summarize_analysis(
    analysis: dict[str, Any], plan: dict[str, Any]
) -> dict[str, Any]:
    """Create the compact row used by comparison tables."""

    memory = analysis.get("memory")
    schedule = analysis.get("schedule") or {}
    metrics = analysis.get("metrics")
    training = analysis.get("training")
    return {
        "plan_id": analysis.get("plan_id"),
        "stage_count": plan.get("stage_count"),
        "layer_ranges": plan.get("layer_ranges"),
        "node_ids": plan.get("node_ids"),
        "micro_batch_count": analysis.get("micro_batch_count"),
        "feasible": analysis.get("feasible", False),
        "reasons": analysis.get("reasons", []),
        "peak_stage_bytes": memory["peak_stage_bytes"] if memory else None,
        "overflow_stage_ids": (
            [item["stage_id"] for item in memory["issues"] if item["code"] == "MEMORY_OVERFLOW"]
            if memory
            else []
        ),
        "total_duration_units": schedule.get("total_duration_units"),
        "bubble_rate": metrics["bubble_rate"] if metrics else None,
        "bubble_units": metrics["bubble_units"] if metrics else None,
        "capacity_units": metrics["capacity_units"] if metrics else None,
        "all_stage_idle_rate": metrics["all_stage_idle_rate"] if metrics else None,
        "stage_utilizations": (
            [
                {
                    "stage_id": stage["stage_id"],
                    "utilization": stage["utilization"],
                }
                for stage in metrics["stage_metrics"]
            ]
            if metrics
            else []
        ),
        "throughput_samples_per_second": (
            training["throughput_samples_per_second"] if training else None
        ),
        "total_training_time_units": training["total_time_units"] if training else None,
    }


def compare_combinations(
    project: dict[str, Any],
    plans: list[dict[str, Any]],
    microbatch_counts: list[int],
) -> dict[str, Any]:
    """Evaluate all combinations and rank only the feasible ones."""

    analyses: list[dict[str, Any]] = []
    summaries: list[dict[str, Any]] = []
    for plan in plans:
        for microbatch_count in microbatch_counts:
            analysis = analyze_combination(
                project, plan, microbatch_count, include_details=False
            )
            analyses.append(analysis)
            summaries.append(analysis["summary"])

    feasible = [summary for summary in summaries if summary["feasible"]]
    infeasible = [summary for summary in summaries if not summary["feasible"]]
    feasible.sort(
        key=lambda item: (
            item["bubble_rate"],
            -item["throughput_samples_per_second"],
            item["total_duration_units"],
            item["plan_id"],
            item["micro_batch_count"],
        )
    )
    infeasible.sort(
        key=lambda item: (
            item["plan_id"],
            item["micro_batch_count"],
        )
    )
    ranked_feasible: list[dict[str, Any]] = []
    for rank, item in enumerate(feasible, start=1):
        ranked = dict(item)
        ranked["rank"] = rank
        ranked_feasible.append(ranked)

    recommended = ranked_feasible[0] if ranked_feasible else None
    return {
        "plan_count": len(plans),
        "micro_batch_counts": list(microbatch_counts),
        "combination_count": len(summaries),
        "feasible_count": len(feasible),
        "infeasible_count": len(infeasible),
        "ranking_order": (
            "feasible combinations by bubble_rate ascending, then "
            "throughput_samples_per_second descending"
        ),
        "ranked_feasible": ranked_feasible,
        "infeasible": infeasible,
        "recommended": recommended,
        "analyses": analyses,
    }


def recommend_combination(
    project: dict[str, Any],
    plans: list[dict[str, Any]],
    microbatch_counts: list[int],
) -> dict[str, Any]:
    comparison = compare_combinations(project, plans, microbatch_counts)
    return {
        "plan_count": comparison["plan_count"],
        "micro_batch_counts": comparison["micro_batch_counts"],
        "combination_count": comparison["combination_count"],
        "feasible_count": comparison["feasible_count"],
        "infeasible_count": comparison["infeasible_count"],
        "ranking_order": comparison["ranking_order"],
        "recommended": comparison["recommended"],
        "runner_up": (
            comparison["ranked_feasible"][1]
            if len(comparison["ranked_feasible"]) > 1
            else None
        ),
    }
