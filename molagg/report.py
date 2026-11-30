from __future__ import annotations

import json
import math
import time
from itertools import permutations
from pathlib import Path
from typing import Any, Iterable, Sequence

import numpy as np

from .kernel import (
    AggregationResult,
    BucketPlan,
    NodeAggregation,
    PlanResult,
    aggregate_with_plan,
    aggregation_fingerprint,
    build_bucket_plan,
    full_precision_settings,
    naive_reference,
)
from .schema import Catalog, GraphRecord, ScalarId, load_catalog, stable_id_key


def _vector(value: np.ndarray | Iterable[float]) -> list[float]:
    return [float(component) for component in np.asarray(value, dtype=np.float64)]


def _error_metrics(
    candidate: dict[ScalarId, np.ndarray],
    reference: dict[ScalarId, np.ndarray],
    tolerance: float,
) -> tuple[dict[str, object], dict[ScalarId, dict[str, float | bool]]]:
    all_nodes = sorted(set(candidate) | set(reference), key=stable_id_key)
    mismatches: list[dict[str, object]] = []
    per_node: dict[ScalarId, dict[str, float | bool]] = {}
    maximum_absolute = 0.0
    maximum_relative = 0.0
    for node_id in all_nodes:
        if node_id not in candidate or node_id not in reference:
            mismatches.append(
                {
                    "node_id": node_id,
                    "reason": "missing_from_candidate" if node_id not in candidate else "missing_from_reference",
                }
            )
            per_node[node_id] = {
                "abs_error": 1.0e308,
                "relative_error": 1.0e308,
                "consistent": False,
            }
            continue
        candidate_array = np.asarray(candidate[node_id], dtype=np.float64)
        reference_array = np.asarray(reference[node_id], dtype=np.float64)
        if candidate_array.shape != reference_array.shape:
            mismatches.append({"node_id": node_id, "reason": "feature_dimension_mismatch"})
            per_node[node_id] = {
                "abs_error": 1.0e308,
                "relative_error": 1.0e308,
                "consistent": False,
            }
            continue
        differences = np.abs(candidate_array - reference_array)
        absolute = float(np.max(differences)) if differences.size else 0.0
        denominator = np.maximum(
            np.maximum(np.abs(reference_array), np.abs(candidate_array)),
            1.0e-15,
        )
        relative = float(np.max(differences / denominator)) if differences.size else 0.0
        consistent = bool(absolute <= tolerance)
        maximum_absolute = max(maximum_absolute, absolute)
        maximum_relative = max(maximum_relative, relative)
        per_node[node_id] = {
            "abs_error": absolute,
            "relative_error": relative,
            "consistent": consistent,
        }
        if not consistent:
            mismatches.append(
                {
                    "node_id": node_id,
                    "abs_error": absolute,
                    "relative_error": relative,
                }
            )
    return (
        {
            "node_count": len(all_nodes),
            "max_abs_error": maximum_absolute,
            "max_relative_error": maximum_relative,
            "tolerance": tolerance,
            "inconsistent_node_count": len(mismatches),
            "inconsistent_nodes": mismatches,
            "passed": not mismatches,
        },
        per_node,
    )


def _result_values(result: AggregationResult) -> dict[ScalarId, np.ndarray]:
    return {node_id: node.aggregate for node_id, node in result.nodes.items()}


def _determinism_checks(
    graph: GraphRecord,
    plan: PlanResult,
    selected: AggregationResult,
    full_baseline: dict[ScalarId, np.ndarray],
    *,
    low_precision: bool,
) -> dict[str, object]:
    baseline = _result_values(selected)
    tolerance = graph.settings.tolerance
    repeat_fingerprints = [aggregation_fingerprint(baseline)]
    repeat_metrics: list[dict[str, object]] = []
    for _ in range(2):
        repeated = aggregate_with_plan(
            graph,
            plan,
            precision=graph.precision,
            low_precision=low_precision,
            full_baseline=full_baseline,
        )
        repeated_values = _result_values(repeated)
        repeat_fingerprints.append(aggregation_fingerprint(repeated_values))
        metrics, _ = _error_metrics(repeated_values, baseline, tolerance)
        repeat_metrics.append(metrics)

    bucket_order_checks: list[dict[str, object]] = []
    for order_tuple in permutations(plan.bucket_order):
        order = list(order_tuple)
        if order == plan.bucket_order:
            continue
        reordered_result = aggregate_with_plan(
            graph,
            plan,
            precision=graph.precision,
            low_precision=low_precision,
            bucket_order=order,
            full_baseline=full_baseline,
        )
        reordered_values = _result_values(reordered_result)
        metrics, _ = _error_metrics(reordered_values, baseline, tolerance)
        bucket_order_checks.append(
            {
                "order": order,
                "fingerprint": aggregation_fingerprint(reordered_values),
                "comparison": metrics,
            }
        )

    return {
        "tolerance": tolerance,
        "repeats": {
            "run_count": 3,
            "fingerprints": repeat_fingerprints,
            "all_fingerprints_equal": len(set(repeat_fingerprints)) == 1,
            "comparisons": repeat_metrics,
        },
        "bucket_orders": {
            "baseline_order": plan.bucket_order,
            "alternate_order_count": len(bucket_order_checks),
            "checks": bucket_order_checks,
            "all_alternate_orders_consistent": all(
                bool(check["comparison"]["passed"]) for check in bucket_order_checks
            ),
        },
        "passed": (
            len(set(repeat_fingerprints)) == 1
            and all(bool(metric["passed"]) for metric in repeat_metrics)
            and all(bool(check["comparison"]["passed"]) for check in bucket_order_checks)
        ),
    }


def _node_payload(
    graph: GraphRecord,
    node: NodeAggregation,
    full_node: NodeAggregation,
    reference: np.ndarray,
    reference_metrics: dict[str, float | bool],
) -> dict[str, object]:
    quantization = dict(node.quantization)
    if quantization:
        reference_deviation = float(np.max(np.abs(node.aggregate - reference)))
        quantization["max_abs_deviation_vs_naive_reference"] = reference_deviation
        quantization["within_declared_rounding_bound_vs_naive_reference"] = bool(
            quantization["saturation_events"] == 0
            and reference_deviation
            <= float(quantization["theoretical_rounding_error_bound"]) + 1.0e-15
        )
    return {
        "node_id": node.node_id,
        "degree": node.degree,
        "bucket": node.bucket,
        "aggregate": _vector(node.aggregate),
        "aggregate_full_precision": _vector(full_node.aggregate),
        "naive_reference": _vector(reference),
        "neighborhood": {
            "raw_adjacency_items": node.raw_adjacency_items,
            "logical_neighbor_items": node.neighborhood_items,
            "edge_feature_fetches": node.edge_feature_fetches,
        },
        "flags": {
            "empty_neighborhood": node.empty_neighborhood,
            "empty_contribution_applied": node.empty_contribution_applied,
            "self_loop": {
                "present": node.self_loop_present,
                "unit_count": node.self_loop_units,
                "coefficient": graph.settings.self_loop_coefficient,
                "contribution_before_quantization": _vector(node.self_loop_contribution),
            },
            "duplicates": {
                "present": node.duplicate_present,
                "logical_neighbor_count": node.duplicate_units,
                "edge_ids": list(node.duplicate_edge_ids),
                "policy": graph.settings.duplicate_policy,
            },
        },
        "reference_comparison": reference_metrics,
        "low_precision": quantization,
    }


def _graph_payload(
    graph: GraphRecord,
    plan: PlanResult,
    full: AggregationResult,
    selected: AggregationResult,
    low: AggregationResult | None,
    reference: dict[ScalarId, np.ndarray],
) -> dict[str, object]:
    full_values = _result_values(full)
    selected_values = _result_values(selected)
    full_reference, full_node_metrics = _error_metrics(
        full_values,
        reference,
        graph.settings.tolerance,
    )
    selected_reference, _ = _error_metrics(
        selected_values,
        reference,
        graph.settings.tolerance,
    )
    low_reference = None
    if low is not None:
        low_reference, _ = _error_metrics(
            _result_values(low),
            reference,
            graph.settings.tolerance,
        )
    determinism = _determinism_checks(
        graph,
        plan,
        selected,
        full_values,
        low_precision=selected.mode == "low",
    )
    node_payloads = []
    for node_id in graph.sorted_node_ids():
        node_payloads.append(
            _node_payload(
                graph,
                selected.nodes[node_id],
                full.nodes[node_id],
                reference[node_id],
                full_node_metrics[node_id],
            )
        )
    low_summary: dict[str, object] | None = None
    if low is not None:
        saturated_nodes = [
            {
                "node_id": node_id,
                "saturation_events": node.quantization["saturation_events"],
                "saturated_components": node.quantization["saturated_components"],
                "max_abs_deviation_vs_full_precision": node.quantization[
                    "max_abs_deviation_vs_full_precision"
                ],
            }
            for node_id, node in sorted(low.nodes.items(), key=lambda item: stable_id_key(item[0]))
            if node.quantization["saturation_events"] > 0
        ]
        unsaturated = [
            node.quantization
            for node in low.nodes.values()
            if node.quantization["saturation_events"] == 0
        ]
        low_summary = {
            "fraction_bits": graph.precision.fraction_bits,
            "quantum": graph.precision.quantum,
            "compensated_sum": graph.precision.compensated_sum,
            "accumulator_limit": graph.precision.accumulator_limit,
            "max_abs_deviation_vs_full_precision": low.max_abs_deviation_vs_full,
            "max_abs_deviation_vs_full_precision_unsaturated": max(
                (
                    float(item["max_abs_deviation_vs_full_precision"])
                    for item in unsaturated
                ),
                default=0.0,
            ),
            "max_abs_deviation_vs_full_precision_saturated": max(
                (
                    float(item["max_abs_deviation_vs_full_precision"])
                    for item in saturated_nodes
                ),
                default=0.0,
            ),
            "max_theoretical_rounding_error_bound": max(
                (float(item["theoretical_rounding_error_bound"]) for item in unsaturated),
                default=0.0,
            ),
            "unsaturated_node_count": len(unsaturated),
            "unsaturated_nodes_within_bound": sum(
                1 for item in unsaturated if item["within_rounding_bound"]
            ),
            "all_unsaturated_nodes_within_bound": all(
                bool(item["within_rounding_bound"]) for item in unsaturated
            ),
            "saturation_event_count": low.saturation_events,
            "saturated_component_count": low.saturated_components,
            "saturated_nodes": saturated_nodes,
            "max_abs_deviation_vs_naive_reference": (
                0.0 if low_reference is None else float(low_reference["max_abs_error"])
            ),
            "saturation_policy": (
                "The fixed-point rounding bound applies to unsaturated nodes. "
                "Saturated nodes are reported separately because clipping is outside "
                "the additive rounding model."
            ),
            "naive_reference_comparison": low_reference,
        }
    return {
        "molecule_id": graph.graph_id,
        "name": graph.name,
        "status": "ok",
        "validation": {
            "valid": True,
            "errors": graph.errors,
            "warnings": graph.warnings,
            "duplicate_findings": graph.duplicate_findings,
        },
        "config": {
            "neighbor_feature_scale": graph.settings.neighbor_feature_scale,
            "self_loop_coefficient": graph.settings.self_loop_coefficient,
            "duplicate_policy": graph.settings.duplicate_policy,
            "tolerance": graph.settings.tolerance,
            "precision_mode": graph.precision.mode,
            "empty_neighborhood_contribution": _vector(
                np.asarray(graph.precision.empty_neighborhood_contribution, dtype=np.float64)
            ),
        },
        "buckets": [plan.buckets[name].stats for name in plan.bucket_order],
        "nodes": node_payloads,
        "summary": {
            "node_count": len(graph.nodes),
            "edge_count": len(graph.edges),
            "logical_neighborhood_items": selected.scan_items,
            "raw_adjacency_items": selected.raw_adjacency_items,
            "empty_neighborhood_node_count": sum(
                1 for node in selected.nodes.values() if node.empty_neighborhood
            ),
            "self_loop_node_count": sum(
                1 for node in selected.nodes.values() if node.self_loop_present
            ),
            "duplicate_edge_node_count": sum(
                1 for node in selected.nodes.values() if node.duplicate_present
            ),
            "reference_comparison_full_precision": full_reference,
            "reference_comparison_selected_mode": selected_reference,
            "low_precision": low_summary,
            "determinism": determinism,
            "timing_and_allocations": {
                "bucket_build_seconds": plan.elapsed_seconds,
                "full_precision_aggregation_seconds": full.elapsed_seconds,
                "selected_aggregation_seconds": selected.elapsed_seconds,
                "selected_accumulator_allocations": selected.accumulator_allocations,
            },
        },
    }


def _invalid_graph_payload(graph: GraphRecord) -> dict[str, object]:
    return {
        "molecule_id": graph.graph_id,
        "name": graph.name,
        "status": "rejected" if not graph.valid else "unexpectedly_valid",
        "validation": {
            "valid": False,
            "errors": graph.errors,
            "warnings": graph.warnings,
            "duplicate_findings": graph.duplicate_findings,
        },
    }


def _batch_determinism(
    catalog: Catalog,
    baseline: dict[tuple[str, ScalarId], np.ndarray],
) -> dict[str, object]:
    valid_graphs = sorted(
        (graph for graph in catalog.graphs if graph.valid),
        key=lambda graph: graph.graph_id,
    )
    results: list[dict[str, object]] = []
    max_batch = len(valid_graphs)
    batch_sizes = [1, 2, 3, max_batch]
    for batch_size in sorted(set(size for size in batch_sizes if 1 <= size <= max_batch)):
        values: dict[tuple[str, ScalarId], np.ndarray] = {}
        for start in range(0, len(valid_graphs), batch_size):
            chunk = valid_graphs[start : start + batch_size]
            for graph in chunk:
                plan = build_bucket_plan(graph)
                full = aggregate_with_plan(
                    graph,
                    plan,
                    precision=full_precision_settings(graph),
                )
                if graph.precision.mode == "low":
                    selected = aggregate_with_plan(
                        graph,
                        plan,
                        precision=graph.precision,
                        low_precision=True,
                        full_baseline=_result_values(full),
                    )
                else:
                    selected = full
                for node_id, node in selected.nodes.items():
                    values[(graph.graph_id, node_id)] = node.aggregate
        tolerance = min(
            (graph.settings.tolerance for graph in valid_graphs),
            default=catalog.settings.tolerance,
        )
        comparison, _ = _error_metrics(values, baseline, tolerance)
        results.append(
            {
                "batch_size": batch_size,
                "batch_count": math.ceil(len(valid_graphs) / batch_size),
                "comparison": comparison,
            }
        )
    return {
        "molecule_count": len(valid_graphs),
        "batch_sizes_tested": [entry["batch_size"] for entry in results],
        "runs": results,
        "passed": all(bool(entry["comparison"]["passed"]) for entry in results),
    }


def _rebuild_payload(
    catalog: Catalog,
    graph_payloads: dict[str, dict[str, object]],
    plans: dict[str, PlanResult],
    full_results: dict[str, AggregationResult],
) -> list[dict[str, object]]:
    output: list[dict[str, object]] = []
    for pair in catalog.update_pairs:
        if not isinstance(pair, dict):
            continue
        before_id = str(pair.get("before"))
        after_id = str(pair.get("after"))
        before = catalog.graph_by_id(before_id)
        after = catalog.graph_by_id(after_id)
        if not before.valid or not after.valid:
            output.append(
                {
                    "description": pair.get("description", ""),
                    "before": before_id,
                    "after": after_id,
                    "status": "skipped_invalid_graph",
                }
            )
            continue
        before_plan = plans[before_id]
        full_after = full_results[after_id]
        selected_mode = after.precision.mode
        fresh_after = aggregate_with_plan(
            after,
            build_bucket_plan(after),
            precision=after.precision,
            low_precision=selected_mode == "low",
            full_baseline=_result_values(full_after),
        )
        stale_after = aggregate_with_plan(
            after,
            before_plan,
            precision=after.precision,
            low_precision=selected_mode == "low",
            full_baseline=_result_values(full_after),
        )
        fresh_rebuild = build_bucket_plan(after)
        deviation, _ = _error_metrics(
            _result_values(stale_after),
            _result_values(fresh_after),
            after.settings.tolerance,
        )
        fresh_bucket = {node_id: node.bucket for node_id, node in fresh_after.nodes.items()}
        stale_bucket = {node_id: node.bucket for node_id, node in stale_after.nodes.items()}
        moved = [
            {
                "node_id": node_id,
                "old_bucket": stale_bucket.get(node_id),
                "new_bucket": fresh_bucket[node_id],
            }
            for node_id in sorted(fresh_bucket, key=stable_id_key)
            if stale_bucket.get(node_id) != fresh_bucket[node_id]
        ]
        rebuild_seconds = fresh_rebuild.elapsed_seconds
        aggregation_seconds = fresh_after.elapsed_seconds
        output.append(
            {
                "description": pair.get("description", ""),
                "before": before_id,
                "after": after_id,
                "status": "ok",
                "bucket_rebuild_seconds": rebuild_seconds,
                "fresh_aggregation_seconds": aggregation_seconds,
                "bucket_rebuild_ratio": (
                    rebuild_seconds / (rebuild_seconds + aggregation_seconds)
                    if rebuild_seconds + aggregation_seconds > 0
                    else 0.0
                ),
                "fresh_neighborhood_scan_items": fresh_after.scan_items,
                "stale_neighborhood_scan_items": stale_after.scan_items,
                "fresh_accumulator_allocations": fresh_after.accumulator_allocations,
                "stale_accumulator_allocations": stale_after.accumulator_allocations,
                "nodes_moved_between_buckets": moved,
                "before_bucket_stats": graph_payloads[before_id]["buckets"],
                "after_bucket_stats": graph_payloads[after_id]["buckets"],
                "stale_plan_deviation": deviation,
                "stale_plan_is_incorrect": not bool(deviation["passed"]),
            }
        )
    return output


def _validation_fixture_payload(path: str | Path | None) -> dict[str, object]:
    if path is None:
        return {"provided": False}
    fixture_path = Path(path)
    if not fixture_path.exists():
        return {"provided": False, "reason": f"{fixture_path} does not exist"}
    catalog = load_catalog(fixture_path)
    graphs = [_invalid_graph_payload(graph) for graph in catalog.graphs]
    code_counts: dict[str, int] = {}
    for graph in graphs:
        for error in graph["validation"]["errors"]:
            code_counts[error["code"]] = code_counts.get(error["code"], 0) + 1
    return {
        "provided": True,
        "path": str(fixture_path),
        "graphs": graphs,
        "summary": {
            "graph_count": len(graphs),
            "rejected_graph_count": sum(1 for graph in graphs if graph["status"] == "rejected"),
            "all_invalid_graphs_rejected": all(graph["status"] == "rejected" for graph in graphs),
            "error_code_counts": dict(sorted(code_counts.items())),
        },
    }


def build_report(
    samples_path: str | Path,
    *,
    invalid_samples_path: str | Path | None = None,
) -> dict[str, object]:
    wall_started = time.perf_counter()
    catalog = load_catalog(samples_path)
    graph_payloads: list[dict[str, object]] = []
    payload_by_id: dict[str, dict[str, object]] = {}
    plans: dict[str, PlanResult] = {}
    full_results: dict[str, AggregationResult] = {}
    baseline_for_batches: dict[tuple[str, ScalarId], np.ndarray] = {}
    selected_runs: list[AggregationResult] = []
    full_runs: list[AggregationResult] = []
    rebuild_seconds = 0.0

    for graph in sorted(catalog.graphs, key=lambda item: item.graph_id):
        if not graph.valid:
            payload = _invalid_graph_payload(graph)
            graph_payloads.append(payload)
            payload_by_id[graph.graph_id] = payload
            continue
        plan = build_bucket_plan(graph)
        plans[graph.graph_id] = plan
        rebuild_seconds += plan.elapsed_seconds
        full = aggregate_with_plan(
            graph,
            plan,
            precision=full_precision_settings(graph),
        )
        full_results[graph.graph_id] = full
        full_runs.append(full)
        if graph.precision.mode == "low":
            selected = aggregate_with_plan(
                graph,
                plan,
                precision=graph.precision,
                low_precision=True,
                full_baseline=_result_values(full),
            )
            low = selected
        else:
            selected = full
            low = None
        selected_runs.append(selected)
        reference = naive_reference(graph)
        payload = _graph_payload(graph, plan, full, selected, low, reference)
        graph_payloads.append(payload)
        payload_by_id[graph.graph_id] = payload
        for node_id, node in selected.nodes.items():
            baseline_for_batches[(graph.graph_id, node_id)] = node.aggregate

    batch_check = _batch_determinism(catalog, baseline_for_batches)
    selected_seconds = sum(result.elapsed_seconds for result in selected_runs)
    selected_allocations = sum(result.accumulator_allocations for result in selected_runs)
    scan_items = sum(result.scan_items for result in selected_runs)
    raw_items = sum(result.raw_adjacency_items for result in selected_runs)
    edge_fetches = sum(result.edge_feature_fetches for result in selected_runs)
    run_accounting = {
        "scope": "one full catalog aggregation in each graph's selected precision mode",
        "valid_graph_count": sum(1 for graph in catalog.graphs if graph.valid),
        "bucket_rebuild_seconds": rebuild_seconds,
        "aggregation_seconds": selected_seconds,
        "bucket_rebuild_ratio": (
            rebuild_seconds / (rebuild_seconds + selected_seconds)
            if rebuild_seconds + selected_seconds > 0
            else 0.0
        ),
        "neighborhood_scan_items": scan_items,
        "raw_adjacency_items": raw_items,
        "edge_feature_fetches": edge_fetches,
        "accumulator_allocations": selected_allocations,
        "full_precision_accumulator_allocations": sum(
            result.accumulator_allocations for result in full_runs
        ),
        "materialized_message_matrix": False,
        "single_pass_fused_scan": True,
    }
    rebuild_accounting = _rebuild_payload(catalog, payload_by_id, plans, full_results)
    all_determinism_passed = all(
        bool(payload["summary"]["determinism"]["passed"])
        for payload in graph_payloads
        if payload["status"] == "ok"
    ) and bool(batch_check["passed"])
    all_reference_passed = all(
        bool(payload["summary"]["reference_comparison_full_precision"]["passed"])
        for payload in graph_payloads
        if payload["status"] == "ok"
    )
    low_summaries = [
        payload["summary"]["low_precision"]
        for payload in graph_payloads
        if payload["status"] == "ok" and payload["summary"]["low_precision"] is not None
    ]
    global_validation = {
        "catalog_errors": catalog.errors,
        "graph_count": len(catalog.graphs),
        "valid_graph_count": sum(1 for graph in catalog.graphs if graph.valid),
        "rejected_graph_count": sum(1 for graph in catalog.graphs if not graph.valid),
        "all_sample_graphs_valid": all(graph.valid for graph in catalog.graphs),
        "warning_count": sum(len(graph.warnings) for graph in catalog.graphs),
        "duplicate_finding_count": sum(len(graph.duplicate_findings) for graph in catalog.graphs),
    }
    validation_fixture = _validation_fixture_payload(invalid_samples_path)
    low_precision_global = {
        "graphs_in_low_precision": len(low_summaries),
        "all_unsaturated_nodes_within_declared_bound": all(
            bool(summary["all_unsaturated_nodes_within_bound"]) for summary in low_summaries
        ),
        "unsaturated_node_count": sum(
            int(summary["unsaturated_node_count"]) for summary in low_summaries
        ),
        "max_theoretical_rounding_error_bound": max(
            (
                float(summary["max_theoretical_rounding_error_bound"])
                for summary in low_summaries
            ),
            default=0.0,
        ),
        "total_saturation_events": sum(
            int(summary["saturation_event_count"]) for summary in low_summaries
        ),
        "max_abs_deviation_vs_full_precision": max(
            (float(summary["max_abs_deviation_vs_full_precision"]) for summary in low_summaries),
            default=0.0,
        ),
        "max_abs_deviation_vs_full_precision_unsaturated": max(
            (
                float(summary["max_abs_deviation_vs_full_precision_unsaturated"])
                for summary in low_summaries
            ),
            default=0.0,
        ),
        "max_abs_deviation_vs_full_precision_saturated": max(
            (
                float(summary["max_abs_deviation_vs_full_precision_saturated"])
                for summary in low_summaries
            ),
            default=0.0,
        ),
        "max_abs_deviation_vs_naive_reference": max(
            (float(summary["max_abs_deviation_vs_naive_reference"]) for summary in low_summaries),
            default=0.0,
        ),
        "saturated_node_count": sum(
            len(summary["saturated_nodes"]) for summary in low_summaries
        ),
    }
    explanations = {
        "single_pass_fusion": (
            "For each node the kernel initializes one accumulator, scans that node's "
            "variable-length neighborhood once, fetches each edge vector, and adds the "
            "contribution immediately. Only one feature-sized local message vector and "
            "the node accumulator exist; no complete message matrix is created."
        ),
        "ordering_contract": [
            "Node identifiers use a total scalar order independent of hash iteration.",
            "Within a bucket, nodes are ordered by (declared degree, stable node id).",
            "Within a node, adjacency is ordered by (neighbor id, edge id, original index).",
            "Merged duplicate contributions are fetched in sorted edge-id order.",
            "Bucket traversal and molecule batching change only the outer visitation order; "
            "each node's contribution sequence remains unchanged.",
            "Accumulators are node-local and never shared across buckets or molecule batches.",
        ],
        "empty_neighborhood": (
            "A node with zero adjacency items receives the configured "
            "empty_neighborhood_contribution exactly once and is marked."
        ),
        "self_loop": (
            "An edge whose endpoints are the same node is applied once in a dedicated "
            "self-loop unit, multiplied by self_loop_coefficient, and reported separately."
        ),
        "duplicate_edges": (
            "Parallel adjacency entries are grouped by neighbor. 'dedupe' keeps the "
            "lowest edge id, 'merge' reduces all parallel edge messages once, and 'error' "
            "rejects the graph with molecule/node/edge locators."
        ),
        "precision_bound": (
            "For an unsaturated node with n logical neighbor units, fixed-point inputs "
            "and accumulators contribute at most n * 2^-fraction_bits absolute error "
            "per component; an empty node uses a 0.5 * 2^-fraction_bits bound. "
            "Clipping is reported separately and is outside that additive bound."
        ),
        "rebuild": (
            "The revision demo compares a fresh bucket plan with deliberately stale "
            "bucket membership and flattened neighborhoods under the updated graph."
        ),
    }
    return {
        "schema_version": 1,
        "input": {
            "samples": str(Path(samples_path)),
            "invalid_samples": str(invalid_samples_path) if invalid_samples_path else None,
        },
        "validation": global_validation,
        "validation_fixtures": validation_fixture,
        "graphs": graph_payloads,
        "run_accounting": run_accounting,
        "rebuild_accounting": rebuild_accounting,
        "error_report": {
            "reference_comparison_passed": all_reference_passed,
            "determinism_passed": all_determinism_passed,
            "molecule_batch_determinism": batch_check,
            "low_precision": low_precision_global,
        },
        "explanations": explanations,
        "wall_seconds": time.perf_counter() - wall_started,
    }


def write_report(report: dict[str, object], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(report, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )
    return path
