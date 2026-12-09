from __future__ import annotations

from typing import Any

from . import (
    MEMORY_RATIO_BASE,
    MEMORY_RATIO_HARD_MAX,
    MEMORY_TRADE_ALLOWANCE,
    MEMORY_TRADE_SPEED_STEP,
    SCALED_MEMORY_GROWTH_MAX,
    SCALED_TIME_GROWTH_MAX,
    SPEEDUP_MIN,
)


def memory_allowance_for_speedup(speedup: float) -> float:
    if speedup < SPEEDUP_MIN:
        return MEMORY_RATIO_BASE
    extra_steps = (speedup - SPEEDUP_MIN) / MEMORY_TRADE_SPEED_STEP
    return min(
        MEMORY_RATIO_HARD_MAX,
        MEMORY_RATIO_BASE + extra_steps * MEMORY_TRADE_ALLOWANCE,
    )


def evaluate_performance(baseline_metrics: dict[str, Any], shard_metrics: dict[str, Any]) -> dict[str, Any]:
    baseline_first_wall = float(baseline_metrics["wall_seconds"])
    baseline_wall = float(
        baseline_metrics.get("benchmark_wall_seconds") or baseline_first_wall
    )
    shard_wall = float(shard_metrics["wall_seconds"])
    speedup = baseline_wall / shard_wall if shard_wall > 0 else 0.0

    baseline_pss = float(baseline_metrics.get("peak_pss_bytes") or baseline_metrics["peak_rss_bytes"])
    shard_memory = shard_metrics.get("memory", {})
    shard_pss = float(shard_memory.get("tree_pss_peak_bytes", shard_memory.get("tree_rss_peak_bytes", 0)))
    memory_ratio_pss = shard_pss / baseline_pss if baseline_pss > 0 else float("inf")

    baseline_rss = float(baseline_metrics["peak_rss_bytes"])
    shard_process_rss = float(
        shard_memory.get("max_process_peak_rss_bytes", shard_memory.get("worker_peak_rss_bytes", 0))
    )
    process_memory_ratio = shard_process_rss / baseline_rss if baseline_rss > 0 else float("inf")

    allowed_memory_ratio = memory_allowance_for_speedup(speedup)
    speed_pass = speedup >= SPEEDUP_MIN
    memory_pass = (
        memory_ratio_pss <= MEMORY_RATIO_HARD_MAX + 1e-9
        and memory_ratio_pss <= allowed_memory_ratio + 1e-9
        and process_memory_ratio <= MEMORY_RATIO_HARD_MAX + 1e-9
    )
    return {
        "baseline_wall_seconds": baseline_wall,
        "baseline_first_wall_seconds": baseline_first_wall,
        "baseline_timing_repeats": int(baseline_metrics.get("timing_repeats", 1)),
        "shard_repeat_count": len(shard_metrics.get("repeat_wall_seconds", [shard_wall])),
        "shard_wall_seconds": shard_wall,
        "speedup": speedup,
        "speedup_required": SPEEDUP_MIN,
        "speed_pass": speed_pass,
        "baseline_peak_pss_bytes": baseline_pss,
        "shard_tree_pss_peak_bytes": shard_pss,
        "memory_ratio_pss": memory_ratio_pss,
        "baseline_peak_rss_bytes": baseline_rss,
        "shard_max_process_peak_rss_bytes": shard_process_rss,
        "process_memory_ratio": process_memory_ratio,
        "memory_ratio_hard_max": MEMORY_RATIO_HARD_MAX,
        "memory_allowed_by_tradeoff": allowed_memory_ratio,
        "memory_pass": memory_pass,
        "pass": speed_pass and memory_pass,
        "tradeoff_formula": "R_allowed=min(2.6, 2.0+0.2*max(0,S-2.5)/0.5)",
    }


def evaluate_scaling(base_shard_metrics: dict[str, Any], scaled_shard_metrics: dict[str, Any]) -> dict[str, Any]:
    base_wall = float(base_shard_metrics["wall_seconds"])
    scaled_wall = float(scaled_shard_metrics["wall_seconds"])
    time_growth = scaled_wall / base_wall if base_wall > 0 else float("inf")

    base_memory = base_shard_metrics.get("memory", {})
    scaled_memory = scaled_shard_metrics.get("memory", {})
    base_mem = float(base_memory.get("tree_pss_peak_bytes", base_memory.get("tree_rss_peak_bytes", 1)))
    scaled_mem = float(scaled_memory.get("tree_pss_peak_bytes", scaled_memory.get("tree_rss_peak_bytes", 1)))
    memory_growth = scaled_mem / base_mem if base_mem > 0 else float("inf")

    time_pass = time_growth <= SCALED_TIME_GROWTH_MAX + 1e-9
    memory_pass = memory_growth <= SCALED_MEMORY_GROWTH_MAX + 1e-9
    return {
        "base_wall_seconds": base_wall,
        "scaled_wall_seconds": scaled_wall,
        "time_growth": time_growth,
        "time_growth_max": SCALED_TIME_GROWTH_MAX,
        "time_pass": time_pass,
        "base_tree_pss_peak_bytes": base_mem,
        "scaled_tree_pss_peak_bytes": scaled_mem,
        "memory_growth": memory_growth,
        "memory_growth_max": SCALED_MEMORY_GROWTH_MAX,
        "memory_pass": memory_pass,
        "pass": time_pass and memory_pass,
    }
