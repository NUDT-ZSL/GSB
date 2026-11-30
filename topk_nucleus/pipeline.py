"""End-to-end execution, reference comparison, and deterministic reporting."""

from __future__ import annotations

from dataclasses import dataclass
import math
import platform
from typing import Sequence

import numpy as np

from .core import NucleusResult, TopKResult, chunked_topk, nucleus_sample
from .errors import OperatorError
from .inputs import InputStep, RunConfig
from .quantization import quantize_logits
from .reference import ReferenceResult, reference_order, reference_run


@dataclass(frozen=True)
class KernelResult:
    topk: TopKResult
    nucleus: NucleusResult


def run_kernel(
    values: Sequence[float],
    k: int,
    p: float,
    block_size: int,
    seed: int,
    step_id: int,
) -> KernelResult:
    return KernelResult(
        topk=chunked_topk(values, k, block_size),
        nucleus=nucleus_sample(values, p, seed, step_id, block_size),
    )


def _close(left: float, right: float, tolerance: float) -> bool:
    return math.isclose(float(left), float(right), rel_tol=tolerance, abs_tol=tolerance)


def _indices_equal(left: Sequence[int], right: Sequence[int]) -> bool:
    return list(left) == list(right)


def _values_equal(
    left: Sequence[float], right: Sequence[float], tolerance: float
) -> bool:
    return len(left) == len(right) and all(
        _close(first, second, tolerance) for first, second in zip(left, right)
    )


def _numeric_differences(
    actual: Sequence[float],
    expected: Sequence[float],
    tolerance: float,
) -> list[dict[str, object]]:
    differences: list[dict[str, object]] = []
    for position in range(min(len(actual), len(expected))):
        if not _close(actual[position], expected[position], tolerance):
            differences.append(
                {
                    "position": position,
                    "actual": actual[position],
                    "expected": expected[position],
                    "absolute_error": abs(float(actual[position]) - float(expected[position])),
                }
            )
    if len(actual) != len(expected):
        differences.append(
            {
                "position": min(len(actual), len(expected)),
                "actual_length": len(actual),
                "expected_length": len(expected),
            }
        )
    return differences


def _compare_kernel_to_reference(
    kernel: KernelResult,
    reference: ReferenceResult,
    tolerance: float,
) -> tuple[dict[str, object], list[dict[str, object]]]:
    topk_indices_match = _indices_equal(kernel.topk.indices, reference.topk_indices)
    topk_values_match = _values_equal(
        kernel.topk.values, reference.topk_values, tolerance
    )
    candidate_tokens = kernel.nucleus.tokens
    reference_tokens = reference.candidate_tokens
    candidate_tokens_match = _indices_equal(candidate_tokens, reference_tokens)
    cutoff_match = kernel.nucleus.cutoff_rank == reference.cutoff_rank
    probability_match = _values_equal(
        kernel.nucleus.probabilities, reference.probabilities, tolerance
    )
    cumulative_match = _values_equal(
        kernel.nucleus.cumulative, reference.cumulative, tolerance
    )
    sample_match = kernel.nucleus.sample_token == reference.sample_token
    sum_within_tolerance = kernel.nucleus.probability_sum_error <= tolerance

    differences: list[dict[str, object]] = []
    if not topk_indices_match:
        changes = [
            {
                "rank": rank,
                "actual": actual,
                "reference": expected,
            }
            for rank, (actual, expected) in enumerate(
                zip(kernel.topk.indices, reference.topk_indices)
            )
            if actual != expected
        ]
        differences.append(
            {
                "field": "topk.indices",
                "actual": kernel.topk.indices,
                "reference": reference.topk_indices,
                "changed_ranks": changes,
            }
        )
    if not topk_values_match:
        differences.append(
            {
                "field": "topk.values",
                "mismatches": _numeric_differences(
                    kernel.topk.values, reference.topk_values, tolerance
                ),
            }
        )
    if not candidate_tokens_match:
        differences.append(
            {
                "field": "nucleus.candidate_tokens",
                "actual": candidate_tokens,
                "reference": reference_tokens,
            }
        )
    if not cutoff_match:
        differences.append(
            {
                "field": "nucleus.cutoff_rank",
                "actual": kernel.nucleus.cutoff_rank,
                "reference": reference.cutoff_rank,
            }
        )
    if not probability_match:
        differences.append(
            {
                "field": "nucleus.probabilities",
                "mismatches": _numeric_differences(
                    kernel.nucleus.probabilities,
                    reference.probabilities,
                    tolerance,
                ),
            }
        )
    if not cumulative_match:
        differences.append(
            {
                "field": "nucleus.cumulative",
                "mismatches": _numeric_differences(
                    kernel.nucleus.cumulative,
                    reference.cumulative,
                    tolerance,
                ),
            }
        )
    if not sample_match:
        differences.append(
            {
                "field": "sample_token",
                "actual": kernel.nucleus.sample_token,
                "reference": reference.sample_token,
                "uniform_draw": kernel.nucleus.uniform_draw,
            }
        )
    if not sum_within_tolerance:
        differences.append(
            {
                "field": "nucleus.probability_sum_error",
                "actual": kernel.nucleus.probability_sum_error,
                "tolerance": tolerance,
            }
        )

    summary = {
        "topk_indices_match": topk_indices_match,
        "topk_values_match": topk_values_match,
        "nucleus_candidate_tokens_match": candidate_tokens_match,
        "nucleus_cutoff_match": cutoff_match,
        "nucleus_probabilities_match": probability_match,
        "nucleus_cumulative_match": cumulative_match,
        "sample_token_match": sample_match,
        "probability_sum_within_tolerance": sum_within_tolerance,
        "passed": (
            topk_indices_match
            and topk_values_match
            and candidate_tokens_match
            and cutoff_match
            and probability_match
            and cumulative_match
            and sample_match
            and sum_within_tolerance
        ),
        "differences": differences,
    }
    return summary, differences


def _topk_boundary_info(values: Sequence[float], k: int) -> dict[str, object]:
    order = reference_order(values)
    threshold_rank = min(k, len(order)) - 1
    threshold_value = float(values[order[threshold_rank]])
    tied_count = sum(
        1 for token in order if float(values[token]) == threshold_value
    )
    return {
        "threshold_rank": threshold_rank,
        "threshold_value": threshold_value,
        "tied_at_boundary": tied_count > 1,
        "tied_candidate_count": tied_count,
    }


def _rank_changes(
    baseline: Sequence[int],
    quantized: Sequence[int],
) -> list[dict[str, object]]:
    changes: list[dict[str, object]] = []
    for rank in range(max(len(baseline), len(quantized))):
        before = baseline[rank] if rank < len(baseline) else None
        after = quantized[rank] if rank < len(quantized) else None
        if before != after:
            changes.append({"rank": rank, "baseline": before, "quantized": after})
    return changes


def _low_precision_report(
    original_values: Sequence[float],
    quantized_values: Sequence[float],
    config: RunConfig,
    block_size: int,
    step: InputStep,
    quantized_kernel: KernelResult,
    quantized_reference: ReferenceResult,
) -> dict[str, object]:
    baseline_kernel = run_kernel(
        original_values,
        config.k,
        config.p,
        block_size,
        config.seed,
        step.step_id,
    )
    quantized_summary, _ = _compare_kernel_to_reference(
        quantized_kernel, quantized_reference, config.tolerance
    )

    baseline_tokens = baseline_kernel.nucleus.tokens
    quantized_tokens = quantized_kernel.nucleus.tokens
    baseline_token_set = set(baseline_tokens)
    quantized_token_set = set(quantized_tokens)
    added_tokens = sorted(quantized_token_set - baseline_token_set)
    removed_tokens = sorted(baseline_token_set - quantized_token_set)
    changed_rank_positions = [
        rank
        for rank in range(max(len(baseline_tokens), len(quantized_tokens)))
        if (baseline_tokens[rank] if rank < len(baseline_tokens) else None)
        != (quantized_tokens[rank] if rank < len(quantized_tokens) else None)
    ]
    topk_rank_changes = _rank_changes(
        baseline_kernel.topk.indices, quantized_kernel.topk.indices
    )
    boundary_flips: list[dict[str, object]] = []
    if topk_rank_changes:
        boundary_flips.extend(
            [
                {
                    "boundary": "topk",
                    "rank": change["rank"],
                    "baseline_token": change["baseline"],
                    "quantized_token": change["quantized"],
                }
                for change in topk_rank_changes
            ]
        )
    if changed_rank_positions:
        boundary_flips.extend(
            [
                {
                    "boundary": "nucleus",
                    "rank": rank,
                    "baseline_token": (
                        baseline_tokens[rank] if rank < len(baseline_tokens) else None
                    ),
                    "quantized_token": (
                        quantized_tokens[rank] if rank < len(quantized_tokens) else None
                    ),
                }
                for rank in changed_rank_positions
            ]
        )

    deltas = [
        abs(float(after) - float(before))
        for before, after in zip(original_values, quantized_values)
    ]
    return {
        "format": config.precision,
        "max_abs_logit_delta": max(deltas),
        "mean_abs_logit_delta": math.fsum(deltas) / len(deltas),
        "baseline_topk": {
            "indices": baseline_kernel.topk.indices,
            "values": baseline_kernel.topk.values,
            "boundary": _topk_boundary_info(original_values, config.k),
        },
        "quantized_topk": {
            "indices": quantized_kernel.topk.indices,
            "values": quantized_kernel.topk.values,
            "boundary": _topk_boundary_info(quantized_values, config.k),
        },
        "topk_index_diff_count": len(topk_rank_changes),
        "topk_index_set_symmetric_difference_count": len(
            set(baseline_kernel.topk.indices) ^ set(quantized_kernel.topk.indices)
        ),
        "topk_rank_change_count": len(topk_rank_changes),
        "topk_rank_changes": topk_rank_changes,
        "baseline_sample_token": baseline_kernel.nucleus.sample_token,
        "quantized_sample_token": quantized_kernel.nucleus.sample_token,
        "sample_token_changed": (
            baseline_kernel.nucleus.sample_token
            != quantized_kernel.nucleus.sample_token
        ),
        "nucleus": {
            "baseline_cutoff_rank": baseline_kernel.nucleus.cutoff_rank,
            "quantized_cutoff_rank": quantized_kernel.nucleus.cutoff_rank,
            "cutoff_flipped": (
                baseline_kernel.nucleus.cutoff_rank
                != quantized_kernel.nucleus.cutoff_rank
            ),
            "candidate_set_changed": baseline_token_set != quantized_token_set,
            "added_tokens": added_tokens,
            "removed_tokens": removed_tokens,
            "changed_rank_positions": changed_rank_positions,
        },
        "boundary_flips": boundary_flips,
        "boundary_flip_count": len(boundary_flips),
        "quantized_reference_consistent": bool(quantized_summary["passed"]),
    }


def _step_report(
    step_index: int,
    step: InputStep,
    config: RunConfig,
    effective_values: Sequence[float],
    kernel: KernelResult,
    reference: ReferenceResult,
    quantized_values: Sequence[float] | None,
) -> dict[str, object]:
    comparison, differences = _compare_kernel_to_reference(
        kernel, reference, config.tolerance
    )
    accounting = kernel.topk.to_dict()
    accounting["block_size"] = config.block_sizes[0]
    accounting["chunk_count"] = len(kernel.topk.chunks)
    nucleus = kernel.nucleus.to_dict()
    nucleus.update(
        {
            "tolerance": config.tolerance,
            "tie_rule": "value_descending_then_index_ascending",
            "sum_within_tolerance": (
                kernel.nucleus.probability_sum_error <= config.tolerance
            ),
            "reference": {
                "candidate_tokens": reference.candidate_tokens,
                "cutoff_rank": reference.cutoff_rank,
                "probabilities": reference.probabilities,
                "cumulative": reference.cumulative,
                "candidate_probability_sum": reference.candidate_probability_sum,
                "probability_sum_error": reference.probability_sum_error,
                "sample_token": reference.sample_token,
            },
        }
    )
    topk = {
        "indices": kernel.topk.indices,
        "values": kernel.topk.values,
        "reference": {
            "indices": reference.topk_indices,
            "values": reference.topk_values,
        },
        "matches_reference": bool(
            comparison["topk_indices_match"] and comparison["topk_values_match"]
        ),
        "tie_rule": "value_descending_then_index_ascending",
    }
    low_precision = None
    if quantized_values is not None:
        low_precision = _low_precision_report(
            step.values,
            quantized_values,
            config,
            config.block_sizes[0],
            step,
            kernel,
            reference,
        )
    return {
        "step_index": step_index,
        "step_id": step.step_id,
        "vocab_size": step.vocab_size,
        "precision": config.precision,
        "effective_logits": list(effective_values),
        "topk": topk,
        "nucleus": nucleus,
        "chunk_accounting": accounting,
        "low_precision": low_precision,
        "comparison": comparison,
        "differences": differences,
        "passed": bool(comparison["passed"]),
    }


def _performance_report(
    config: RunConfig,
    steps: Sequence[InputStep],
    effective_values: Sequence[Sequence[float]],
    reference_results: Sequence[ReferenceResult],
    primary_kernels: Sequence[KernelResult],
) -> dict[str, object]:
    configs: list[dict[str, object]] = []
    all_consistent = True
    for block_size in config.block_sizes:
        per_step: list[dict[str, object]] = []
        total_local = 0
        total_merge = 0
        total_comparisons = 0
        topk_indices_by_step: list[list[int]] = []
        sample_tokens: list[int] = []
        topk_reference_ok = True
        topk_primary_ok = True
        sampling_primary_ok = True
        for step_index, step in enumerate(steps):
            kernel = run_kernel(
                effective_values[step_index],
                config.k,
                config.p,
                block_size,
                config.seed,
                step.step_id,
            )
            reference = reference_results[step_index]
            primary = primary_kernels[step_index]
            topk_reference_match = (
                kernel.topk.indices == reference.topk_indices
                and kernel.topk.values == reference.topk_values
            )
            topk_primary_match = (
                kernel.topk.indices == primary.topk.indices
                and kernel.topk.values == primary.topk.values
            )
            sampling_primary_match = (
                kernel.nucleus.tokens == primary.nucleus.tokens
                and kernel.nucleus.sample_token == primary.nucleus.sample_token
            )
            topk_reference_ok = topk_reference_ok and topk_reference_match
            topk_primary_ok = topk_primary_ok and topk_primary_match
            sampling_primary_ok = sampling_primary_ok and sampling_primary_match
            total_local += kernel.topk.local_comparisons
            total_merge += kernel.topk.merge_comparisons
            total_comparisons += kernel.topk.total_comparisons
            topk_indices_by_step.append(kernel.topk.indices)
            sample_tokens.append(kernel.nucleus.sample_token)
            per_step.append(
                {
                    "step_id": step.step_id,
                    "chunk_count": math.ceil(step.vocab_size / block_size),
                    "local_comparisons": kernel.topk.local_comparisons,
                    "merge_comparisons": kernel.topk.merge_comparisons,
                    "total_comparisons": kernel.topk.total_comparisons,
                    "sample_token": kernel.nucleus.sample_token,
                    "topk_matches_reference": topk_reference_match,
                    "topk_consistent_with_primary": topk_primary_match,
                    "sampling_consistent_with_primary": sampling_primary_match,
                }
            )
        passed = topk_reference_ok and topk_primary_ok and sampling_primary_ok
        all_consistent = all_consistent and passed
        configs.append(
            {
                "block_size": block_size,
                "chunk_counts": [
                    math.ceil(step.vocab_size / block_size) for step in steps
                ],
                "local_comparisons": total_local,
                "merge_comparisons": total_merge,
                "total_comparisons": total_comparisons,
                "topk_indices_by_step": topk_indices_by_step,
                "sample_tokens": sample_tokens,
                "topk_matches_reference": topk_reference_ok,
                "topk_consistent_with_primary": topk_primary_ok,
                "sampling_consistent_with_primary": sampling_primary_ok,
                "all_checks_passed": passed,
                "steps": per_step,
            }
        )
    return {
        "timing_mode": "reproducible",
        "runtime_measurements": "separate external benchmark file",
        "note": (
            "Wall-clock measurements are deliberately excluded so repeated runs "
            "produce byte-identical reports; use the companion benchmark file."
        ),
        "configs": configs,
        "all_configs_consistent": all_consistent,
    }


def execute(
    config: RunConfig,
    steps: Sequence[InputStep],
) -> dict[str, object]:
    """Execute every step, run the reference independently, and build a report."""

    effective_values: list[np.ndarray] = []
    quantized_values: list[np.ndarray | None] = []
    for step_index, step in enumerate(steps):
        if config.precision == "fp32":
            values = np.asarray(step.values, dtype=np.float64)
            quantized = None
        else:
            values = quantize_logits(step.values, config.precision)
            quantized = values
            nonfinite = np.flatnonzero(~np.isfinite(values))
            if nonfinite.size:
                position = int(nonfinite[0])
                raise OperatorError(
                    "E_QUANTIZED_NON_FINITE",
                    f"{config.precision} quantization produced a non-finite logit",
                    f"data.steps[{step_index}].logits[{position}]",
                    precision=config.precision,
                    value=float(step.values[position]),
                )
        effective_values.append(values)
        quantized_values.append(quantized)

    reference_results = [
        reference_run(
            values,
            config.k,
            config.p,
            config.seed,
            step.step_id,
        )
        for values, step in zip(effective_values, steps)
    ]
    primary_block_size = config.block_sizes[0]
    primary_kernels = [
        run_kernel(
            values,
            config.k,
            config.p,
            primary_block_size,
            config.seed,
            step.step_id,
        )
        for values, step in zip(effective_values, steps)
    ]

    step_reports = [
        _step_report(
            step_index,
            step,
            config,
            effective_values[step_index],
            primary_kernels[step_index],
            reference_results[step_index],
            quantized_values[step_index],
        )
        for step_index, step in enumerate(steps)
    ]
    performance = _performance_report(
        config,
        steps,
        effective_values,
        reference_results,
        primary_kernels,
    )

    reference_passed = all(bool(step["comparison"]["passed"]) for step in step_reports)
    probability_sums_passed = all(
        bool(step["comparison"]["probability_sum_within_tolerance"])
        for step in step_reports
    )
    low_precision_reference_passed = all(
        step["low_precision"] is None
        or bool(step["low_precision"]["quantized_reference_consistent"])
        for step in step_reports
    )
    all_passed = (
        reference_passed
        and probability_sums_passed
        and low_precision_reference_passed
        and bool(performance["all_configs_consistent"])
    )
    validation = {
        "tolerance": config.tolerance,
        "reference_comparison_passed": reference_passed,
        "probability_sums_passed": probability_sums_passed,
        "low_precision_reference_passed": low_precision_reference_passed,
        "block_size_consistency_passed": bool(
            performance["all_configs_consistent"]
        ),
        "passed": all_passed,
        "failed_steps": [
            step["step_id"] for step in step_reports if not bool(step["passed"])
        ],
        "failed_block_sizes": [
            item["block_size"]
            for item in performance["configs"]
            if not bool(item["all_checks_passed"])
        ],
        "differences": [
            {"step_id": step["step_id"], "differences": step["differences"]}
            for step in step_reports
            if step["differences"]
        ],
    }
    return {
        "schema_version": "1.0",
        "status": "ok" if all_passed else "validation_failed",
        "error_code": None if all_passed else "E_VALIDATION_FAILED",
        "kernel": {
            "name": "chunked_topk_nucleus",
            "version": "1.0.0",
            "tie_rule": "value_descending_then_index_ascending",
            "softmax": "global_max_shifted",
            "sampling": "inverse_cdf",
        },
        "environment": {
            "python": platform.python_version(),
            "numpy": np.__version__,
        },
        "config": {
            "k": config.k,
            "p": config.p,
            "block_sizes": list(config.block_sizes),
            "primary_block_size": config.block_sizes[0],
            "seed": config.seed,
            "precision": config.precision,
            "tolerance": config.tolerance,
            "step_count": len(steps),
        },
        "inputs": {
            "step_ids": [step.step_id for step in steps],
            "vocab_sizes": [step.vocab_size for step in steps],
        },
        "steps": step_reports,
        "performance_comparison": performance,
        "validation": validation,
    }
