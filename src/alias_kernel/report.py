from __future__ import annotations

import csv
import json
import os
from pathlib import Path
from typing import Any, Mapping

import numpy as np

from .comparison import compare_strategies
from .executor import benchmark_plan
from .models import Dataset, ScheduleConfig
from .planner import plan_groups
from .validation import ValidationReport
from .verification import verify_against_dense


def _json_float(value: float) -> float:
    return float(value)


def _account_record(plan) -> dict[str, Any]:
    return {
        "group_id": plan.group_id,
        "strategy": plan.strategy,
        "actual_block_shape": list(plan.actual_block_shape),
        "row_blocks": plan.row_blocks,
        "feature_blocks": plan.feature_blocks,
        "capacity_rows": plan.capacity_rows,
        "capacity_features": plan.capacity_features,
        "alias_capacity": plan.alias_capacity,
        "allocated_elements": plan.allocated_elements,
        "padding_elements": plan.padding_elements,
        "alignment_padding_elements": plan.alignment_padding_elements,
        "implicit_zero_elements": plan.implicit_zero_elements,
        "padding_rate": _json_float(plan.padding_rate),
        "alignment_padding_rate": _json_float(plan.alignment_padding_rate),
        "useful_ops": plan.useful_ops,
        "padded_ops": plan.padded_ops,
        "compute_fill_rate": (
            _json_float(1.0 - plan.useful_ops / plan.padded_ops)
            if plan.padded_ops
            else 0.0
        ),
        "estimated_memory_bytes": plan.estimated_bytes,
        "padding_cause": plan.padding_cause,
    }


def _highest_padding_plan(plans) -> dict[str, Any] | None:
    candidates = [plan for plan in plans if plan.allocated_elements > 0]
    if not candidates:
        return None
    highest = max(
        candidates,
        key=lambda plan: (plan.padding_rate, plan.group_id),
    )
    return {
        "group_id": highest.group_id,
        "padding_rate": _json_float(highest.padding_rate),
        "strategy": highest.strategy,
        "actual_block_shape": list(highest.actual_block_shape),
        "padding_elements": highest.padding_elements,
        "allocated_elements": highest.allocated_elements,
        "cause": highest.padding_cause,
    }


def build_run_report(
    dataset: Dataset,
    validation: ValidationReport,
    schedule: ScheduleConfig,
) -> dict[str, Any]:
    """Run the adaptive kernel, compare baselines, and assemble all outputs."""
    schedule_errors = schedule.validate()
    if schedule_errors:
        raise ValueError("invalid schedule: " + "; ".join(schedule_errors))
    adaptive_plans = plan_groups(dataset, validation.valid_groups, schedule)
    adaptive_result = benchmark_plan(
        dataset,
        adaptive_plans,
        warmups=schedule.benchmark_warmups,
        repeats=schedule.benchmark_repeats,
    )
    adaptive_verification = verify_against_dense(
        dataset, adaptive_result.groups, schedule
    )
    strategy_comparison = compare_strategies(
        dataset,
        validation.valid_groups,
        schedule,
        adaptive_plans=adaptive_plans,
        adaptive_result=adaptive_result,
    )
    spec_map = dataset.spec_map()
    score_matrices: dict[str, list[list[float]]] = {}
    score_arrays: dict[str, np.ndarray] = {}
    rankings: dict[str, list[dict[str, Any]]] = {}
    for index, plan in enumerate(adaptive_plans):
        scores = adaptive_result.groups[plan.group_id]
        score_matrices[plan.group_id] = scores.tolist()
        score_arrays[f"g{index:03d}"] = scores
        rankings[plan.group_id] = adaptive_result.rankings[plan.group_id]

    plan_table = [plan.to_dict() for plan in adaptive_plans]
    accounting = [_account_record(plan) for plan in adaptive_plans]
    all_errors = validation.errors
    report: dict[str, Any] = {
        "report_schema_version": 1,
        "scheme_version": schedule.scheme_version,
        "input_fingerprint": dataset.fingerprint,
        "dataset": {
            "seed": dataset.config.seed,
            "value_scale": dataset.config.value_scale,
            "group_count": len(dataset.specs),
            "valid_group_count": len(validation.valid_groups),
            "invalid_group_count": len(
                set(validation.invalid_groups)
            ),
            "generation_metadata": dataset.generation_metadata,
        },
        "schedule": schedule.to_dict(),
        "group_stats": validation.group_stats,
        "load_errors": all_errors,
        "alias_ranking_policy": (
            "score descending; equal scores ordered by ascending alias_index"
        ),
        "plan_table": plan_table,
        "accounting_table": accounting,
        "highest_padding_group": _highest_padding_plan(adaptive_plans),
        "strategy_comparison": strategy_comparison,
        "recommended_config": strategy_comparison["recommended_config"],
        "verification": adaptive_verification.to_dict(),
        "score_matrices": score_matrices,
        "alias_rankings": rankings,
        "totals": {
            "adaptive_total_seconds": float(adaptive_result.elapsed_seconds),
            "adaptive_padding_elements": sum(
                plan.padding_elements for plan in adaptive_plans
            ),
            "adaptive_useful_ops": sum(
                plan.useful_ops for plan in adaptive_plans
            ),
            "adaptive_padded_ops": sum(
                plan.padded_ops for plan in adaptive_plans
            ),
            "adaptive_estimated_memory_bytes": sum(
                plan.estimated_bytes for plan in adaptive_plans
            ),
        },
        "score_arrays": {
            f"g{index:03d}": {
                "group_id": plan.group_id,
                "group_index": index,
                "shape": list(adaptive_result.groups[plan.group_id].shape),
            }
            for index, plan in enumerate(adaptive_plans)
        },
    }
    # Keep the scores available to save_report without embedding binary data
    # in the JSON representation.
    report["_score_arrays"] = score_arrays
    return report


def _public_report(report: Mapping[str, Any]) -> dict[str, Any]:
    return {
        key: value
        for key, value in report.items()
        if not key.startswith("_")
    }


def save_report(
    report: dict[str, Any],
    output_dir: str | os.PathLike[str],
    *,
    filename: str = "run_report.json",
) -> dict[str, str]:
    path = Path(output_dir)
    path.mkdir(parents=True, exist_ok=True)
    public = _public_report(report)
    report_path = path / filename
    tmp_report = path / f".{filename}.tmp"
    tmp_report.write_text(
        json.dumps(
            public,
            ensure_ascii=False,
            indent=2,
            sort_keys=False,
            allow_nan=False,
        )
        + "\n",
        encoding="utf-8",
    )
    tmp_report.replace(report_path)

    score_arrays = report.get("_score_arrays", {})
    scores_path = path / "adaptive_scores.npz"
    tmp_scores = path / ".adaptive_scores.npz.tmp"
    arrays = dict(score_arrays)
    arrays["meta_aliases_json"] = np.asarray(
        json.dumps(
            {
                key: item["group_id"]
                for key, item in public["score_arrays"].items()
            },
            ensure_ascii=False,
            sort_keys=True,
        )
    )
    with tmp_scores.open("wb") as handle:
        np.savez_compressed(handle, **arrays)
    tmp_scores.replace(scores_path)
    exported = export_report_tables(public, path)
    return {
        "report_path": str(report_path),
        "scores_path": str(scores_path),
        **exported,
    }


def _write_csv(
    path: Path, fieldnames: list[str], rows: list[dict[str, Any]]
) -> str:
    tmp_path = path.with_name(f".{path.name}.tmp")
    with tmp_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fieldnames, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    tmp_path.replace(path)
    return str(path)


def export_report_tables(
    report: Mapping[str, Any], output_dir: str | os.PathLike[str]
) -> dict[str, str]:
    """Write researcher-facing plan, accounting, comparison, and issue tables."""
    path = Path(output_dir)
    path.mkdir(parents=True, exist_ok=True)
    plan_rows = []
    for plan in report["plan_table"]:
        plan_rows.append(
            {
                "group_id": plan["group_id"],
                "strategy": plan["strategy"],
                "row_blocks": plan["row_blocks"],
                "feature_blocks": plan["feature_blocks"],
                "block_rows": plan["block_rows"],
                "block_cols": plan["block_cols"],
                "actual_block_shape": "x".join(
                    str(value) for value in plan["actual_block_shape"]
                ),
                "capacity_rows": plan["capacity_rows"],
                "capacity_features": plan["capacity_features"],
                "padding_elements": plan["padding_elements"],
                "padding_rate": f"{plan['padding_rate']:.12g}",
                "row_size_ratio": f"{plan['row_size_ratio']:.12g}",
                "merge_chunk_id": plan["merge_chunk_id"] or "",
                "merge_group_ids": ",".join(plan["merge_group_ids"]),
                "rationale": plan["rationale"],
            }
        )
    plan_path = _write_csv(
        path / "group_plan.csv",
        [
            "group_id",
            "strategy",
            "row_blocks",
            "feature_blocks",
            "block_rows",
            "block_cols",
            "actual_block_shape",
            "capacity_rows",
            "capacity_features",
            "padding_elements",
            "padding_rate",
            "row_size_ratio",
            "merge_chunk_id",
            "merge_group_ids",
            "rationale",
        ],
        plan_rows,
    )
    account_rows = []
    for account in report["accounting_table"]:
        account_rows.append(
            {
                **{
                    key: value
                    for key, value in account.items()
                    if key != "actual_block_shape"
                },
                "actual_block_shape": "x".join(
                    str(value) for value in account["actual_block_shape"]
                ),
            }
        )
    account_path = _write_csv(
        path / "group_accounting.csv",
        [
            "group_id",
            "strategy",
            "actual_block_shape",
            "row_blocks",
            "feature_blocks",
            "capacity_rows",
            "capacity_features",
            "alias_capacity",
            "allocated_elements",
            "padding_elements",
            "alignment_padding_elements",
            "implicit_zero_elements",
            "padding_rate",
            "alignment_padding_rate",
            "useful_ops",
            "padded_ops",
            "compute_fill_rate",
            "estimated_memory_bytes",
            "padding_cause",
        ],
        account_rows,
    )
    comparison_rows = []
    for row in report["strategy_comparison"]["comparison_rows"]:
        comparison_rows.append(
            {
                "strategy": row["strategy"],
                "label": row["label"],
                "total_seconds": f"{row['total_seconds']:.12g}",
                "aggregate_padding_rate": (
                    f"{row['aggregate_padding_rate']:.12g}"
                ),
                "compute_fill_rate": f"{row['compute_fill_rate']:.12g}",
                "allocated_elements": row["allocated_elements"],
                "padding_elements": row["padding_elements"],
                "useful_ops": row["useful_ops"],
                "padded_ops": row["padded_ops"],
                "weighted_objective": f"{row['weighted_objective']:.12g}",
                "groups_out_of_tolerance": ";".join(
                    row["groups_out_of_tolerance"]
                ),
                "all_groups_consistent": row["all_groups_consistent"],
                "max_relative_error": f"{row['max_relative_error']:.12g}",
            }
        )
    comparison_path = _write_csv(
        path / "strategy_comparison.csv",
        [
            "strategy",
            "label",
            "total_seconds",
            "aggregate_padding_rate",
            "compute_fill_rate",
            "allocated_elements",
            "padding_elements",
            "useful_ops",
            "padded_ops",
            "weighted_objective",
            "groups_out_of_tolerance",
            "all_groups_consistent",
            "max_relative_error",
        ],
        comparison_rows,
    )
    issue_rows = []
    for group in report["verification"]["per_group"]:
        issue_rows.append(
            {
                "group_id": group["group_id"],
                "within_tolerance": group["within_tolerance"],
                "mismatch_count": group["mismatch_count"],
                "max_abs_error": f"{group['max_abs_error']:.12g}",
                "max_relative_error": f"{group['max_relative_error']:.12g}",
                "first_row": (
                    group["first_mismatch"]["row"]
                    if group["first_mismatch"]
                    else ""
                ),
                "first_col": (
                    group["first_mismatch"]["col"]
                    if group["first_mismatch"]
                    else ""
                ),
            }
        )
    issue_path = _write_csv(
        path / "verification_issues.csv",
        [
            "group_id",
            "within_tolerance",
            "mismatch_count",
            "max_abs_error",
            "max_relative_error",
            "first_row",
            "first_col",
        ],
        issue_rows,
    )
    return {
        "plan_csv_path": plan_path,
        "accounting_csv_path": account_path,
        "comparison_csv_path": comparison_path,
        "verification_csv_path": issue_path,
    }
