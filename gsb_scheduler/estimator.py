from __future__ import annotations

import math
from typing import Any

from .util import ceil_int, ceil_to_mb, round_half_up


CPU_PRIOR_FRACTION = 0.62
MEMORY_PRIOR_FRACTION = 0.58
OBSERVATION_WEIGHT = 0.85
CPU_STD_MULTIPLIER = 1.28
MEMORY_LOWER_PERCENTILE = 0.50
MEMORY_HIGH_PERCENTILE = 0.95
RECOMMENDATION_UPPER_FACTOR = 1.35
RECOMMENDATION_SAFETY_FACTOR = 1.15


def _weighted_stats(values: list[float]) -> tuple[float, float, int]:
    if not values:
        return 0.0, 0.0, 0
    weights = [index + 1 for index in range(len(values))]
    total_weight = float(sum(weights))
    mean = sum(weight * value for weight, value in zip(weights, values)) / total_weight
    variance = (
        sum(weight * (value - mean) ** 2 for weight, value in zip(weights, values))
        / total_weight
    )
    return mean, math.sqrt(max(0.0, variance)), len(values)


def _nearest_rank(values: list[float], percentile: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, int(math.ceil(percentile * len(ordered))))
    return ordered[min(len(ordered) - 1, rank - 1)]


def estimate_job(job: dict[str, Any]) -> dict[str, Any]:
    """Estimate demand using one fixed, independently replayable formula.

    CPU uses a recency-weighted mean (oldest weight 1, newest weight N),
    blended 85/15 with a declaration-based prior.  Memory uses the weighted
    mean for the centre and observed percentiles for the interval.
    """

    history = list(job.get("history") or [])
    declared_cpu = float(job["declared_cpu"])
    declared_mem = float(job["declared_mem_mb"])
    cpu_values = [float(record["cpu_used"]) for record in history]
    mem_values = [float(record["mem_used_mb"]) for record in history]

    if history:
        cpu_observed, cpu_std, sample_count = _weighted_stats(cpu_values)
        cpu_prior = declared_cpu * CPU_PRIOR_FRACTION
        cpu_estimate = OBSERVATION_WEIGHT * cpu_observed + (1 - OBSERVATION_WEIGHT) * cpu_prior
        cpu_half_width = max(1.0, CPU_STD_MULTIPLIER * cpu_std)
        cpu_lower = max(0.0, cpu_estimate - cpu_half_width)
        cpu_upper = cpu_estimate + cpu_half_width

        mem_observed = _nearest_rank(mem_values, MEMORY_HIGH_PERCENTILE)
        mem_prior = declared_mem * MEMORY_PRIOR_FRACTION
        mem_estimate = OBSERVATION_WEIGHT * mem_observed + (1 - OBSERVATION_WEIGHT) * mem_prior
        mem_lower = min(mem_estimate, _nearest_rank(mem_values, MEMORY_LOWER_PERCENTILE))
        mem_upper = max(mem_estimate, max(mem_values))
        confidence_basis = "history_recency_weighted_mean_and_percentiles"
    else:
        sample_count = 0
        cpu_estimate = declared_cpu * CPU_PRIOR_FRACTION
        mem_estimate = declared_mem * MEMORY_PRIOR_FRACTION
        cpu_std = max(1.0, cpu_estimate * 0.30)
        cpu_lower = max(0.0, cpu_estimate * 0.70)
        cpu_upper = cpu_estimate * 1.30
        mem_lower = mem_estimate * 0.65
        mem_upper = mem_estimate * 1.35
        confidence_basis = "declaration_prior_only"

    cpu_estimate = round_half_up(cpu_estimate, 2)
    cpu_lower = round_half_up(cpu_lower, 2)
    cpu_upper = round_half_up(cpu_upper, 2)
    mem_estimate = round_half_up(mem_estimate, 2)
    mem_lower = round_half_up(mem_lower, 2)
    mem_upper = round_half_up(mem_upper, 2)

    scheduled_cpu = max(1, ceil_int(cpu_estimate))
    scheduled_mem = max(256, ceil_to_mb(mem_estimate))

    cpu_overdeclared = declared_cpu >= max(cpu_upper * RECOMMENDATION_UPPER_FACTOR, cpu_estimate * 1.5)
    mem_overdeclared = declared_mem >= max(mem_upper * RECOMMENDATION_UPPER_FACTOR, mem_estimate * 1.5)
    recommendation: dict[str, Any] | None = None
    if history and (cpu_overdeclared or mem_overdeclared):
        suggested_cpu = min(declared_cpu, max(1.0, ceil_int(cpu_upper * RECOMMENDATION_SAFETY_FACTOR)))
        suggested_mem = min(
            declared_mem,
            float(max(256, ceil_to_mb(mem_upper * RECOMMENDATION_SAFETY_FACTOR))),
        )
        reasons: list[str] = []
        if cpu_overdeclared:
            reasons.append("declared_cpu_exceeds_estimated_upper_bound")
        if mem_overdeclared:
            reasons.append("declared_mem_exceeds_estimated_upper_bound")
        recommendation = {
            "action": "reduce_declaration",
            "reasons": reasons,
            "declared_cpu": int(declared_cpu),
            "suggested_cpu": int(suggested_cpu),
            "declared_mem_mb": int(declared_mem),
            "suggested_mem_mb": int(suggested_mem),
            "rule": (
                "declare_cpu >= max(cpu_upper*1.35, cpu_estimate*1.5) OR "
                "declare_mem >= max(mem_upper*1.35, mem_estimate*1.5); "
                "suggest max(ceil(upper*1.15), 1) for CPU and 256MB-ceiling for memory"
            ),
        }

    return {
        "job_id": job["job_id"],
        "sample_count": sample_count,
        "cpu": {
            "estimate": cpu_estimate,
            "lower": cpu_lower,
            "upper": cpu_upper,
            "standard_deviation": round_half_up(cpu_std, 3),
            "declared": int(declared_cpu),
            "overdeclared": bool(cpu_overdeclared),
        },
        "memory_mb": {
            "estimate": mem_estimate,
            "lower": mem_lower,
            "upper": mem_upper,
            "declared": int(declared_mem),
            "overdeclared": bool(mem_overdeclared),
        },
        "scheduled_demand": {
            "cpu": scheduled_cpu,
            "mem_mb": scheduled_mem,
        },
        "confidence": 0.80 if history else 0.50,
        "confidence_basis": confidence_basis,
        "recommendation": recommendation,
        "formula": {
            "cpu": "0.85*recency_weighted_mean(cpu_used) + 0.15*0.62*declared_cpu",
            "cpu_interval": "estimate +/- max(1.0, 1.28*weighted_population_std)",
            "memory": "0.85*p95(mem_used_mb) + 0.15*0.58*declared_mem_mb",
            "memory_interval": "[min(estimate,p50(mem)), max(estimate,p100(mem))]",
            "fallback_without_history": "cpu=0.62*declared; mem=0.58*declared; wider interval",
        },
    }
