"""Pipeline orchestration and report serialization."""

from __future__ import annotations

import csv
import json
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError
from .fused import fused_layer_norm_softmax
from .metrics import build_error_ledger
from .precision import SUPPORTED_PRECISIONS, normalize_precision
from .reference import reference_layer_norm_softmax
from .synthetic import SyntheticCase, generate_cases, load_config


def _json_default(value: Any) -> Any:
    if isinstance(value, np.ndarray):
        return value.tolist()
    if isinstance(value, np.generic):
        return value.item()
    if isinstance(value, Path):
        return str(value)
    raise TypeError(f"object of type {type(value).__name__} is not JSON serializable")


def _precision_list(value: str | list[str] | None, config: dict[str, Any]) -> list[str]:
    if value is None or value == "all":
        configured = config.get("run", {}).get("default_precisions", list(SUPPORTED_PRECISIONS))
        result = [normalize_precision(item) for item in configured]
    elif isinstance(value, list):
        result = [normalize_precision(item) for item in value]
    else:
        result = [normalize_precision(value)]
    return list(dict.fromkeys(result))


def _validate_comparison_sizes(
    requested: list[int] | None, config: dict[str, Any]
) -> list[int]:
    if requested is None:
        raw = config.get("run", {}).get("comparison_block_sizes", [])
    else:
        raw = requested
    result: list[int] = []
    for value in raw:
        if isinstance(value, bool) or not isinstance(value, (int, np.integer)) or value <= 0:
            raise BusinessError(
                code="E_INVALID_BLOCK_SIZE",
                message=f"comparison block size {value!r} is invalid",
                field="comparison_block_sizes",
            )
        result.append(int(value))
    if not result:
        raise BusinessError(
            code="E_EMPTY_BLOCK_SIZE_LIST",
            message="at least one comparison block size is required",
            field="comparison_block_sizes",
        )
    return list(dict.fromkeys(result))


def _comparison_record(
    case: SyntheticCase,
    precision: str,
    block_size: int,
    ledger: dict[str, Any],
    precision_limit: float,
) -> dict[str, Any]:
    target = ledger["target_vs_fp32"]
    memory = ledger["memory"]
    location = ledger["max_abs_location"]
    stats = ledger["error_attribution"]
    return {
        "case": case.name,
        "shape": list(case.matrix.shape),
        "precision": precision,
        "block_size": block_size,
        "block_count": memory["fused"]["block_count"],
        "tail_block_length": memory["fused"]["tail_block_length"],
        "max_abs_error_vs_fp64": ledger["max_abs_error"],
        "max_relative_error_vs_fp64": ledger["max_relative_error"],
        "mean_abs_error_vs_fp64": ledger["mean_abs_error"],
        "max_abs_row": location["row"],
        "max_abs_feature": location["feature"],
        "max_abs_block": location["block"],
        "max_abs_error_source": ledger["max_abs_error_source"],
        "statistics_merge_max_abs": stats["statistics_merge_max_abs"],
        "low_precision_rounding_max_abs": stats["low_precision_rounding_max_abs"],
        "dominant_error_source": stats["dominant_source"],
        "stats_tolerance_passed": ledger["statistics_tolerance"]["passed"],
        "whole_row_welford_passed": ledger["whole_row_welford_invariance"]["passed"],
        "cosine_similarity_min_vs_fp32": target["cosine_similarity_min"],
        "pearson_correlation_min_vs_fp32": target["pearson_correlation_min"],
        "inner_product_correlation_min_vs_fp32": target[
            "inner_product_correlation_min"
        ],
        "fp32_path_max_abs_error_vs_fp64": ledger["fp32_path_vs_fp64"]["max_abs_error"],
        "global_input_read_elements": memory["fused"]["global_input_read_elements"],
        "global_output_write_elements": memory["fused"]["global_output_write_elements"],
        "fused_global_matrix_data_elements": memory["comparison"][
            "fused_global_matrix_data_elements"
        ],
        "two_pass_global_matrix_data_elements": memory["comparison"][
            "two_pass_global_matrix_data_elements"
        ],
        "memory_reduction_factor": memory["comparison"]["reduction_factor"],
        "precision_error_limit": precision_limit,
        "precision_error_passed": bool(
            ledger["max_abs_error"] <= precision_limit
        ),
    }


def _block_size_invariance(
    case_name: str,
    precision: str,
    records: list[dict[str, Any]],
    tolerance: dict[str, Any],
) -> dict[str, Any]:
    ordered = sorted(records, key=lambda item: item["block_size"])
    errors = [float(item["max_abs_error_vs_fp64"]) for item in ordered]
    smallest = ordered[0]
    largest = ordered[-1]
    min_error = float(min(errors))
    max_error = float(max(errors))
    spread = max_error - min_error
    absolute_spread = float(tolerance.get("absolute_spread", 5e-6))
    relative_spread = float(tolerance.get("relative_spread", 1e-3))
    bound = absolute_spread + relative_spread * min_error
    stats_ok = all(
        bool(item["stats_tolerance_passed"] and item["whole_row_welford_passed"])
        for item in ordered
    )
    return {
        "case": case_name,
        "precision": precision,
        "block_sizes": [int(item["block_size"]) for item in ordered],
        "max_abs_errors_vs_fp64": errors,
        "smallest_block_size": int(smallest["block_size"]),
        "largest_block_size": int(largest["block_size"]),
        "error_at_smallest_block": float(smallest["max_abs_error_vs_fp64"]),
        "error_at_largest_block": float(largest["max_abs_error_vs_fp64"]),
        "error_min": min_error,
        "error_max": max_error,
        "error_spread": spread,
        "spread_bound": bound,
        "error_does_not_grow_with_block_size": bool(
            float(largest["max_abs_error_vs_fp64"])
            <= float(smallest["max_abs_error_vs_fp64"]) + bound
        ),
        "block_size_invariance_passed": bool(spread <= bound),
        "stats_invariance_passed": stats_ok,
        "bound_definition": (
            "error_spread <= absolute_spread + relative_spread * min_error"
        ),
    }


def _recommendations(
    records: list[dict[str, Any]],
    invariance: list[dict[str, Any]],
) -> dict[str, Any]:
    precision_options: dict[str, Any] = {}
    for precision in [item["precision"] for item in invariance]:
        if precision in precision_options:
            continue
        relevant = [item for item in records if item["precision"] == precision]
        by_block: dict[int, float] = {}
        for item in relevant:
            size = int(item["block_size"])
            by_block[size] = max(
                by_block.get(size, 0.0), float(item["max_abs_error_vs_fp64"])
            )
        best_block = min(by_block, key=lambda size: (by_block[size], -size))
        best_error = by_block[best_block]
        threshold = 5e-6 + 1e-3 * best_error
        acceptable = [
            size for size, error in by_block.items() if error <= best_error + threshold
        ]
        chosen = max(acceptable)
        precision_options[precision] = {
            "block_size": chosen,
            "max_abs_error_vs_fp64": by_block[chosen],
            "best_observed_block_size": best_block,
            "block_sizes_considered": sorted(by_block),
            "selection_rule": (
                "choose the largest block size within the minimum-error tolerance "
                "to reduce block-transition overhead"
            ),
        }

    accuracy_precision = None
    for precision in ("fp32", "fp16", "bf16"):
        if precision in precision_options:
            accuracy_precision = precision
            break
    fallback = precision_options.get(accuracy_precision, {})
    recommended_precision = "bf16" if "bf16" in precision_options else accuracy_precision
    if recommended_precision == "bf16":
        rationale = (
            "BF16 keeps the wider exponent range needed for ammonia-probe "
            "instrument spikes; statistics and exponent sums still accumulate "
            "in FP32, and the block-local fused traversal avoids a low-precision "
            "intermediate tensor in global memory."
        )
    else:
        rationale = (
            "Use the configured low-precision path with FP32 statistics and "
            "block-local fusion; all configured spikes remain representable."
        )
    recommendation = {
        "block_size": precision_options.get(recommended_precision, fallback).get(
            "block_size", 16
        ),
        "precision": recommended_precision,
        "rationale": rationale,
        "precision_options": precision_options,
        "accuracy_alternative": (
            precision_options.get(accuracy_precision)
            if accuracy_precision != recommended_precision
            else None
        ),
    }
    return recommendation


def run_pipeline(
    *,
    config_path: str | Path,
    output_dir: str | Path,
    selected_cases: list[str] | None = None,
    block_size: int | None = None,
    precision: str | list[str] | None = None,
    comparison_block_sizes: list[int] | None = None,
) -> dict[str, Any]:
    config = load_config(config_path)
    run_config = config.get("run", {})
    if not isinstance(run_config, dict):
        raise BusinessError(
            code="E_CONFIG", message="run config must be an object", field="run"
        )
    raw_primary_block_size = (
        block_size
        if block_size is not None
        else run_config.get("default_block_size", 16)
    )
    if (
        isinstance(raw_primary_block_size, bool)
        or not isinstance(raw_primary_block_size, (int, np.integer))
        or int(raw_primary_block_size) <= 0
    ):
        raise BusinessError(
            code="E_INVALID_BLOCK_SIZE",
            message=f"primary block size {raw_primary_block_size!r} is invalid",
            field="block_size",
        )
    primary_block_size = int(raw_primary_block_size)
    requested_precisions = _precision_list(precision, config)
    comparison_sizes = _validate_comparison_sizes(comparison_block_sizes, config)
    if primary_block_size not in comparison_sizes:
        comparison_sizes.insert(0, primary_block_size)
    validation_config = config.get("validation", {})
    stats_tolerance = validation_config.get("stats_tolerance", {"atol": 1e-5, "rtol": 1e-6})
    invariance_tolerance = validation_config.get(
        "block_size_invariance", {"absolute_spread": 5e-6, "relative_spread": 1e-3}
    )
    precision_limits = validation_config.get(
        "precision_error_limits", {"fp32": 1e-5, "fp16": 5e-3, "bf16": 2e-2}
    )
    layernorm_config = config.get("layernorm", {})
    eps = float(layernorm_config.get("eps", 1e-5))

    cases = generate_cases(config, selected_cases)
    if not cases:
        raise BusinessError(
            code="E_CONFIG", message="no cases selected", field="case"
        )

    all_precisions = list(
        dict.fromkeys(requested_precisions + ["fp32"])
    )
    primary_ledger: dict[str, Any] = {}
    comparisons: list[dict[str, Any]] = []
    invariances: list[dict[str, Any]] = []
    input_arrays: dict[str, np.ndarray] = {}
    output_arrays: dict[str, np.ndarray] = {}

    for case in cases:
        input_arrays[f"{case.name}__matrix"] = case.matrix
        input_arrays[f"{case.name}__gamma"] = case.gamma
        input_arrays[f"{case.name}__beta"] = case.beta
        reference = reference_layer_norm_softmax(
            case.matrix, case.gamma, case.beta, eps=eps
        )
        case_primary: dict[str, Any] = {
            "metadata": case.metadata,
            "matrix_preview": case.matrix[: min(3, case.matrix.shape[0])].tolist(),
            "reference": {
                "max_normalized_abs": float(np.max(np.abs(reference.normalized))),
                "logsumexp": reference.logsumexp.tolist(),
                "row_probability_sums": reference.output.sum(axis=1).tolist(),
            },
        }

        # Run every requested block size, always computing an FP32 baseline
        # at the same block size for the target-vs-FP32 drift correlation.
        per_precision_records: dict[str, list[dict[str, Any]]] = {
            item: [] for item in all_precisions
        }
        for current_block_size in comparison_sizes:
            try:
                fp32_fused = fused_layer_norm_softmax(
                    case.matrix,
                    case.gamma,
                    case.beta,
                    block_size=current_block_size,
                    precision="fp32",
                    eps=eps,
                )
            except BusinessError as exc:
                detail = dict(exc.detail or {})
                detail["case"] = case.name
                exc.detail = detail
                raise

            fp32_reference = reference_layer_norm_softmax(
                case.matrix, case.gamma, case.beta, eps=eps
            )
            fp32_ledger = build_error_ledger(
                fp32_fused,
                fp32_reference,
                fp32_fused,
                case.matrix,
                case.gamma,
                case.beta,
                eps=eps,
                stats_tolerance=stats_tolerance,
            )

            for precision_name in all_precisions:
                if precision_name == "fp32":
                    fused = fp32_fused
                    ledger = fp32_ledger
                else:
                    try:
                        fused = fused_layer_norm_softmax(
                            case.matrix,
                            case.gamma,
                            case.beta,
                            block_size=current_block_size,
                            precision=precision_name,
                            eps=eps,
                        )
                    except BusinessError as exc:
                        detail = dict(exc.detail or {})
                        detail["case"] = case.name
                        exc.detail = detail
                        raise
                    ledger = build_error_ledger(
                        fused,
                        reference,
                        fp32_fused,
                        case.matrix,
                        case.gamma,
                        case.beta,
                        eps=eps,
                        stats_tolerance=stats_tolerance,
                    )
                record = _comparison_record(
                    case,
                    precision_name,
                    current_block_size,
                    ledger,
                    float(precision_limits.get(precision_name, 2e-2)),
                )
                per_precision_records[precision_name].append(record)
                comparisons.append(record)

                key = f"{case.name}__{precision_name}__bs{current_block_size}"
                output_arrays[f"{key}__probabilities"] = fused.output
                output_arrays[f"{key}__logsumexp"] = fused.logsumexp
                output_arrays[f"{key}__mean"] = fused.mean
                output_arrays[f"{key}__variance"] = fused.variance

                if current_block_size == primary_block_size:
                    case_primary.setdefault("precisions", {})[precision_name] = ledger

        primary_ledger[case.name] = case_primary
        for precision_name in requested_precisions:
            invariances.append(
                _block_size_invariance(
                    case.name,
                    precision_name,
                    per_precision_records[precision_name],
                    invariance_tolerance,
                )
            )

    recommendation = _recommendations(comparisons, invariances)
    summary = {
        "ok": True,
        "config_path": str(config_path),
        "config_snapshot": config,
        "primary_block_size": primary_block_size,
        "requested_precisions": requested_precisions,
        "fp32_baseline_included": True,
        "comparison_block_sizes": comparison_sizes,
        "cases": [case.name for case in cases],
        "case_metadata": {case.name: case.metadata for case in cases},
        "recommendation": recommendation,
        "block_size_invariance": invariances,
        "comparison_records_count": len(comparisons),
        "artifacts": {
            "fused_outputs": "fused_outputs.npz",
            "input_matrices": "input_matrices.npz",
            "error_ledger": "error_ledger.json",
            "comparison_records": "comparison_records.json",
            "comparison_records_csv": "comparison_records.csv",
            "comparison_records_jsonl": "comparison_records.jsonl",
            "run_summary": "run_summary.json",
        },
    }
    error_ledger = {
        "ok": True,
        "primary_block_size": primary_block_size,
        "stats_tolerance": stats_tolerance,
        "cases": primary_ledger,
        "precision_error_limits": precision_limits,
        "block_size_invariance": invariances,
        "recommendation": recommendation,
    }

    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    np.savez_compressed(output_path / "input_matrices.npz", **input_arrays)
    np.savez_compressed(output_path / "fused_outputs.npz", **output_arrays)
    with (output_path / "error_ledger.json").open("w", encoding="utf-8") as handle:
        json.dump(error_ledger, handle, indent=2, ensure_ascii=False, default=_json_default)
    with (output_path / "comparison_records.json").open("w", encoding="utf-8") as handle:
        json.dump(comparisons, handle, indent=2, ensure_ascii=False, default=_json_default)
    with (output_path / "comparison_records.jsonl").open("w", encoding="utf-8") as handle:
        for record in comparisons:
            handle.write(
                json.dumps(record, ensure_ascii=False, default=_json_default) + "\n"
            )
    with (output_path / "comparison_records.csv").open(
        "w", encoding="utf-8", newline=""
    ) as handle:
        writer = csv.DictWriter(handle, fieldnames=list(comparisons[0].keys()))
        writer.writeheader()
        writer.writerows(comparisons)
    with (output_path / "config_snapshot.json").open("w", encoding="utf-8") as handle:
        json.dump(config, handle, indent=2, ensure_ascii=False, default=_json_default)
    with (output_path / "run_summary.json").open("w", encoding="utf-8") as handle:
        json.dump(summary, handle, indent=2, ensure_ascii=False, default=_json_default)
    return summary
