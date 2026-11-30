"""Wall-clock benchmark kept separate from the reproducible execution report."""

from __future__ import annotations

import math
import statistics
import time
from typing import Sequence

import numpy as np

from .errors import OperatorError
from .inputs import InputStep, RunConfig
from .pipeline import run_kernel
from .quantization import quantize_logits


def _effective_values(config: RunConfig, steps: Sequence[InputStep]) -> list[np.ndarray]:
    values: list[np.ndarray] = []
    for step_index, step in enumerate(steps):
        if config.precision == "fp32":
            step_values = np.asarray(step.values, dtype=np.float64)
        else:
            step_values = quantize_logits(step.values, config.precision)
            nonfinite = np.flatnonzero(~np.isfinite(step_values))
            if nonfinite.size:
                position = int(nonfinite[0])
                raise OperatorError(
                    "E_QUANTIZED_NON_FINITE",
                    f"{config.precision} quantization produced a non-finite logit",
                    f"data.steps[{step_index}].logits[{position}]",
                    precision=config.precision,
                )
        values.append(step_values)
    return values


def benchmark_runtime(
    config: RunConfig,
    steps: Sequence[InputStep],
    repeats: int = 3,
) -> dict[str, object]:
    if repeats <= 0:
        raise ValueError("repeats must be positive")
    effective = _effective_values(config, steps)
    measurements: list[dict[str, object]] = []
    primary_topk: list[tuple[list[int], list[float]]] | None = None
    primary_sampling: list[tuple[list[int], int]] | None = None
    for block_size in config.block_sizes:
        warmup = run_kernel(
            effective[0],
            config.k,
            config.p,
            block_size,
            config.seed,
            steps[0].step_id,
        )
        if primary_topk is None:
            primary_topk = []
            primary_sampling = []
            for step_index, step in enumerate(steps):
                result = (
                    warmup
                    if step_index == 0
                    else run_kernel(
                        effective[step_index],
                        config.k,
                        config.p,
                        block_size,
                        config.seed,
                        step.step_id,
                    )
                )
                primary_topk.append(
                    (list(result.topk.indices), list(result.topk.values))
                )
                primary_sampling.append(
                    (list(result.nucleus.tokens), result.nucleus.sample_token)
                )
        elapsed_ms: list[float] = []
        comparison_total = 0
        topk_consistent = True
        sampling_consistent = True
        for _ in range(repeats):
            started = time.perf_counter_ns()
            last_run_comparisons = 0
            for step_index, step in enumerate(steps):
                result = run_kernel(
                    effective[step_index],
                    config.k,
                    config.p,
                    block_size,
                    config.seed,
                    step.step_id,
                )
                last_run_comparisons += result.topk.total_comparisons
                assert primary_topk is not None
                assert primary_sampling is not None
                topk_consistent = topk_consistent and (
                    (list(result.topk.indices), list(result.topk.values))
                    == primary_topk[step_index]
                )
                sampling_consistent = sampling_consistent and (
                    (list(result.nucleus.tokens), result.nucleus.sample_token)
                    == primary_sampling[step_index]
                )
            elapsed_ms.append((time.perf_counter_ns() - started) / 1_000_000.0)
            comparison_total = last_run_comparisons
        measurements.append(
            {
                "block_size": block_size,
                "chunk_count": math.ceil(len(steps[0].values) / block_size),
                "repeats": repeats,
                "elapsed_ms": elapsed_ms,
                "min_ms": min(elapsed_ms),
                "median_ms": statistics.median(elapsed_ms),
                "mean_ms": statistics.fmean(elapsed_ms),
                "total_comparisons_last_run": comparison_total,
                "topk_consistent_with_primary": topk_consistent,
                "sampling_consistent_with_primary": sampling_consistent,
                "all_checks_passed": topk_consistent and sampling_consistent,
            }
        )
    return {
        "schema_version": "1.0",
        "kind": "runtime_benchmark",
        "note": "Wall-clock measurements are volatile and are not part of the reproducible report.",
        "config": {
            "k": config.k,
            "p": config.p,
            "seed": config.seed,
            "precision": config.precision,
            "block_sizes": list(config.block_sizes),
        },
        "measurements": measurements,
    }
