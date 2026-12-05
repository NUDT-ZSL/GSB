"""Compare canonical full recomputation with incremental window accumulation."""

from __future__ import annotations

from typing import Any

from .analysis import analyze_dataset
from .budget import build_budget_ledger
from .model import WindowConfig
from .validation import validate_batch_event
from .windows import build_windows, compute_window_metrics, split_batch_across_windows


def run_incremental_analysis(dataset: dict[str, Any]) -> dict[str, Any]:
    config = WindowConfig.from_dict(dataset["config"])
    windows = build_windows(config)
    window_acc: dict[str, dict[str, int]] = {
        window["window_id"]: {"frames": 0, "failed": 0} for window in windows
    }
    batch_state: dict[str, list[dict[str, Any]]] = {}
    issues: list[dict[str, Any]] = []
    replacement_count = 0

    for index, raw in enumerate(dataset.get("batch_events", [])):
        event_raw = dict(raw) if isinstance(raw, dict) else {}
        event_raw["_source_index"] = index
        batch, issue = validate_batch_event(event_raw)
        if issue is not None:
            issues.append(issue.to_dict())
            continue
        assert batch is not None

        if batch["batch_id"] in batch_state:
            replacement_count += 1
            for old_contribution in batch_state[batch["batch_id"]]:
                accumulator = window_acc[old_contribution["window_id"]]
                accumulator["frames"] -= int(old_contribution["attributed_frames"])
                accumulator["failed"] -= int(old_contribution["attributed_failed_frames"])

        contributions = split_batch_across_windows(batch, windows)
        for contribution in contributions:
            accumulator = window_acc[contribution["window_id"]]
            accumulator["frames"] += int(contribution["attributed_frames"])
            accumulator["failed"] += int(contribution["attributed_failed_frames"])
        batch_state[batch["batch_id"]] = contributions

    contributions = [
        contribution
        for batch_contributions in batch_state.values()
        for contribution in batch_contributions
    ]
    window_rows = compute_window_metrics(windows, contributions)
    ledger, budget_summary = build_budget_ledger(window_rows, config)
    return {
        "windows": window_rows,
        "contributions": contributions,
        "ledger": ledger,
        "budget_summary": budget_summary,
        "window_acc": window_acc,
        "issues": issues,
        "replacement_count": replacement_count,
    }


def _classify_diff(scope: str, row: dict[str, Any]) -> str:
    if scope == "batch_window" and row.get("incremental_value") is None or row.get("full_value") is None:
        return "DUPLICATE_LOAD_REPLACEMENT"
    if scope in {"batch_window", "window", "budget"}:
        return "WINDOW_SPLIT_DIFFERENCE"
    return "UNKNOWN"


def reconcile_dataset(dataset: dict[str, Any]) -> dict[str, Any]:
    full = analyze_dataset(dataset, run_id="RECONCILE_FULL")
    incremental = run_incremental_analysis(dataset)
    diffs: list[dict[str, Any]] = []

    inc_batch_map = {
        (item["batch_id"], item["window_id"]): item
        for item in incremental["contributions"]
    }
    full_batch_map = {
        (item["batch_id"], item["window_id"]): item
        for item in full["contributions"]
    }
    for key in sorted(set(inc_batch_map) | set(full_batch_map)):
        inc_item = inc_batch_map.get(key)
        full_item = full_batch_map.get(key)
        for metric in ("attributed_frames", "attributed_failed_frames", "batch_window_failure_rate"):
            inc_value = None if inc_item is None else inc_item[metric]
            full_value = None if full_item is None else full_item[metric]
            if inc_value == full_value:
                continue
            difference = (
                None
                if inc_value is None or full_value is None
                else float(inc_value - full_value)
            )
            failed_like = metric in {"attributed_failed_frames", "attributed_frames"}
            material = failed_like and difference is not None and abs(difference) > 1
            diffs.append(
                {
                    "scope": "batch_window",
                    "window_id": key[1],
                    "batch_id": key[0],
                    "metric": metric,
                    "incremental_value": inc_value,
                    "full_value": full_value,
                    "difference": difference,
                    "material": material,
                    "attribution": _classify_diff("batch_window", {}),
                }
            )

    inc_window_map = {row["window_id"]: row for row in incremental["windows"]}
    full_window_map = {row["window_id"]: row for row in full["windows"]}
    for window_id in sorted(set(inc_window_map) | set(full_window_map)):
        inc_row = inc_window_map.get(window_id)
        full_row = full_window_map.get(window_id)
        for metric in ("observed_frames", "failed_frames", "failure_rate", "sli_value"):
            inc_value = None if inc_row is None else inc_row[metric]
            full_value = None if full_row is None else full_row[metric]
            if inc_value == full_value or (
                inc_value is None and full_value is None
            ):
                continue
            difference = (
                None
                if inc_value is None or full_value is None
                else float(inc_value - full_value)
            )
            material = metric in {"observed_frames", "failed_frames"} and (
                difference is not None and abs(difference) > 1
            )
            diffs.append(
                {
                    "scope": "window",
                    "window_id": window_id,
                    "batch_id": None,
                    "metric": metric,
                    "incremental_value": inc_value,
                    "full_value": full_value,
                    "difference": difference,
                    "material": material,
                    "attribution": "WINDOW_SPLIT_DIFFERENCE",
                }
            )

    inc_ledger_map = {row["window_id"]: row for row in incremental["ledger"]}
    full_ledger_map = {row["window_id"]: row for row in full["ledger"]}
    for window_id in sorted(set(inc_ledger_map) | set(full_ledger_map)):
        inc_row = inc_ledger_map.get(window_id)
        full_row = full_ledger_map.get(window_id)
        for metric in ("deduction_frames", "cumulative_consumed", "remaining_budget"):
            inc_value = None if inc_row is None else inc_row[metric]
            full_value = None if full_row is None else full_row[metric]
            if inc_value == full_value:
                continue
            difference = (
                None
                if inc_value is None or full_value is None
                else int(inc_value - full_value)
            )
            material = difference is not None and abs(difference) > 1
            diffs.append(
                {
                    "scope": "budget",
                    "window_id": window_id,
                    "batch_id": None,
                    "metric": metric,
                    "incremental_value": inc_value,
                    "full_value": full_value,
                    "difference": difference,
                    "material": material,
                    "attribution": "WINDOW_SPLIT_DIFFERENCE",
                }
            )

    raw_phase_times = [
        event.get("logical_time")
        for event in dataset.get("phase_events", [])
        if isinstance(event, dict)
    ]
    phase_order_sorted = raw_phase_times == sorted(raw_phase_times)
    phase_order_note = (
        "PHASE_EVENT_ORDER_SORTED_BY_LOGICAL_TIME"
        if phase_order_sorted
        else "PHASE_EVENT_ORDER_REORDERED_BY_LOGICAL_TIME"
    )

    material_diffs = [diff for diff in diffs if diff["material"]]
    passed = not material_diffs
    if not passed:
        for diff in material_diffs:
            if diff["scope"] == "budget" and diff["metric"] == "cumulative_consumed":
                diff["attribution"] = "WINDOW_SPLIT_DIFFERENCE"

    return {
        "passed": passed,
        "compared_batch_window_rows": len(full["contributions"]),
        "compared_windows": len(full["windows"]),
        "diff_count": len(diffs),
        "material_diff_count": len(material_diffs),
        "diffs": diffs,
        "phase_order_audit": phase_order_note,
        "duplicate_replacement_count_incremental": incremental["replacement_count"],
        "canonical_version_trace": full["load_traces"],
        "conclusion": (
            "比对通过：全量重算与逐窗口增量累计在 SLI、累计消耗和剩余预算上一致"
            if passed
            else "比对失败：存在超过一个失败帧的差异，需按归因清单排查"
        ),
    }
