"""End-to-end evaluation, incremental change handling and complete comparison."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from .core import (
    aggregate_history,
    allocate_batch_duration,
    forecast_plan,
    model_by_type,
    summarize_forecast_bins,
    validate_ledger,
    validate_plan,
)
from .optimizer import optimize_schemes


def load_json(path: str | Path) -> dict[str, Any]:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def save_json(path: str | Path, value: Any) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(value, ensure_ascii=False, indent=2, sort_keys=True) + "\n",
        encoding="utf-8",
    )


def canonical_hash(value: Any) -> str:
    encoded = json.dumps(
        value, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


METHODOLOGY = {
    "inventory": (
        "lab rooms, compute nodes and storage volumes are merged by resource id; "
        "the first declaration of a conflicting duplicate id is provisional"
    ),
    "forecast_bucket": {
        "key": ["teaching_week", "daily_slot"],
        "capacity_scope": (
            "specification and expansion capacities are available per bucket; "
            "margin = effective capacity - bucket demand"
        ),
        "hard_capacity": "specification capacity + expansion limit",
    },
    "history_statistics": (
        "minute-overlap allocation without sampling; short edge batches consume "
        "only their occupied bucket fraction"
    ),
    "demand_mapping": (
        "ordinary least squares per experiment type using batch_size as feature; "
        "storage_gb=input_gb+output_gb and compute is measured GPU-hours"
    ),
    "depletion": (
        "expected depletion is the first bucket in which a routed resource has "
        "negative margin against its specification capacity"
    ),
    "binding_limit": (
        "spec_limit means expansion can close the gap; expansion_limit means even "
        "the full allowed expansion cannot meet demand"
    ),
    "optimization": (
        "nonnegative-cost best-first/Dijkstra state search over expansion, defer "
        "and split actions; every feasible state is checked against all resource "
        "hard capacities and batch adjustment ranges"
    ),
    "incremental": (
        "only bins touched by the old/new versions of changed plan items are "
        "recomputed; every other forecast bin object is copied unchanged"
    ),
    "comparison": (
        "independent full recomputation and complete per-bin, per-resource, "
        "per-bottleneck and per-scheme field comparison; no delay or sampling"
    ),
}


def _collect_issues(
    ledger_info: dict[str, Any],
    aggregation: dict[str, Any],
    plan_validation: dict[str, Any],
    forecast: dict[str, Any],
    extra_issues: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    ledger_issues = list(ledger_info.get("issues", []))
    history_issues = list(aggregation.get("issues", []))
    plan_issues = list(plan_validation.get("issues", []))
    forecast_issues = list(forecast.get("issues", []))
    all_issues = (
        ledger_issues
        + history_issues
        + plan_issues
        + forecast_issues
        + list(extra_issues or [])
    )
    by_code: dict[str, int] = {}
    for item in all_issues:
        by_code[item["code"]] = by_code.get(item["code"], 0) + 1
    errors = [
        item
        for item in all_issues
        if item.get("severity") == "error"
    ]
    return {
        "ledger": ledger_issues,
        "history": history_issues,
        "plan": plan_issues,
        "forecast": forecast_issues,
        "change": list(extra_issues or []),
        "all": all_issues,
        "by_code": dict(sorted(by_code.items())),
        "error_count": len(errors),
        "warning_count": len(all_issues) - len(errors),
        "evaluation_scope": (
            "all structurally valid resources, history batches and plan buckets "
            "continue to be evaluated; recoverable invalid items are skipped or "
            "evaluated through the documented fallback"
        ),
    }


def _summary(
    ledger_info: dict[str, Any],
    plan_validation: dict[str, Any],
    forecast: dict[str, Any],
    optimization: dict[str, Any],
    issues: dict[str, Any],
) -> dict[str, Any]:
    primary = forecast.get("primary_bottleneck")
    recommended = (
        optimization.get("schemes", [None])[0]
        if optimization.get("schemes")
        else None
    )
    bottleneck_resources = [
        item["resource_id"]
        for item in forecast.get("resource_summaries", [])
        if item.get("is_bottleneck")
    ]
    return {
        "inventory_resource_count": len(ledger_info.get("inventory", [])),
        "capacity_resource_count": len(
            ledger_info.get("capacity_resources", [])
        ),
        "input_plan_batch_count": plan_validation.get("input_batch_count", 0),
        "valid_plan_batch_count": plan_validation.get("valid_batch_count", 0),
        "invalid_plan_batch_count": (
            plan_validation.get("input_batch_count", 0)
            - plan_validation.get("valid_batch_count", 0)
        ),
        "deficit_bucket_count": len(forecast.get("all_bottleneck_bins", [])),
        "bottleneck_resource_count": len(bottleneck_resources),
        "bottleneck_resources": sorted(bottleneck_resources),
        "primary_bottleneck": copy.deepcopy(primary),
        "first_expected_depletion": (
            {
                "week": primary["week"],
                "slot": primary["slot"],
                "resource_id": primary["resource_id"],
                "kind": primary["kind"],
            }
            if primary
            else None
        ),
        "recommended_scheme": (
            {
                "scheme_id": recommended["scheme_id"],
                "total_cost": recommended["total_cost"],
                "cost_breakdown": recommended["cost_breakdown"],
                "action_count": len(recommended.get("actions", [])),
            }
            if recommended
            else None
        ),
        "issue_error_count": issues["error_count"],
        "issue_warning_count": issues["warning_count"],
    }


def evaluate_data(
    ledger: dict[str, Any],
    history: dict[str, Any],
    plan: dict[str, Any],
    costs: dict[str, Any],
    *,
    mode: str = "full",
) -> dict[str, Any]:
    ledger_info = validate_ledger(ledger)
    aggregation = aggregate_history(history, ledger_info)
    models = model_by_type(aggregation)
    plan_validation = validate_plan(plan, ledger_info, models)
    forecast = forecast_plan(
        ledger_info,
        aggregation,
        plan_validation,
    )
    optimization = optimize_schemes(ledger_info, plan_validation, costs)
    issues = _collect_issues(
        ledger_info, aggregation, plan_validation, forecast
    )
    return {
        "schema_version": 1,
        "run_metadata": {
            "mode": mode,
            "independent_full_recompute": mode == "full_recompute",
            "seed": ledger.get("seed"),
            "cycle_id": plan.get("cycle_id"),
            "deterministic": True,
        },
        "methodology": copy.deepcopy(METHODOLOGY),
        "ledger_validation": {
            "inventory": ledger_info["inventory"],
            "resource_count": len(ledger_info["inventory"]),
            "capacity_resource_count": len(ledger_info["capacity_resources"]),
            "experiment_types": ledger_info["experiment_types"],
            "batch_size_bands": ledger_info["batch_size_bands"],
            "issues": ledger_info["issues"],
        },
        "history_aggregation": {
            "metric_definition": aggregation["metric_definition"],
            "edge_batch_policy": aggregation["edge_batch_policy"],
            "bins": aggregation["bins"],
            "type_size_band_statistics": aggregation[
                "type_size_band_statistics"
            ],
            "type_size_band_summary": aggregation[
                "type_size_band_summary"
            ],
            "models": aggregation["models"],
            "valid_history_batch_count": aggregation[
                "valid_history_batch_count"
            ],
            "input_history_batch_count": aggregation[
                "input_history_batch_count"
            ],
            "issues": aggregation["issues"],
        },
        "plan_validation": plan_validation,
        "plan": copy.deepcopy(plan),
        "forecast": forecast,
        "optimization": optimization,
        "input_validation": issues,
        "summary": _summary(
            ledger_info, plan_validation, forecast, optimization, issues
        ),
    }


def apply_change_request(
    plan: dict[str, Any],
    change: dict[str, Any],
) -> dict[str, Any]:
    changed = copy.deepcopy(plan)
    batches = changed.get("batches")
    if not isinstance(batches, list):
        batches = []
        changed["batches"] = batches
    issues: list[dict[str, Any]] = []
    operations = change.get("operations")
    if not isinstance(operations, list):
        issues.append(
            {
                "code": "CHANGE_OPERATIONS_INVALID",
                "severity": "error",
                "message": "change.operations 必须是数组",
                "source": "change",
                "path": "operations",
                "locator": {"change_id": change.get("change_id")},
                "impact": "没有批次变更被应用",
                "recoverable": True,
            }
        )
        operations = []
    changed_ids: set[str] = set()
    added_ids: list[str] = []
    removed_ids: list[str] = []
    for index, operation in enumerate(operations):
        path = f"operations[{index}]"
        if not isinstance(operation, dict):
            issues.append(
                {
                    "code": "CHANGE_OPERATION_NOT_OBJECT",
                    "severity": "error",
                    "message": "变更操作不是对象",
                    "source": "change",
                    "path": path,
                    "locator": {"entry_index": index},
                    "impact": "该操作被跳过",
                    "recoverable": True,
                }
            )
            continue
        op = str(operation.get("op") or "")
        if op == "update":
            plan_id = str(operation.get("plan_id") or "")
            target = next(
                (item for item in batches if item.get("plan_id") == plan_id),
                None,
            )
            if target is None:
                issues.append(
                    {
                        "code": "CHANGE_PLAN_NOT_FOUND",
                        "severity": "error",
                        "message": f"待更新计划 {plan_id} 不存在",
                        "source": "change",
                        "path": f"{path}.plan_id",
                        "locator": {"plan_id": plan_id, "entry_index": index},
                        "impact": "该操作被跳过；其他变更继续",
                        "recoverable": True,
                    }
                )
                continue
            values = operation.get("set")
            if not isinstance(values, dict):
                issues.append(
                    {
                        "code": "CHANGE_UPDATE_SET_INVALID",
                        "severity": "error",
                        "message": "update.set 必须是对象",
                        "source": "change",
                        "path": f"{path}.set",
                        "locator": {"plan_id": plan_id},
                        "impact": "该操作被跳过",
                        "recoverable": True,
                    }
                )
                continue
            for field, value in values.items():
                if field not in {
                    "type_id",
                    "week",
                    "slot",
                    "batch_size",
                    "duration_minutes",
                    "adjustment",
                }:
                    issues.append(
                        {
                            "code": "CHANGE_UPDATE_FIELD_NOT_ALLOWED",
                            "severity": "warning",
                            "message": f"字段 {field} 不允许通过变更声明修改，已忽略",
                            "source": "change",
                            "path": f"{path}.set.{field}",
                            "locator": {"plan_id": plan_id, "field": field},
                            "impact": "忽略该字段，其他字段继续",
                            "recoverable": True,
                        }
                    )
                    continue
                target[field] = copy.deepcopy(value)
            changed_ids.add(plan_id)
        elif op == "remove":
            plan_id = str(operation.get("plan_id") or "")
            match_index = next(
                (
                    idx
                    for idx, item in enumerate(batches)
                    if item.get("plan_id") == plan_id
                ),
                None,
            )
            if match_index is None:
                issues.append(
                    {
                        "code": "CHANGE_PLAN_NOT_FOUND",
                        "severity": "error",
                        "message": f"待删除计划 {plan_id} 不存在",
                        "source": "change",
                        "path": f"{path}.plan_id",
                        "locator": {"plan_id": plan_id, "entry_index": index},
                        "impact": "该操作被跳过；其他变更继续",
                        "recoverable": True,
                    }
                )
                continue
            batches.pop(match_index)
            changed_ids.add(plan_id)
            removed_ids.append(plan_id)
        elif op in {"add_batch", "add_parallel_class"}:
            if op == "add_batch":
                batch = operation.get("batch")
                if not isinstance(batch, dict):
                    issues.append(
                        {
                            "code": "CHANGE_BATCH_INVALID",
                            "severity": "error",
                            "message": "add_batch.batch 必须是对象",
                            "source": "change",
                            "path": f"{path}.batch",
                            "locator": {"entry_index": index},
                            "impact": "该操作被跳过",
                            "recoverable": True,
                        }
                    )
                    continue
                new_batch = copy.deepcopy(batch)
            else:
                source_id = str(operation.get("source_plan_id") or "")
                source = next(
                    (
                        item
                        for item in batches
                        if item.get("plan_id") == source_id
                    ),
                    None,
                )
                if source is None:
                    issues.append(
                        {
                            "code": "CHANGE_PLAN_NOT_FOUND",
                            "severity": "error",
                            "message": f"并行班源计划 {source_id} 不存在",
                            "source": "change",
                            "path": f"{path}.source_plan_id",
                            "locator": {
                                "plan_id": source_id,
                                "entry_index": index,
                            },
                            "impact": "该新增并行班被跳过；其他变更继续",
                            "recoverable": True,
                        }
                    )
                    continue
                new_batch = copy.deepcopy(source)
                new_batch["plan_id"] = str(
                    operation.get("new_plan_id")
                    or f"{source_id}-PARALLEL-{index + 1}"
                )
                for field in ("week", "slot", "batch_size", "duration_minutes"):
                    if field in operation:
                        new_batch[field] = copy.deepcopy(operation[field])
                if "adjustment" in operation:
                    new_batch["adjustment"] = copy.deepcopy(
                        operation["adjustment"]
                    )
            new_id = str(new_batch.get("plan_id") or "")
            if not new_id:
                issues.append(
                    {
                        "code": "CHANGE_NEW_PLAN_ID_MISSING",
                        "severity": "error",
                        "message": "新增批次缺少 plan_id",
                        "source": "change",
                        "path": path,
                        "locator": {"entry_index": index},
                        "impact": "该新增批次被跳过",
                        "recoverable": True,
                    }
                )
                continue
            if any(item.get("plan_id") == new_id for item in batches):
                issues.append(
                    {
                        "code": "CHANGE_DUPLICATE_PLAN_ID",
                        "severity": "error",
                        "message": f"新增计划 ID {new_id} 已存在",
                        "source": "change",
                        "path": path,
                        "locator": {"plan_id": new_id, "entry_index": index},
                        "impact": "该新增批次被跳过",
                        "recoverable": True,
                    }
                )
                continue
            batches.append(new_batch)
            changed_ids.add(new_id)
            added_ids.append(new_id)
        elif op == "move":
            plan_id = str(operation.get("plan_id") or "")
            target = next(
                (item for item in batches if item.get("plan_id") == plan_id),
                None,
            )
            if target is None:
                issues.append(
                    {
                        "code": "CHANGE_PLAN_NOT_FOUND",
                        "severity": "error",
                        "message": f"待移动计划 {plan_id} 不存在",
                        "source": "change",
                        "path": f"{path}.plan_id",
                        "locator": {"plan_id": plan_id, "entry_index": index},
                        "impact": "该操作被跳过；其他变更继续",
                        "recoverable": True,
                    }
                )
                continue
            if "week" in operation:
                target["week"] = operation["week"]
            if "slot" in operation:
                target["slot"] = operation["slot"]
            changed_ids.add(plan_id)
        else:
            issues.append(
                {
                    "code": "CHANGE_OPERATION_UNKNOWN",
                    "severity": "error",
                    "message": f"未知变更操作 {op!r}",
                    "source": "change",
                    "path": f"{path}.op",
                    "locator": {"entry_index": index, "op": op},
                    "impact": "该操作被跳过；其他变更继续",
                    "recoverable": True,
                }
            )
    changed["batches"] = sorted(
        batches,
        key=lambda item: str(item.get("plan_id")),
    )
    return {
        "changed_plan": changed,
        "issues": issues,
        "changed_plan_ids": sorted(changed_ids),
        "added_plan_ids": sorted(added_ids),
        "removed_plan_ids": sorted(removed_ids),
        "operation_count": len(operations),
    }


def _batch_bins(
    batch: dict[str, Any],
    ledger_info: dict[str, Any],
) -> set[tuple[int, str]]:
    allocations, _ = allocate_batch_duration(
        batch["week"],
        batch["slot"],
        batch["duration_minutes"],
        {
            "teaching_weeks": ledger_info["teaching_weeks"],
            "daily_slots": ledger_info["daily_slots"],
        },
    )
    return {
        (int(allocation["week"]), str(allocation["slot"]))
        for allocation in allocations
    }


def affected_bins_for_change(
    old_validation: dict[str, Any],
    new_validation: dict[str, Any],
    changed_ids: list[str],
    ledger_info: dict[str, Any],
) -> dict[str, Any]:
    changed_set = set(changed_ids)
    result: set[tuple[int, str]] = set()
    old_hits: list[dict[str, Any]] = []
    new_hits: list[dict[str, Any]] = []
    for batch in old_validation.get("valid_batches", []):
        if batch["plan_id"] in changed_set:
            bins = _batch_bins(batch, ledger_info)
            result |= bins
            old_hits.append(
                {
                    "plan_id": batch["plan_id"],
                    "type_id": batch["type_id"],
                    "bins": sorted(bins, key=lambda key: (key[0], key[1])),
                }
            )
    for batch in new_validation.get("valid_batches", []):
        if batch["plan_id"] in changed_set:
            bins = _batch_bins(batch, ledger_info)
            result |= bins
            new_hits.append(
                {
                    "plan_id": batch["plan_id"],
                    "type_id": batch["type_id"],
                    "bins": sorted(bins, key=lambda key: (key[0], key[1])),
                }
            )
    slots = sorted(
        result,
        key=lambda key: (
            key[0],
            next(
                (
                    index
                    for index, slot in enumerate(ledger_info["daily_slots"])
                    if str(slot["id"]) == key[1]
                ),
                999,
            ),
        ),
    )
    return {
        "affected_bin_keys": slots,
        "old_changed_batches": old_hits,
        "new_changed_batches": new_hits,
        "affected_resource_ids": sorted(
            {
                resource_id
                for hit in old_hits + new_hits
                for resource_id in _hit_resource_ids(hit, ledger_info)
            }
        ),
    }


def _hit_resource_ids(
    hit: dict[str, Any],
    ledger_info: dict[str, Any],
) -> list[str]:
    type_info = ledger_info["type_by_id"].get(hit["type_id"])
    if not type_info:
        return []
    route = type_info.get("route") or {}
    return [
        str(resource_id)
        for resource_id in (
            route.get("compute_node_id"),
            route.get("storage_volume_id"),
        )
        if resource_id
    ]


def incremental_evaluate(
    baseline: dict[str, Any],
    ledger: dict[str, Any],
    history: dict[str, Any],
    original_plan: dict[str, Any],
    costs: dict[str, Any],
    change: dict[str, Any],
) -> dict[str, Any]:
    ledger_info = validate_ledger(ledger)
    models = {
        model["type_id"]: model
        for model in baseline["history_aggregation"]["models"]
    }
    old_validation = validate_plan(original_plan, ledger_info, models)
    change_result = apply_change_request(original_plan, change)
    changed_plan = change_result["changed_plan"]
    new_validation = validate_plan(changed_plan, ledger_info, models)
    affected = affected_bins_for_change(
        old_validation,
        new_validation,
        change_result["changed_plan_ids"],
        ledger_info,
    )
    affected_keys = {
        (item[0], item[1]) for item in affected["affected_bin_keys"]
    }
    changed_forecast = forecast_plan(
        ledger_info,
        baseline["history_aggregation"],
        new_validation,
        bin_filter=affected_keys,
        capacity_additions=baseline["forecast"].get("capacity_additions"),
    )
    baseline_bins = {
        (item["week"], item["slot"]): item
        for item in baseline["forecast"]["bins"]
    }
    changed_bins = {
        (item["week"], item["slot"]): item
        for item in changed_forecast["bins"]
    }
    merged_bins: list[dict[str, Any]] = []
    recomputed_bin_records: list[dict[str, Any]] = []
    reused_bin_records: list[dict[str, Any]] = []
    slot_order = {
        str(slot["id"]): index
        for index, slot in enumerate(ledger_info["daily_slots"])
    }
    for key, baseline_bin in baseline_bins.items():
        if key in affected_keys:
            merged = copy.deepcopy(changed_bins[key])
            recomputed_bin_records.append(
                {
                    "week": key[0],
                    "slot": key[1],
                    "baseline_hash": canonical_hash(baseline_bin),
                    "incremental_hash": canonical_hash(merged),
                }
            )
        else:
            merged = copy.deepcopy(baseline_bin)
            reused_bin_records.append(
                {
                    "week": key[0],
                    "slot": key[1],
                    "hash": canonical_hash(merged),
                }
            )
        merged_bins.append(merged)
    merged_bins.sort(
        key=lambda item: (item["week"], slot_order.get(item["slot"], 999))
    )
    summary_forecast = summarize_forecast_bins(ledger_info, merged_bins)
    forecast_merged = {
        "schema_version": 1,
        "bins": merged_bins,
        **summary_forecast,
        "capacity_additions": baseline["forecast"].get(
            "capacity_additions", {}
        ),
        "issues": changed_forecast["issues"],
    }
    optimization = optimize_schemes(ledger_info, new_validation, costs)
    issues = _collect_issues(
        ledger_info,
        baseline["history_aggregation"],
        new_validation,
        forecast_merged,
        extra_issues=change_result["issues"],
    )
    forecast_hash = canonical_hash(merged_bins)
    return {
        "schema_version": 1,
        "run_metadata": {
            "mode": "incremental",
            "independent_full_recompute": False,
            "seed": ledger.get("seed"),
            "cycle_id": changed_plan.get("cycle_id"),
            "change_id": change.get("change_id"),
            "deterministic": True,
        },
        "methodology": copy.deepcopy(METHODOLOGY),
        "ledger_validation": {
            "inventory": ledger_info["inventory"],
            "resource_count": len(ledger_info["inventory"]),
            "capacity_resource_count": len(ledger_info["capacity_resources"]),
            "experiment_types": ledger_info["experiment_types"],
            "batch_size_bands": ledger_info["batch_size_bands"],
            "issues": ledger_info["issues"],
        },
        "history_aggregation": {
            "metric_definition": baseline["history_aggregation"][
                "metric_definition"
            ],
            "edge_batch_policy": baseline["history_aggregation"][
                "edge_batch_policy"
            ],
            "bins": baseline["history_aggregation"]["bins"],
            "type_size_band_statistics": baseline["history_aggregation"][
                "type_size_band_statistics"
            ],
            "type_size_band_summary": baseline["history_aggregation"][
                "type_size_band_summary"
            ],
            "models": baseline["history_aggregation"]["models"],
            "valid_history_batch_count": baseline["history_aggregation"][
                "valid_history_batch_count"
            ],
            "input_history_batch_count": baseline["history_aggregation"][
                "input_history_batch_count"
            ],
            "issues": baseline["history_aggregation"].get("issues", []),
        },
        "plan_validation": new_validation,
        "plan": changed_plan,
        "change": {
            "change_id": change.get("change_id"),
            "description": change.get("description"),
            "operations": change.get("operations", []),
            "result": {
                key: value
                for key, value in change_result.items()
                if key not in {"changed_plan"}
            },
        },
        "affected_scope": {
            **affected,
            "recomputed_bin_count": len(recomputed_bin_records),
            "reused_bin_count": len(reused_bin_records),
            "recomputed_bins": recomputed_bin_records,
            "reused_bins": reused_bin_records,
            "forecast_bins_hash": forecast_hash,
        },
        "forecast": forecast_merged,
        "optimization": optimization,
        "input_validation": issues,
        "summary": _summary(
            ledger_info, new_validation, forecast_merged, optimization, issues
        ),
        "incremental_invariant": {
            "unaffected_bins_copied": True,
            "recomputed_only_affected": True,
            "unaffected_bin_count": len(reused_bin_records),
            "recomputed_bin_count": len(recomputed_bin_records),
        },
    }


RESOURCE_COMPARE_FIELDS = [
    "demand",
    "spec_capacity",
    "effective_capacity",
    "hard_capacity",
    "margin",
    "deficit",
    "hard_margin",
    "hard_deficit",
    "status",
    "binding_constraint",
]

SUMMARY_COMPARE_FIELDS = [
    "spec_capacity",
    "expansion_capacity",
    "hard_capacity",
    "peak_demand",
    "max_deficit",
    "max_hard_deficit",
    "is_bottleneck",
    "expected_depletion_bin",
    "binding_constraint_at_peak",
    "constraint_verdict",
]


def _difference(
    area: str,
    locator: dict[str, Any],
    field: str,
    incremental_value: Any,
    full_value: Any,
) -> dict[str, Any]:
    return {
        "area": area,
        "locator": locator,
        "field": field,
        "incremental": incremental_value,
        "full_recompute": full_value,
    }


def compare_results(
    incremental: dict[str, Any],
    full_recompute: dict[str, Any],
) -> dict[str, Any]:
    if incremental.get("run_metadata", {}).get("mode") != "incremental":
        raise ValueError("compare requires an incremental result")
    if (
        full_recompute.get("run_metadata", {}).get("mode")
        != "full_recompute"
    ):
        raise ValueError("compare requires a full_recompute result")
    differences: list[dict[str, Any]] = []
    incremental_bins = {
        (item["week"], item["slot"]): item
        for item in incremental["forecast"]["bins"]
    }
    full_bins = {
        (item["week"], item["slot"]): item
        for item in full_recompute["forecast"]["bins"]
    }
    all_keys = sorted(set(incremental_bins) | set(full_bins))
    compared_resource_cells = 0
    for key in all_keys:
        inc_bin = incremental_bins.get(key)
        full_bin = full_bins.get(key)
        locator = {"week": key[0], "slot": key[1]}
        if inc_bin is None or full_bin is None:
            differences.append(
                _difference(
                    "bucket_presence",
                    locator,
                    "present",
                    inc_bin is not None,
                    full_bin is not None,
                )
            )
            continue
        for field in ("totals",):
            if inc_bin.get(field) != full_bin.get(field):
                differences.append(
                    _difference(
                        "bucket_totals",
                        locator,
                        field,
                        inc_bin.get(field),
                        full_bin.get(field),
                    )
                )
        inc_resources = {
            item["resource_id"]: item for item in inc_bin["resources"]
        }
        full_resources = {
            item["resource_id"]: item for item in full_bin["resources"]
        }
        for resource_id in sorted(set(inc_resources) | set(full_resources)):
            compared_resource_cells += 1
            resource_locator = {**locator, "resource_id": resource_id}
            inc_resource = inc_resources.get(resource_id)
            full_resource = full_resources.get(resource_id)
            if inc_resource is None or full_resource is None:
                differences.append(
                    _difference(
                        "resource_presence",
                        resource_locator,
                        "present",
                        inc_resource is not None,
                        full_resource is not None,
                    )
                )
                continue
            for field in RESOURCE_COMPARE_FIELDS:
                if inc_resource.get(field) != full_resource.get(field):
                    differences.append(
                        _difference(
                            "resource",
                            resource_locator,
                            field,
                            inc_resource.get(field),
                            full_resource.get(field),
                        )
                    )
        if inc_bin.get("batches") != full_bin.get("batches"):
            differences.append(
                _difference(
                    "bucket_batches",
                    locator,
                    "batches",
                    inc_bin.get("batches"),
                    full_bin.get("batches"),
                )
            )

    inc_summaries = {
        item["resource_id"]: item
        for item in incremental["forecast"].get("resource_summaries", [])
    }
    full_summaries = {
        item["resource_id"]: item
        for item in full_recompute["forecast"].get("resource_summaries", [])
    }
    for resource_id in sorted(set(inc_summaries) | set(full_summaries)):
        inc_summary = inc_summaries.get(resource_id)
        full_summary = full_summaries.get(resource_id)
        locator = {"resource_id": resource_id}
        if inc_summary is None or full_summary is None:
            differences.append(
                _difference(
                    "resource_summary_presence",
                    locator,
                    "present",
                    inc_summary is not None,
                    full_summary is not None,
                )
            )
            continue
        for field in SUMMARY_COMPARE_FIELDS:
            if inc_summary.get(field) != full_summary.get(field):
                differences.append(
                    _difference(
                        "resource_summary",
                        locator,
                        field,
                        inc_summary.get(field),
                        full_summary.get(field),
                    )
                )

    if incremental["forecast"].get("bottleneck_events") != full_recompute[
        "forecast"
    ].get("bottleneck_events"):
        differences.append(
            _difference(
                "bottleneck",
                {"scope": "all_buckets"},
                "bottleneck_events",
                incremental["forecast"].get("bottleneck_events"),
                full_recompute["forecast"].get("bottleneck_events"),
            )
        )
    if incremental["forecast"].get("all_bottleneck_bins") != full_recompute[
        "forecast"
    ].get("all_bottleneck_bins"):
        differences.append(
            _difference(
                "bottleneck",
                {"scope": "all_buckets"},
                "all_bottleneck_bins",
                incremental["forecast"].get("all_bottleneck_bins"),
                full_recompute["forecast"].get("all_bottleneck_bins"),
            )
        )
    if incremental["forecast"].get("primary_bottleneck") != full_recompute[
        "forecast"
    ].get("primary_bottleneck"):
        differences.append(
            _difference(
                "bottleneck",
                {"scope": "primary"},
                "primary_bottleneck",
                incremental["forecast"].get("primary_bottleneck"),
                full_recompute["forecast"].get("primary_bottleneck"),
            )
        )

    inc_schemes = incremental.get("optimization", {}).get("schemes", [])
    full_schemes = full_recompute.get("optimization", {}).get("schemes", [])
    scheme_count = max(len(inc_schemes), len(full_schemes))
    for index in range(scheme_count):
        inc_scheme = inc_schemes[index] if index < len(inc_schemes) else None
        full_scheme = full_schemes[index] if index < len(full_schemes) else None
        locator = {
            "scheme_rank": index + 1,
            "scheme_id": (
                (inc_scheme or full_scheme or {}).get("scheme_id")
            ),
        }
        if inc_scheme is None or full_scheme is None:
            differences.append(
                _difference(
                    "scheme_presence",
                    locator,
                    "present",
                    inc_scheme is not None,
                    full_scheme is not None,
                )
            )
            continue
        for field in (
            "scheme_id",
            "total_cost",
            "cost_breakdown",
            "actions",
            "remaining_bottleneck_count",
            "remaining_hard_capacity_violation_count",
        ):
            if inc_scheme.get(field) != full_scheme.get(field):
                differences.append(
                    _difference(
                        "scheme",
                        locator,
                        field,
                        inc_scheme.get(field),
                        full_scheme.get(field),
                    )
                )

    compared_buckets = len(all_keys)
    compared_summaries = len(set(inc_summaries) | set(full_summaries))
    return {
        "schema_version": 1,
        "comparison_type": "incremental_vs_independent_full_recompute",
        "identical": not differences,
        "differences": differences,
        "coverage": {
            "comparison_is_complete": True,
            "sampling_used": False,
            "deferred_comparison_used": False,
            "bucket_count": compared_buckets,
            "resource_cell_count": compared_resource_cells,
            "resource_summary_count": compared_summaries,
            "scheme_count": scheme_count,
            "resource_fields_compared": RESOURCE_COMPARE_FIELDS,
            "resource_summary_fields_compared": SUMMARY_COMPARE_FIELDS,
        },
        "affected_scope": {
            "recomputed_bin_count": incremental.get(
                "affected_scope", {}
            ).get("recomputed_bin_count"),
            "reused_bin_count": incremental.get(
                "affected_scope", {}
            ).get("reused_bin_count"),
            "affected_bin_keys": incremental.get(
                "affected_scope", {}
            ).get("affected_bin_keys"),
        },
    }


def full_recompute_change(
    ledger: dict[str, Any],
    history: dict[str, Any],
    original_plan: dict[str, Any],
    costs: dict[str, Any],
    change: dict[str, Any],
) -> dict[str, Any]:
    change_result = apply_change_request(original_plan, change)
    result = evaluate_data(
        ledger,
        history,
        change_result["changed_plan"],
        costs,
        mode="full_recompute",
    )
    result["change"] = {
        "change_id": change.get("change_id"),
        "description": change.get("description"),
        "operations": change.get("operations", []),
        "result": {
            key: value
            for key, value in change_result.items()
            if key not in {"changed_plan"}
        },
    }
    return result


def run_demo(output_dir: str | Path, seed: int = 20261130) -> dict[str, Any]:
    from .generator import generate_samples

    output_root = Path(output_dir)
    data_dir = output_root / "data"
    generate_samples(data_dir, seed)
    ledger = load_json(data_dir / "ledger.json")
    history = load_json(data_dir / "history.json")
    plan = load_json(data_dir / "plan.json")
    costs = load_json(data_dir / "costs.json")
    change = load_json(data_dir / "change_request.json")

    baseline = evaluate_data(ledger, history, plan, costs, mode="baseline")
    save_json(output_root / "baseline.json", baseline)
    incremental = incremental_evaluate(
        baseline,
        ledger,
        history,
        plan,
        costs,
        change,
    )
    save_json(output_root / "incremental.json", incremental)
    full_result = full_recompute_change(
        ledger,
        history,
        plan,
        costs,
        change,
    )
    save_json(output_root / "full_recompute.json", full_result)
    comparison = compare_results(incremental, full_result)
    save_json(output_root / "comparison.json", comparison)

    demo_summary = {
        "schema_version": 1,
        "seed": seed,
        "output_dir": str(output_root),
        "baseline_primary_bottleneck": baseline["summary"][
            "primary_bottleneck"
        ],
        "baseline_recommended_scheme": baseline["summary"][
            "recommended_scheme"
        ],
        "incremental_primary_bottleneck": incremental["summary"][
            "primary_bottleneck"
        ],
        "incremental_recommended_scheme": incremental["summary"][
            "recommended_scheme"
        ],
        "affected_scope": {
            "recomputed_bin_count": incremental["affected_scope"][
                "recomputed_bin_count"
            ],
            "reused_bin_count": incremental["affected_scope"][
                "reused_bin_count"
            ],
        },
        "comparison_identical": comparison["identical"],
        "comparison_difference_count": len(comparison["differences"]),
        "comparison_coverage": comparison["coverage"],
        "input_issue_codes": baseline["input_validation"]["by_code"],
        "artifacts": {
            "data": str(data_dir),
            "baseline": str(output_root / "baseline.json"),
            "incremental": str(output_root / "incremental.json"),
            "full_recompute": str(output_root / "full_recompute.json"),
            "comparison": str(output_root / "comparison.json"),
        },
    }
    save_json(output_root / "demo_summary.json", demo_summary)
    return demo_summary
