"""Repeatable performance measurements and logical memory accounting."""

from __future__ import annotations

import gc
import statistics
import time
from typing import Any, Callable

from .fused import FusedResult, UnfusedResult


def measure_runs(
    function: Callable[[], Any],
    *,
    warmup_runs: int,
    repeat_runs: int,
) -> dict[str, Any]:
    if warmup_runs < 0:
        raise ValueError("warmup_runs must be non-negative")
    if repeat_runs <= 0:
        raise ValueError("repeat_runs must be positive")

    for _ in range(warmup_runs):
        function()

    samples: list[int] = []
    gc.collect()
    gc_was_enabled = gc.isenabled()
    gc.disable()
    try:
        for _ in range(repeat_runs):
            start = time.perf_counter_ns()
            function()
            samples.append(time.perf_counter_ns() - start)
    finally:
        if gc_was_enabled:
            gc.enable()

    return {
        "warmup_runs": int(warmup_runs),
        "repeat_runs": int(repeat_runs),
        "samples_ns": samples,
        "min_ns": int(min(samples)),
        "median_ns": int(statistics.median(samples)),
        "mean_ns": int(round(statistics.fmean(samples))),
        "max_ns": int(max(samples)),
    }


def memory_comparison(fused: FusedResult, unfused: UnfusedResult) -> dict[str, Any]:
    fused_memory = {
        "input_read_bytes": fused.input_read_bytes,
        "normalized_write_bytes": fused.intermediate_write_bytes,
        "normalized_read_bytes": fused.intermediate_read_bytes,
        "output_write_bytes": fused.output_write_bytes,
        "total_bytes": fused.total_transfer_bytes,
    }
    unfused_memory = {
        "input_read_bytes": unfused.input_read_bytes,
        "normalized_write_bytes": unfused.intermediate_write_bytes,
        "normalized_read_bytes": unfused.intermediate_read_bytes,
        "output_write_bytes": unfused.output_write_bytes,
        "total_bytes": unfused.total_transfer_bytes,
    }
    saved = unfused_memory["total_bytes"] - fused_memory["total_bytes"]
    baseline = unfused_memory["total_bytes"]
    return {
        "element_bytes": fused.config.element_bytes,
        "element_count": int(fused.output.size),
        "fused": fused_memory,
        "unfused": unfused_memory,
        "saved_bytes": int(saved),
        "saved_percent": (float(saved) / baseline * 100.0) if baseline else 0.0,
        "normalized_intermediate_avoided_bytes": int(
            fused.intermediate_write_bytes
            + fused.intermediate_read_bytes
            + unfused.intermediate_write_bytes
            + unfused.intermediate_read_bytes
        ),
        "accounting_note": (
            "Only intermediate-tensor traffic is counted. Both schemes share one "
            "statistics read; the unfused baseline additionally writes and reads "
            "the normalized low-precision buffer."
        ),
    }


def aggregate_memory(layer_memories: list[dict[str, Any]]) -> dict[str, Any]:
    categories = (
        "input_read_bytes",
        "normalized_write_bytes",
        "normalized_read_bytes",
        "output_write_bytes",
        "total_bytes",
    )
    fused = {name: sum(item["fused"][name] for item in layer_memories) for name in categories}
    unfused = {
        name: sum(item["unfused"][name] for item in layer_memories) for name in categories
    }
    saved = unfused["total_bytes"] - fused["total_bytes"]
    return {
        "fused": fused,
        "unfused": unfused,
        "saved_bytes": int(saved),
        "saved_percent": (float(saved) / unfused["total_bytes"] * 100.0)
        if unfused["total_bytes"]
        else 0.0,
        "fused_lt_unfused": fused["total_bytes"] < unfused["total_bytes"],
        "normalized_intermediate_avoided_bytes": int(
            sum(item["normalized_intermediate_avoided_bytes"] for item in layer_memories)
        ),
    }
