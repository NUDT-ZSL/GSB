"""End-to-end batch execution and report construction."""

from __future__ import annotations

import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .chunking import (
    ChunkSelection,
    effective_chunk_size,
    estimate_peak_memory,
    select_chunk_size,
)
from .comparison import compare_series
from .config import load_config
from .errors import ErrorRecord, error
from .loader import load_samples
from .models import RunConfig, SampleRecord
from .prefix import PrefixRun, chunked_masked_prefix, serial_masked_prefix
from .segments import (
    compute_segment_counts,
    segment_layout,
    segment_valid_view_counts,
    total_valid_count,
)


@dataclass
class PathRun:
    name: str
    chunk_size: int
    candidate_chunk_size: int | None
    prefix_run: PrefixRun
    segments: np.ndarray
    peak_memory_bytes: int

    @property
    def block_count(self) -> int:
        return self.prefix_run.block_count

    @property
    def invalid_views_skipped(self) -> int:
        return self.prefix_run.invalid_views_skipped


@dataclass
class BatchResult:
    report: dict[str, Any]
    arrays: dict[str, np.ndarray]


def _run_path(
    sample: SampleRecord,
    chunk_size: int,
    *,
    name: str,
    candidate_chunk_size: int | None,
    config: RunConfig,
) -> PathRun:
    if sample.length == 0:
        prefix_run = PrefixRun(
            prefix=np.empty(0, dtype=np.float64),
            chunk_size=0,
            block_count=0,
            invalid_views_skipped=0,
        )
        peak = estimate_peak_memory(
            0,
            0,
            config.segment_width,
            config.fixed_overhead_bytes,
        ).peak_bytes
    else:
        prefix_run = chunked_masked_prefix(sample.counts, sample.valid, chunk_size)
        peak = estimate_peak_memory(
            sample.length,
            chunk_size,
            config.segment_width,
            config.fixed_overhead_bytes,
        ).peak_bytes
    segments = compute_segment_counts(sample.counts, sample.valid, config.segment_width)
    return PathRun(
        name=name,
        chunk_size=chunk_size,
        candidate_chunk_size=candidate_chunk_size,
        prefix_run=prefix_run,
        segments=segments,
        peak_memory_bytes=peak,
    )


def _comparison(
    reference_name: str,
    candidate_name: str,
    kind: str,
    reference: np.ndarray,
    candidate: np.ndarray,
    *,
    candidate_chunk_size: int | None,
) -> dict[str, Any]:
    result = {
        "reference": reference_name,
        "candidate": candidate_name,
        "kind": kind,
        **compare_series(
            reference,
            candidate,
            candidate_chunk_size=candidate_chunk_size,
        ),
    }
    return result


def _segment_layout_report(
    sample: SampleRecord,
    width: int,
    baseline_segments: np.ndarray,
) -> dict[str, Any]:
    layout = segment_layout(sample.length, width)
    valid_counts = segment_valid_view_counts(sample.valid, width)
    for entry in layout:
        index = int(entry["index"])
        entry["valid_view_count"] = int(valid_counts[index])
        entry["count"] = float(baseline_segments[index])
    return {
        "width": width,
        "count": len(layout),
        "intervals": layout,
    }


def _path_dict(
    path: PathRun,
    *,
    prefix_key: str,
    segments_key: str,
) -> dict[str, Any]:
    return {
        "name": path.name,
        "chunk_size": path.chunk_size,
        "candidate_chunk_size": path.candidate_chunk_size,
        "block_count": path.block_count,
        "invalid_views_skipped": path.invalid_views_skipped,
        "peak_memory_bytes": path.peak_memory_bytes,
        "output": {
            "prefix_key": prefix_key,
            "segments_key": segments_key,
        },
    }


def _update_extrema(
    state: dict[str, Any],
    comparison: dict[str, Any],
) -> None:
    state["max_abs_diff"] = max(state["max_abs_diff"], comparison["max_abs_diff"])
    state["max_rel_diff"] = max(state["max_rel_diff"], comparison["max_rel_diff"])


def _sample_consistency(
    sample: SampleRecord,
    config: RunConfig,
    baseline_prefix: np.ndarray,
    baseline_segments: np.ndarray,
    min_path: PathRun,
    max_path: PathRun,
    auto_ref: PathRun | None,
    auto_ref_selection: ChunkSelection,
    arrays: dict[str, np.ndarray],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    baseline_key = sample.array_key
    arrays[f"baseline_{baseline_key}_prefix"] = baseline_prefix
    arrays[f"baseline_{baseline_key}_segments"] = baseline_segments
    arrays[f"min_{baseline_key}_prefix"] = min_path.prefix_run.prefix
    arrays[f"min_{baseline_key}_segments"] = min_path.segments
    arrays[f"max_{baseline_key}_prefix"] = max_path.prefix_run.prefix
    arrays[f"max_{baseline_key}_segments"] = max_path.segments

    min_prefix_key = f"min_{baseline_key}_prefix"
    min_segments_key = f"min_{baseline_key}_segments"
    max_prefix_key = f"max_{baseline_key}_prefix"
    max_segments_key = f"max_{baseline_key}_segments"

    comparisons: list[dict[str, Any]] = []
    comparisons.append(
        _comparison(
            "baseline",
            "min",
            "prefix",
            baseline_prefix,
            min_path.prefix_run.prefix,
            candidate_chunk_size=min_path.chunk_size,
        )
    )
    comparisons.append(
        _comparison(
            "baseline",
            "min",
            "segments",
            baseline_segments,
            min_path.segments,
            candidate_chunk_size=None,
        )
    )
    comparisons.append(
        _comparison(
            "baseline",
            "max",
            "prefix",
            baseline_prefix,
            max_path.prefix_run.prefix,
            candidate_chunk_size=max_path.chunk_size,
        )
    )
    comparisons.append(
        _comparison(
            "baseline",
            "max",
            "segments",
            baseline_segments,
            max_path.segments,
            candidate_chunk_size=None,
        )
    )
    comparisons.append(
        _comparison(
            "min",
            "max",
            "prefix",
            min_path.prefix_run.prefix,
            max_path.prefix_run.prefix,
            candidate_chunk_size=max_path.chunk_size,
        )
    )
    comparisons.append(
        _comparison(
            "min",
            "max",
            "segments",
            min_path.segments,
            max_path.segments,
            candidate_chunk_size=None,
        )
    )

    auto_ref_dict: dict[str, Any]
    if auto_ref is not None:
        auto_prefix_key = f"auto_reference_{baseline_key}_prefix"
        auto_segments_key = f"auto_reference_{baseline_key}_segments"
        arrays[auto_prefix_key] = auto_ref.prefix_run.prefix
        arrays[auto_segments_key] = auto_ref.segments
        auto_ref_dict = {
            **_path_dict(
                auto_ref,
                prefix_key=auto_prefix_key,
                segments_key=auto_segments_key,
            ),
            "selection": auto_ref_selection.to_dict(),
        }
        for reference_name, reference_chunk, reference_prefix, reference_segments in (
            (
                "baseline",
                None,
                baseline_prefix,
                baseline_segments,
            ),
            (
                "min",
                min_path.chunk_size,
                min_path.prefix_run.prefix,
                min_path.segments,
            ),
            (
                "max",
                max_path.chunk_size,
                max_path.prefix_run.prefix,
                max_path.segments,
            ),
        ):
            comparisons.append(
                _comparison(
                    reference_name,
                    "auto_reference",
                    "prefix",
                    reference_prefix,
                    auto_ref.prefix_run.prefix,
                    candidate_chunk_size=auto_ref.chunk_size,
                )
            )
            comparisons.append(
                _comparison(
                    reference_name,
                    "auto_reference",
                    "segments",
                    reference_segments,
                    auto_ref.segments,
                    candidate_chunk_size=None,
                )
            )
    else:
        auto_ref_dict = {
            "name": "auto_reference",
            "status": "infeasible",
            "selection": auto_ref_selection.to_dict(),
        }

    valid_views = int(np.count_nonzero(sample.valid))
    total = total_valid_count(sample.counts, sample.valid)
    segment_sum = math.fsum(float(value) for value in baseline_segments)
    unequal = [item for item in comparisons if not item["equal"]]
    first_divergence = unequal[0] if unequal else None

    report = {
        "sample_id": sample.sample_id,
        "source_index": sample.source_index,
        "array_key": baseline_key,
        "length": sample.length,
        "valid_views": valid_views,
        "invalid_views": sample.length - valid_views,
        "serial_reference": {
            "method": "elementwise_masked_fp64_prefix",
            "chunk_size": None,
            "block_count": 0,
            "invalid_views_skipped": sample.length - valid_views,
            "total_valid_count": total,
            "serial_final_accumulator": float(baseline_prefix[-1]) if sample.length else 0.0,
            "segment_count_sum": segment_sum,
            "segment_sum_equals_total_valid_count": segment_sum == total,
            "output": {
                "prefix_key": f"baseline_{baseline_key}_prefix",
                "segments_key": f"baseline_{baseline_key}_segments",
            },
        },
        "segmentation": _segment_layout_report(
            sample,
            config.segment_width,
            baseline_segments,
        ),
        "paths": {
            "min": _path_dict(
                min_path,
                prefix_key=min_prefix_key,
                segments_key=min_segments_key,
            ),
            "max": _path_dict(
                max_path,
                prefix_key=max_prefix_key,
                segments_key=max_segments_key,
            ),
            "auto_reference": auto_ref_dict,
        },
        "comparisons": comparisons,
        "all_exact": all(item["equal"] for item in comparisons),
        "first_divergence": first_divergence,
    }
    return report, comparisons


def _error_dict(
    record: ErrorRecord,
    *,
    scope: str,
    **context: Any,
) -> dict[str, Any]:
    result = {"scope": scope, **record.to_dict()}
    if context:
        result.update(context)
    return result


def _sample_registry(
    samples: list[SampleRecord],
    sample_errors: list[ErrorRecord],
    metadata: dict[str, Any],
) -> list[dict[str, Any]]:
    valid_by_index = {sample.source_index: sample for sample in samples}
    errors_by_index: dict[int, list[ErrorRecord]] = {}
    for record in sample_errors:
        if record.source_index is not None:
            errors_by_index.setdefault(record.source_index, []).append(record)

    source_count = metadata.get("_source_count")
    if not isinstance(source_count, int) or source_count < 0:
        indexes = set(valid_by_index) | set(errors_by_index)
        source_count = max(indexes) + 1 if indexes else 0

    registry: list[dict[str, Any]] = []
    for source_index in range(source_count):
        sample = valid_by_index.get(source_index)
        item_errors = errors_by_index.get(source_index, [])
        entry: dict[str, Any] = {
            "source_index": source_index,
            "status": "ok" if sample is not None and not item_errors else "rejected",
        }
        if sample is not None:
            entry["sample_id"] = sample.sample_id
            entry["length"] = sample.length
            entry["array_key"] = sample.array_key
        elif item_errors:
            entry["sample_id"] = item_errors[0].sample_id
        if item_errors:
            entry["error_codes"] = [record.code for record in item_errors]
            entry["field"] = item_errors[0].field
        registry.append(entry)
    return registry


def _config_to_dict(config: RunConfig) -> dict[str, Any]:
    return {
        "chunk_sizes": list(config.chunk_sizes),
        "memory_budgets_bytes": list(config.memory_budgets_bytes),
        "segment_width": config.segment_width,
        "fixed_overhead_bytes": config.fixed_overhead_bytes,
    }


def run_batch(
    samples_path: str | Path,
    config_path: str | Path,
) -> BatchResult:
    config, config_errors = load_config(config_path)
    samples, sample_errors, metadata = load_samples(samples_path)
    arrays: dict[str, np.ndarray] = {}
    all_errors: list[dict[str, Any]] = [
        _error_dict(record, scope="config") for record in config_errors
    ] + [_error_dict(record, scope="sample") for record in sample_errors]

    if config is None:
        return BatchResult(
            report={
                "schema_version": "1.0",
                "status": "failed",
                "inputs": {
                    "samples_file": str(samples_path),
                    "config_file": str(config_path),
                    "sample_metadata": metadata,
                },
                "sample_registry": _sample_registry(samples, sample_errors, metadata),
                "errors": all_errors,
                "consistency_report": {
                    "policy": "bitwise_exact_no_tolerance",
                    "all_exact": False,
                    "samples_checked": 0,
                },
                "budgets": [],
                "output_arrays": {"samples": {}},
            },
            arrays=arrays,
        )

    if not samples:
        no_samples_error = error(
            "NO_VALID_SAMPLES",
            "The sample file contains no valid samples after validation.",
            field="samples",
        )
        all_errors.append(_error_dict(no_samples_error, scope="batch"))

    max_budget = max(config.memory_budgets_bytes)
    canonical_auto_selections: dict[str, ChunkSelection] = {}
    canonical_auto_runs: dict[str, PathRun | None] = {}
    baseline_prefixes: dict[str, np.ndarray] = {}
    baseline_segments: dict[str, np.ndarray] = {}
    min_runs: dict[str, PathRun] = {}
    max_runs: dict[str, PathRun] = {}

    for sample in samples:
        baseline_prefixes[sample.sample_id] = serial_masked_prefix(
            sample.counts,
            sample.valid,
        )
        baseline_segments[sample.sample_id] = compute_segment_counts(
            sample.counts,
            sample.valid,
            config.segment_width,
        )
        min_chunk = effective_chunk_size(config.min_chunk_size, sample.length)
        max_chunk = effective_chunk_size(config.max_chunk_size, sample.length)
        min_runs[sample.sample_id] = _run_path(
            sample,
            min_chunk,
            name="min",
            candidate_chunk_size=config.min_chunk_size,
            config=config,
        )
        max_runs[sample.sample_id] = _run_path(
            sample,
            max_chunk,
            name="max",
            candidate_chunk_size=config.max_chunk_size,
            config=config,
        )
        selection = select_chunk_size(sample, config, max_budget)
        canonical_auto_selections[sample.sample_id] = selection
        if selection.status == "processed" and selection.chunk_size is not None:
            canonical_auto_runs[sample.sample_id] = _run_path(
                sample,
                selection.chunk_size,
                name="auto_reference",
                candidate_chunk_size=selection.candidate_chunk_size,
                config=config,
            )
        else:
            canonical_auto_runs[sample.sample_id] = None

    consistency_samples: list[dict[str, Any]] = []
    canonical_comparisons: list[dict[str, Any]] = []
    for sample in samples:
        sample_report, comparisons = _sample_consistency(
            sample,
            config,
            baseline_prefixes[sample.sample_id],
            baseline_segments[sample.sample_id],
            min_runs[sample.sample_id],
            max_runs[sample.sample_id],
            canonical_auto_runs[sample.sample_id],
            canonical_auto_selections[sample.sample_id],
            arrays,
        )
        consistency_samples.append(sample_report)
        canonical_comparisons.extend(comparisons)

    output_samples: dict[str, Any] = {}
    for sample in samples:
        key = sample.array_key
        output_samples[sample.sample_id] = {
            "baseline": {
                "prefix": f"baseline_{key}_prefix",
                "segments": f"baseline_{key}_segments",
            },
            "min": {
                "prefix": f"min_{key}_prefix",
                "segments": f"min_{key}_segments",
            },
            "max": {
                "prefix": f"max_{key}_prefix",
                "segments": f"max_{key}_segments",
            },
            "auto_reference": (
                {
                    "prefix": f"auto_reference_{key}_prefix",
                    "segments": f"auto_reference_{key}_segments",
                }
                if canonical_auto_runs[sample.sample_id] is not None
                else None
            ),
            "auto_by_budget": [],
        }

    extrema = {
        "max_abs_diff": 0.0,
        "max_rel_diff": 0.0,
        "max_segment_abs_diff": 0.0,
        "max_segment_rel_diff": 0.0,
    }
    for comparison in canonical_comparisons:
        _update_extrema(extrema, comparison)
        if comparison["kind"] == "segments":
            extrema["max_segment_abs_diff"] = max(
                extrema["max_segment_abs_diff"],
                comparison["max_abs_diff"],
            )
            extrema["max_segment_rel_diff"] = max(
                extrema["max_segment_rel_diff"],
                comparison["max_rel_diff"],
            )

    budget_reports: list[dict[str, Any]] = []
    budget_all_exact = True
    processed_budget_samples = 0
    infeasible_budget_samples = 0
    total_budget_blocks = 0
    total_budget_invalid_skipped = 0
    budget_inconsistent_samples: list[dict[str, Any]] = []

    for budget_index, budget_bytes in enumerate(config.memory_budgets_bytes):
        budget_sample_reports: list[dict[str, Any]] = []
        budget_errors: list[dict[str, Any]] = []
        budget_extrema = {
            "max_abs_diff": 0.0,
            "max_rel_diff": 0.0,
            "max_segment_abs_diff": 0.0,
            "max_segment_rel_diff": 0.0,
        }
        budget_processed = 0
        budget_infeasible = 0
        budget_blocks = 0
        budget_invalid_skipped = 0
        budget_inconsistent = 0

        for sample in samples:
            selection = select_chunk_size(sample, config, budget_bytes)
            selection_dict = selection.to_dict()
            sample_entry: dict[str, Any] = {
                "sample_id": sample.sample_id,
                "source_index": sample.source_index,
                "length": sample.length,
                "selection": selection_dict,
            }
            if selection.status != "processed" or selection.chunk_size is None:
                error_record = error(
                    "MEMORY_BUDGET_INFEASIBLE",
                    "Sample cannot be processed within this memory budget "
                    "using the smallest legal chunk.",
                    sample_id=sample.sample_id,
                    source_index=sample.source_index,
                    field=f"memory_budgets_bytes[{budget_index}]",
                    budget_bytes=budget_bytes,
                    budget_index=budget_index,
                    minimum_required_bytes=selection.minimum_required_bytes,
                )
                err = _error_dict(
                    error_record,
                    scope="budget",
                    budget_bytes=budget_bytes,
                    budget_index=budget_index,
                )
                budget_errors.append(err)
                all_errors.append(err)
                sample_entry["status"] = "infeasible"
                sample_entry["error"] = err
                budget_infeasible += 1
                infeasible_budget_samples += 1
                budget_sample_reports.append(sample_entry)
                continue

            auto_run = _run_path(
                sample,
                selection.chunk_size,
                name="auto",
                candidate_chunk_size=selection.candidate_chunk_size,
                config=config,
            )
            auto_key = f"b{budget_index:02d}_{sample.array_key}_auto"
            arrays[f"{auto_key}_prefix"] = auto_run.prefix_run.prefix
            arrays[f"{auto_key}_segments"] = auto_run.segments

            auto_dict = {
                **_path_dict(
                    auto_run,
                    prefix_key=f"{auto_key}_prefix",
                    segments_key=f"{auto_key}_segments",
                ),
                "selection": selection_dict,
            }
            comparisons: list[dict[str, Any]] = []
            for reference_name, reference_prefix, reference_segments in (
                (
                    "baseline",
                    baseline_prefixes[sample.sample_id],
                    baseline_segments[sample.sample_id],
                ),
                (
                    "min",
                    min_runs[sample.sample_id].prefix_run.prefix,
                    min_runs[sample.sample_id].segments,
                ),
                (
                    "max",
                    max_runs[sample.sample_id].prefix_run.prefix,
                    max_runs[sample.sample_id].segments,
                ),
            ):
                comparisons.append(
                    _comparison(
                        reference_name,
                        "auto",
                        "prefix",
                        reference_prefix,
                        auto_run.prefix_run.prefix,
                        candidate_chunk_size=auto_run.chunk_size,
                    )
                )
                comparisons.append(
                    _comparison(
                        reference_name,
                        "auto",
                        "segments",
                        reference_segments,
                        auto_run.segments,
                        candidate_chunk_size=None,
                    )
                )

            for comparison in comparisons:
                _update_extrema(extrema, comparison)
                _update_extrema(budget_extrema, comparison)
                if comparison["kind"] == "segments":
                    extrema["max_segment_abs_diff"] = max(
                        extrema["max_segment_abs_diff"],
                        comparison["max_abs_diff"],
                    )
                    extrema["max_segment_rel_diff"] = max(
                        extrema["max_segment_rel_diff"],
                        comparison["max_rel_diff"],
                    )
                    budget_extrema["max_segment_abs_diff"] = max(
                        budget_extrema["max_segment_abs_diff"],
                        comparison["max_abs_diff"],
                    )
                    budget_extrema["max_segment_rel_diff"] = max(
                        budget_extrema["max_segment_rel_diff"],
                        comparison["max_rel_diff"],
                    )

            exact = all(comparison["equal"] for comparison in comparisons)
            if not exact:
                budget_all_exact = False
                budget_inconsistent += 1
                budget_inconsistent_samples.append(
                    {
                        "budget_index": budget_index,
                        "budget_bytes": budget_bytes,
                        "sample_id": sample.sample_id,
                        "first_divergence": next(
                            item for item in comparisons if not item["equal"]
                        ),
                    }
                )

            budget_processed += 1
            processed_budget_samples += 1
            budget_blocks += auto_run.block_count
            total_budget_blocks += auto_run.block_count
            budget_invalid_skipped += auto_run.invalid_views_skipped
            total_budget_invalid_skipped += auto_run.invalid_views_skipped
            sample_entry.update(
                {
                    "status": "processed",
                    "auto": auto_dict,
                    "comparisons": comparisons,
                    "all_exact": exact,
                    "first_divergence": (
                        next(item for item in comparisons if not item["equal"])
                        if not exact
                        else None
                    ),
                }
            )
            output_samples[sample.sample_id]["auto_by_budget"].append(
                {
                    "budget_index": budget_index,
                    "budget_bytes": budget_bytes,
                    "prefix": f"{auto_key}_prefix",
                    "segments": f"{auto_key}_segments",
                }
            )
            budget_sample_reports.append(sample_entry)

        budget_report = {
            "budget_index": budget_index,
            "budget_bytes": budget_bytes,
            "status": "partial" if budget_errors or budget_inconsistent else "ok",
            "summary": {
                "samples_processed": budget_processed,
                "samples_infeasible": budget_infeasible,
                "inconsistent_samples": budget_inconsistent,
                "all_processed_exact": budget_processed > 0
                and budget_inconsistent == 0,
                "actual_block_count": budget_blocks,
                "invalid_views_skipped": budget_invalid_skipped,
                **budget_extrema,
            },
            "samples": budget_sample_reports,
            "errors": budget_errors,
        }
        budget_reports.append(budget_report)

    consistency_inconsistent = [
        sample
        for sample in consistency_samples
        if not sample["all_exact"]
    ]
    canonical_all_exact = bool(samples) and len(consistency_inconsistent) == 0
    any_canonical_auto_infeasible = any(
        canonical_auto_runs[sample.sample_id] is None
        for sample in samples
    )
    all_exact = bool(samples) and (
        canonical_all_exact
        and budget_all_exact
        and not any_canonical_auto_infeasible
    )

    error_free = not all_errors
    all_budget_samples_processed = (
        processed_budget_samples == len(samples) * len(config.memory_budgets_bytes)
    )
    status = "ok" if error_free and all_exact and all_budget_samples_processed else "partial"
    if not samples:
        status = "failed"

    consistency_report = {
        "policy": "bitwise_exact_no_tolerance",
        "reference_method": "elementwise_masked_fp64_prefix",
        "canonical_auto_budget_bytes": max_budget,
        "samples_checked": len(samples),
        "canonical_comparisons": len(canonical_comparisons),
        "canonical_all_exact": canonical_all_exact,
        "canonical_inconsistent_samples": [
            sample["sample_id"] for sample in consistency_inconsistent
        ],
        "canonical_auto_infeasible_samples": [
            sample.sample_id
            for sample in samples
            if canonical_auto_runs[sample.sample_id] is None
        ],
        "budget_auto_runs_checked": processed_budget_samples,
        "budget_auto_all_exact": budget_all_exact,
        "budget_inconsistent_samples": budget_inconsistent_samples,
        "all_exact": all_exact,
        "all_samples_processed_for_all_budgets": all_budget_samples_processed,
        "total_auto_blocks_selected": total_budget_blocks,
        "total_invalid_views_skipped_by_auto": total_budget_invalid_skipped,
        **extrema,
        "summary": (
            "All processed cumulative curves and segment counts are bitwise "
            "identical to the independent elementwise FP64 reference."
            if all_exact
            else "At least one path diverged from the reference; inspect "
            "first_divergence records."
        ),
    }

    report = {
        "schema_version": "1.0",
        "status": status,
        "inputs": {
            "samples_file": str(samples_path),
            "config_file": str(config_path),
            "sample_metadata": metadata,
        },
        "config": _config_to_dict(config),
        "sample_registry": _sample_registry(samples, sample_errors, metadata),
        "samples": consistency_samples,
        "consistency_report": consistency_report,
        "budgets": budget_reports,
        "errors": all_errors,
        "output_arrays": {
            "file": "arrays.npz",
            "samples": output_samples,
        },
    }
    return BatchResult(report=report, arrays=arrays)
