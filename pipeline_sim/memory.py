"""Per-stage memory accounting and over-limit adjustment suggestions."""

from __future__ import annotations

import math
from fractions import Fraction
from typing import Any

from .errors import EXIT_INVALID, PipelineError, issue
from .model import layer_ids_for_range, plan_layer_entries, validate_plan


def stage_compute_units(project: dict[str, Any], plan: dict[str, Any], stage_index: int) -> int:
    return sum(layer["compute_units"] for layer in plan_layer_entries(project, plan, stage_index))


def stage_duration_units(project: dict[str, Any], plan: dict[str, Any], stage_index: int) -> int:
    """Convert layer compute units into integral time using node compute weight."""

    nodes = {node["id"]: node for node in project["nodes"]}
    node = nodes[plan["node_ids"][stage_index]]
    raw_units = stage_compute_units(project, plan, stage_index)
    weight = Fraction(str(node["compute_weight"]))
    return max(1, math.ceil(Fraction(raw_units, 1) / weight))


def _boundary_edges(
    project: dict[str, Any],
    ranges: list[list[int]],
    stage_index: int,
) -> list[dict[str, Any]]:
    """Return direct dependencies from this stage into the following stage."""

    if stage_index >= len(ranges) - 1:
        return []
    current_start, current_end = ranges[stage_index]
    next_start, next_end = ranges[stage_index + 1]
    current_layers = project["layers"][current_start : current_end + 1]
    next_layers = project["layers"][next_start : next_end + 1]
    layers_by_id = {layer["id"]: layer for layer in current_layers}
    seen_sources: set[str] = set()
    edges: list[dict[str, Any]] = []
    for target in next_layers:
        predecessor = target.get("predecessor")
        source = layers_by_id.get(predecessor)
        if source is None or source["id"] in seen_sources:
            continue
        seen_sources.add(source["id"])
        edges.append(
            {
                "from_layer_id": source["id"],
                "to_layer_id": target["id"],
                "activation_bytes_per_microbatch": source["activation_bytes"],
            }
        )
    return edges


def _stage_memory(
    project: dict[str, Any],
    ranges: list[list[int]],
    stage_index: int,
    node_id: str,
    microbatch_count: int,
) -> dict[str, Any]:
    start, end = ranges[stage_index]
    layers = project["layers"][start : end + 1]
    nodes = {node["id"]: node for node in project["nodes"]}
    node = nodes[node_id]
    parameter_bytes = sum(layer["param_bytes"] for layer in layers)
    activation_per_microbatch = sum(layer["activation_bytes"] for layer in layers)
    edges = _boundary_edges(project, ranges, stage_index)
    boundary_per_microbatch = sum(
        edge["activation_bytes_per_microbatch"] for edge in edges
    )
    activation_bytes = activation_per_microbatch * microbatch_count
    boundary_cache_bytes = boundary_per_microbatch * microbatch_count
    total_bytes = parameter_bytes + activation_bytes + boundary_cache_bytes
    limit = node["memory_bytes"]
    overflow = max(0, total_bytes - limit)
    for edge in edges:
        edge["resident_bytes"] = (
            edge["activation_bytes_per_microbatch"] * microbatch_count
        )
    return {
        "stage_id": f"stage-{stage_index}",
        "stage_index": stage_index,
        "node_id": node_id,
        "layer_range": [start, end],
        "layer_ids": layer_ids_for_range(project, [start, end]),
        "layer_count": len(layers),
        "compute_units": sum(layer["compute_units"] for layer in layers),
        "stage_duration_units": _duration_for_range(project, [start, end], node_id),
        "param_bytes": parameter_bytes,
        "parameter_bytes": parameter_bytes,
        "activation_per_microbatch_bytes": activation_per_microbatch,
        "activation_bytes": activation_bytes,
        "boundary_edges": edges,
        "boundary_cache_per_microbatch_bytes": boundary_per_microbatch,
        "boundary_cache_bytes": boundary_cache_bytes,
        "total_bytes": total_bytes,
        "memory_limit_bytes": limit,
        "usage_ratio": total_bytes / limit,
        "overflow_bytes": overflow,
        "overflow_ratio": overflow / limit,
        "over_limit": overflow > 0,
    }


def _duration_for_range(
    project: dict[str, Any], layer_range: list[int], node_id: str
) -> int:
    nodes = {node["id"]: node for node in project["nodes"]}
    node = nodes[node_id]
    raw_units = sum(
        layer["compute_units"]
        for layer in project["layers"][layer_range[0] : layer_range[1] + 1]
    )
    return max(1, math.ceil(Fraction(raw_units, 1) / Fraction(str(node["compute_weight"]))))


def _projected_stage_totals(
    project: dict[str, Any],
    ranges: list[list[int]],
    node_ids: list[str],
    microbatch_count: int,
) -> list[dict[str, Any]]:
    return [
        _stage_memory(project, ranges, index, node_ids[index], microbatch_count)
        for index in range(len(ranges))
    ]


def _migration_suggestion(
    project: dict[str, Any],
    plan: dict[str, Any],
    ranges: list[list[int]],
    overfull_stage: int,
    direction: str,
    microbatch_count: int,
) -> dict[str, Any] | None:
    if direction == "next" and overfull_stage >= len(ranges) - 1:
        return None
    if direction == "previous" and overfull_stage <= 0:
        return None

    node_ids = list(plan["node_ids"])
    original_ranges = [list(item) for item in ranges]
    source_length = original_ranges[overfull_stage][1] - original_ranges[overfull_stage][0] + 1
    if source_length <= 1:
        return None

    for moved_count in range(1, source_length):
        candidate = [list(item) for item in original_ranges]
        source_start, source_end = candidate[overfull_stage]
        if direction == "next":
            target_start, target_end = candidate[overfull_stage + 1]
            candidate[overfull_stage] = [source_start, source_end - moved_count]
            candidate[overfull_stage + 1] = [source_end - moved_count + 1, target_end]
            affected = [overfull_stage, overfull_stage + 1]
            target_stage = overfull_stage + 1
            moved_layers = layer_ids_for_range(
                project, [source_end - moved_count + 1, source_end]
            )
        else:
            target_start, target_end = candidate[overfull_stage - 1]
            candidate[overfull_stage] = [source_start + moved_count, source_end]
            candidate[overfull_stage - 1] = [target_start, source_start + moved_count - 1]
            affected = [overfull_stage - 1, overfull_stage]
            target_stage = overfull_stage - 1
            moved_layers = layer_ids_for_range(
                project, [source_start, source_start + moved_count - 1]
            )

        totals = _projected_stage_totals(project, candidate, node_ids, microbatch_count)
        if all(
            totals[index]["total_bytes"] <= totals[index]["memory_limit_bytes"]
            for index in range(len(totals))
        ):
            return {
                "action": "migrate_layers",
                "direction": direction,
                "stage_id": f"stage-{overfull_stage}",
                "target_stage_id": f"stage-{target_stage}",
                "moved_layer_ids": moved_layers,
                "projected_layer_ranges": candidate,
                "affected_stage_bytes": [
                    {
                        "stage_id": totals[index]["stage_id"],
                        "total_bytes": totals[index]["total_bytes"],
                        "memory_limit_bytes": totals[index]["memory_limit_bytes"],
                    }
                    for index in affected
                ],
                "description": (
                    f"Move {', '.join(moved_layers)} from stage-{overfull_stage} "
                    f"to stage-{target_stage}; every stage then fits its node limit."
                ),
            }
    return None


def _build_suggestions(
    project: dict[str, Any],
    plan: dict[str, Any],
    stages: list[dict[str, Any]],
    microbatch_count: int,
) -> list[dict[str, Any]]:
    overfull = [stage for stage in stages if stage["over_limit"]]
    if not overfull:
        return []

    suggestions: list[dict[str, Any]] = []
    max_supported_counts: list[int] = []
    migration_candidates: list[dict[str, Any]] = []
    for stage in overfull:
        per_microbatch = (
            stage["activation_per_microbatch_bytes"]
            + stage["boundary_cache_per_microbatch_bytes"]
        )
        if per_microbatch > 0:
            supported = (stage["memory_limit_bytes"] - stage["parameter_bytes"]) // per_microbatch
            max_supported_counts.append(max(0, supported))
        else:
            max_supported_counts.append(0)

        stage_index = stage["stage_index"]
        for direction in ("next", "previous"):
            candidate = _migration_suggestion(
                project,
                plan,
                plan["layer_ranges"],
                stage_index,
                direction,
                microbatch_count,
            )
            if candidate is not None:
                migration_candidates.append(candidate)

    if max_supported_counts:
        target_microbatches = min(max_supported_counts)
        if target_microbatches >= 1 and target_microbatches < microbatch_count:
            suggestions.append(
                {
                    "action": "reduce_micro_batches",
                    "current_micro_batch_count": microbatch_count,
                    "target_micro_batch_count": target_microbatches,
                    "description": (
                        f"Reduce micro-batch count from {microbatch_count} to "
                        f"{target_microbatches}; this makes every over-limit stage fit."
                    ),
                }
            )

    suggestions.extend(migration_candidates)
    if not suggestions:
        suggestions.append(
            {
                "action": "rebalance_layers",
                "description": (
                    "No single adjacent move or micro-batch reduction fits all limits. "
                    "Re-partition layers across nodes with larger memory or use more stages."
                ),
                "over_limit_stage_ids": [stage["stage_id"] for stage in overfull],
            }
        )
    return suggestions


def account_memory(
    project: dict[str, Any],
    plan: dict[str, Any],
    microbatch_count: int,
) -> dict[str, Any]:
    """Compute parameter, activation, boundary-cache, and total stage memory."""

    plan_issues = validate_plan(project, plan)
    if plan_issues:
        raise PipelineError(
            "INVALID_PLAN",
            "Cannot account memory for an invalid stage plan.",
            EXIT_INVALID,
            {"plan_id": plan.get("id"), "issues": plan_issues},
        )
    if (
        not isinstance(microbatch_count, int)
        or isinstance(microbatch_count, bool)
        or microbatch_count <= 0
    ):
        raise PipelineError(
            "INVALID_MICRO_BATCH_COUNT",
            "micro_batch_count must be a positive integer.",
            EXIT_INVALID,
            {"micro_batch_count": microbatch_count},
        )

    stages = [
        _stage_memory(
            project,
            plan["layer_ranges"],
            stage_index,
            plan["node_ids"][stage_index],
            microbatch_count,
        )
        for stage_index in range(plan["stage_count"])
    ]
    overflow_issues = [
        issue(
            "MEMORY_OVERFLOW",
            (
                f"{stage['stage_id']} exceeds {stage['node_id']} by "
                f"{stage['overflow_bytes']} bytes."
            ),
            stage_id=stage["stage_id"],
            stage_index=stage["stage_index"],
            node_id=stage["node_id"],
            total_bytes=stage["total_bytes"],
            memory_limit_bytes=stage["memory_limit_bytes"],
            overflow_bytes=stage["overflow_bytes"],
            overflow_ratio=stage["overflow_ratio"],
        )
        for stage in stages
        if stage["over_limit"]
    ]
    return {
        "plan_id": plan["id"],
        "stage_count": plan["stage_count"],
        "micro_batch_count": microbatch_count,
        "formula": (
            "total_bytes = param_bytes(alias parameter_bytes) + activation_bytes + "
            "boundary_cache_bytes; "
            "activation_bytes and boundary_cache_bytes are resident for all micro-batches"
        ),
        "stages": stages,
        "total_param_bytes": sum(stage["param_bytes"] for stage in stages),
        "total_parameter_bytes": sum(stage["parameter_bytes"] for stage in stages),
        "total_activation_bytes": sum(stage["activation_bytes"] for stage in stages),
        "total_boundary_cache_bytes": sum(
            stage["boundary_cache_bytes"] for stage in stages
        ),
        "peak_stage_bytes": max(stage["total_bytes"] for stage in stages),
        "feasible": not overflow_issues,
        "issues": overflow_issues,
        "suggestions": _build_suggestions(project, plan, stages, microbatch_count),
    }
