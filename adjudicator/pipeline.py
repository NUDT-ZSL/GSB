"""End-to-end analysis, distribution switching and replay entry points."""

from __future__ import annotations

import os
import tempfile

from .config import load_aggregation_spec, load_detection_config
from .consistency import compare_group_maps, verify_truth
from .generator import generate_dataset
from .hash_path import run_hash_aggregation
from .planner import (
    build_selection_comparisons,
    compare_estimate_to_actual,
    estimate_operator,
)
from .sort_path import run_sort_aggregation
from .storage import (
    config_fingerprint,
    finalize_storage,
    prepare_spec_storage,
    replay_spec,
)
from .summary import compute_summary


def _path_spill_summary(
    selected_operator: str, sort_report: dict, hash_report: dict
) -> dict:
    return {
        "selected_operator": selected_operator,
        "sort_spill_records": sort_report["spill_records"],
        "hash_spill_records": hash_report["spill_records"],
        "selected_operator_spill_records": (
            sort_report["spill_records"]
            if selected_operator == "sort"
            else hash_report["spill_records"]
        ),
    }


def _run_core(detection, spec, root: str) -> dict:
    generated = generate_dataset(detection, spec)
    summary = compute_summary(
        generated.records,
        spec.group_key_mode,
        detection.head_group_fraction_percent,
    )
    selection = estimate_operator(summary, spec.memory_budget)
    selection_comparison = build_selection_comparisons(
        summary, spec.memory_budget
    )

    sort_result = run_sort_aggregation(generated.records, spec, root)
    hash_result = run_hash_aggregation(generated.records, spec, root)

    consistency = compare_group_maps(
        sort_result.groups,
        hash_result.groups,
        "sort",
        "hash",
        spec.group_key_mode,
    )
    truth_sort = verify_truth(
        sort_result.groups,
        generated.truth,
        "sort",
        spec.group_key_mode,
    )
    truth_hash = verify_truth(
        hash_result.groups,
        generated.truth,
        "hash",
        spec.group_key_mode,
    )
    truth_verification = {
        "sort": truth_sort,
        "hash": truth_hash,
        "all_paths_match_truth": truth_sort["matches_truth"]
        and truth_hash["matches_truth"],
        "truth_group_count": len(generated.truth),
    }
    estimate_vs_actual = compare_estimate_to_actual(
        selection, sort_result.report, hash_result.report, summary
    )

    sort_payload = {
        "sort_segment_count": sort_result.report["sort_segment_count"],
        "initial_run_count": sort_result.report["initial_run_count"],
        "merge_pass_count": sort_result.report["merge_pass_count"],
        "spill_records": sort_result.report["spill_records"],
        "spill_bytes": sort_result.report["spill_bytes"],
        "disk_records_total": sort_result.report["disk_records_total"],
        "disk_bytes_total": sort_result.report["disk_bytes_total"],
        "group_count": sort_result.report["group_count"],
        "run_ledger": sort_result.run_ledger,
        "merge_ledger": sort_result.merge_ledger,
        "per_group_landing": sort_result.per_group_landing,
    }
    hash_payload = {
        "partition_count": hash_result.report["partition_count"],
        "spill_chain_total": hash_result.report["spill_chain_total"],
        "spill_segment_count": hash_result.report["spill_segment_count"],
        "segment_count": hash_result.report["segment_count"],
        "spill_records": hash_result.report["spill_records"],
        "spill_bytes": hash_result.report["spill_bytes"],
        "tail_records": hash_result.report["tail_records"],
        "partitions_with_spills": hash_result.report["partitions_with_spills"],
        "group_count": hash_result.report["group_count"],
        "partition_ledger": hash_result.report["partition_ledger"],
        "segment_manifest": hash_result.segment_manifest,
        "per_group_landing": hash_result.per_group_landing,
    }
    report = {
        "ok": True,
        "code": "OK",
        "dataset_id": detection.dataset_id,
        "spec_id": spec.spec_id,
        "group_key_mode": spec.group_key_mode,
        "record_count": len(generated.records),
        "seed": detection.seed,
        "detection_config": detection.as_dict(),
        "aggregation_spec": spec.as_dict(),
        "summary": summary,
        "selected_operator": selection["selected_operator"],
        "selected_reason": selection["selected_reason"],
        "operator_selection": selection,
        "operator_comparison": selection_comparison,
        "sort_aggregation": sort_payload,
        "hash_aggregation": hash_payload,
        "consistency": consistency,
        "truth_verification": truth_verification,
        "estimate_vs_actual": estimate_vs_actual,
    }
    return {
        "report": report,
        "sort_result": sort_result,
        "hash_result": hash_result,
        "truth": generated.truth,
        "summary": summary,
        "selection": selection,
    }


def run_analysis(
    detection_config_path: str,
    aggregation_spec_path: str,
    storage_dir: str,
) -> dict:
    detection = load_detection_config(detection_config_path)
    spec = load_aggregation_spec(aggregation_spec_path)
    root = prepare_spec_storage(storage_dir, spec.spec_id)
    core = _run_core(detection, spec, root)
    report = core["report"]
    finalize_storage(
        root,
        storage_dir,
        detection,
        spec,
        core["truth"],
        core["summary"],
        report,
    )
    report["storage"] = {
        "spec_id": spec.spec_id,
        "directory": os.path.join(storage_dir, spec.spec_id).replace(os.sep, "/"),
        "manifest": os.path.join(
            storage_dir, spec.spec_id, "manifest.json"
        ).replace(os.sep, "/"),
    }
    return report


def replay(storage_dir: str, spec_id: str) -> dict:
    return replay_spec(storage_dir, spec_id)


def _compact_run_view(core: dict) -> dict:
    report = core["report"]
    selected = report["selected_operator"]
    return {
        "dataset_id": report["dataset_id"],
        "summary": report["summary"],
        "selected_operator": selected,
        "selected_reason": report["selected_reason"],
        "operator_selection": core["selection"],
        "actual_spill": {
            "sort_spill_records": report["sort_aggregation"]["spill_records"],
            "hash_spill_records": report["hash_aggregation"]["spill_records"],
            "selected_operator_spill_records": (
                report["sort_aggregation"]["spill_records"]
                if selected == "sort"
                else report["hash_aggregation"]["spill_records"]
            ),
        },
        "consistency": report["consistency"],
        "truth_verification": report["truth_verification"],
        "estimate_vs_actual": report["estimate_vs_actual"],
    }


def _summary_delta(before: dict, after: dict) -> list:
    fields = [
        "record_count",
        "group_key_cardinality",
        "mean_records_per_group",
        "max_records_per_group",
        "head_group_ratio_ppm",
        "group_key_total_bytes",
        "mean_group_key_bytes",
    ]
    result = []
    for field in fields:
        before_value = before[field]
        after_value = after[field]
        result.append(
            {
                "summary_item": field,
                "before": before_value,
                "after": after_value,
                "delta": after_value - before_value,
                "changed": before_value != after_value,
            }
        )
    return result


def compare_distributions(
    before_detection_config_path: str,
    after_detection_config_path: str,
    aggregation_spec_path: str,
) -> dict:
    before_detection = load_detection_config(before_detection_config_path)
    after_detection = load_detection_config(after_detection_config_path)
    spec = load_aggregation_spec(aggregation_spec_path)

    with tempfile.TemporaryDirectory(prefix="adjudicator-compare-") as temp_root:
        before_root = os.path.join(temp_root, "before")
        after_root = os.path.join(temp_root, "after")
        os.makedirs(before_root, exist_ok=True)
        os.makedirs(after_root, exist_ok=True)
        before_core = _run_core(before_detection, spec, before_root)
        after_core = _run_core(after_detection, spec, after_root)

    before_view = _compact_run_view(before_core)
    after_view = _compact_run_view(after_core)
    before_operator = before_view["selected_operator"]
    after_operator = after_view["selected_operator"]
    switched = before_operator != after_operator
    metrics = _summary_delta(before_view["summary"], after_view["summary"])
    changed_metrics = [item for item in metrics if item["changed"]]

    if switched:
        if any(
            item["summary_item"] == "head_group_ratio_ppm"
            and item["changed"]
            for item in metrics
        ):
            primary_trigger = "head_group_ratio_ppm"
        elif any(
            item["summary_item"] == "max_records_per_group"
            and item["changed"]
            for item in metrics
        ):
            primary_trigger = "max_records_per_group"
        else:
            primary_trigger = "group_key_cardinality"
        unchanged_basis = None
    else:
        primary_trigger = (
            "max_records_per_group"
            if after_view["summary"]["max_records_per_group"]
            != before_view["summary"]["max_records_per_group"]
            else "head_group_ratio_ppm"
        )
        unchanged_basis = (
            f"{after_operator} remains selected after redistribution: "
            f"sort total_cost={after_view['operator_selection']['sort_cost']['total_cost']}, "
            f"hash total_cost={after_view['operator_selection']['hash_cost']['total_cost']}; "
            "the integer cost ordering did not cross over"
        )

    after_estimate_vs_actual = after_view["estimate_vs_actual"]
    after_selected_actual = after_view["actual_spill"][
        "selected_operator_spill_records"
    ]
    after_selected_estimate = (
        after_view["operator_selection"]["sort_cost"]["spill_records"]
        if after_operator == "sort"
        else after_view["operator_selection"]["hash_cost"]["spill_records"]
    )

    return {
        "ok": True,
        "code": "OK",
        "spec_id": spec.spec_id,
        "group_key_mode": spec.group_key_mode,
        "before": before_view,
        "after": after_view,
        "operator_switch": {
            "before_selected_operator": before_operator,
            "after_selected_operator": after_operator,
            "switched": switched,
            "primary_trigger_summary_item": primary_trigger,
            "trigger_metrics": changed_metrics,
            "all_metric_deltas": metrics,
            "unchanged_basis": unchanged_basis,
        },
        "remeasurement_against_estimate": {
            "selected_operator_after_redistribution": after_operator,
            "estimated_selected_path_spill_records": after_selected_estimate,
            "actual_selected_path_spill_records": after_selected_actual,
            "delta_records": after_selected_actual - after_selected_estimate,
            "estimate_vs_actual": after_estimate_vs_actual,
            "deviation_summary_item": after_estimate_vs_actual["hash"][
                "summary_item"
            ],
        },
    }
