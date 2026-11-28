"""Project loading, schema validation, and stage-plan handling."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from .errors import EXIT_INVALID, EXIT_LOAD, PipelineError, issue
from .generator import SCHEMA_VERSION, balanced_ranges


REQUIRED_TOP_LEVEL = (
    "schema_version",
    "layers",
    "nodes",
    "stage_plans",
    "default_plan_id",
    "micro_batch_counts",
    "default_micro_batch_count",
    "train_rounds",
    "sync_overhead_units",
    "seconds_per_time_unit",
    "sample_batches",
)


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def load_project(path: str | Path) -> dict[str, Any]:
    project_path = Path(path)
    try:
        raw = project_path.read_text(encoding="utf-8")
    except OSError as exc:
        raise PipelineError(
            "PROJECT_READ_ERROR",
            f"Cannot read project file: {project_path}",
            EXIT_LOAD,
            {"path": str(project_path), "reason": str(exc)},
        ) from exc
    try:
        project = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise PipelineError(
            "PROJECT_JSON_ERROR",
            f"Project file is not valid JSON: {project_path}",
            EXIT_LOAD,
            {"path": str(project_path), "line": exc.lineno, "column": exc.colno},
        ) from exc
    if not isinstance(project, dict):
        raise PipelineError(
            "PROJECT_SCHEMA_ERROR",
            "The project root must be a JSON object.",
            EXIT_LOAD,
        )
    validate_project_core(project)
    return project


def validate_project_core(project: dict[str, Any]) -> None:
    """Validate fields shared by all commands and raise one aggregated error."""

    issues: list[dict[str, Any]] = []
    for field in REQUIRED_TOP_LEVEL:
        if field not in project:
            issues.append(issue("PROJECT_FIELD_MISSING", f"Missing field: {field}", field=field))
    if issues:
        raise PipelineError(
            "PROJECT_SCHEMA_ERROR",
            "Project schema is incomplete.",
            EXIT_LOAD,
            {"issues": issues},
        )

    if project["schema_version"] != SCHEMA_VERSION:
        issues.append(
            issue(
                "PROJECT_SCHEMA_VERSION",
                f"Unsupported schema_version: {project['schema_version']!r}",
                expected=SCHEMA_VERSION,
            )
        )

    layers = project["layers"]
    if not isinstance(layers, list) or not layers:
        issues.append(issue("PROJECT_LAYERS", "layers must be a non-empty list."))
        layers = []
    seen_layer_ids: set[str] = set()
    for position, layer in enumerate(layers):
        if not isinstance(layer, dict):
            issues.append(issue("LAYER_SCHEMA", "Each layer must be an object.", position=position))
            continue
        layer_id = layer.get("id")
        if not isinstance(layer_id, str) or not layer_id:
            issues.append(issue("LAYER_ID", "Layer id must be a non-empty string.", position=position))
        elif layer_id in seen_layer_ids:
            issues.append(issue("LAYER_ID_DUPLICATE", f"Duplicate layer id: {layer_id}", layer_id=layer_id))
        else:
            seen_layer_ids.add(layer_id)
        if layer.get("index") != position:
            issues.append(
                issue(
                    "LAYER_INDEX",
                    "Layer index must equal its zero-based list position.",
                    position=position,
                    actual=layer.get("index"),
                )
            )
        for field in ("compute_units", "param_bytes", "activation_bytes"):
            value = layer.get(field)
            if not _is_int(value) or value < 0:
                issues.append(
                    issue(
                        "LAYER_VALUE",
                        f"{field} must be a non-negative integer.",
                        layer_id=layer_id,
                        field=field,
                        actual=value,
                    )
                )
        expected_predecessor = "input" if position == 0 else layers[position - 1].get("id")
        actual_predecessor = layer.get("predecessor")
        if position == 0:
            if actual_predecessor not in (None, "input"):
                issues.append(
                    issue(
                        "LAYER_PREDECESSOR",
                        "The first layer predecessor must be 'input' or null.",
                        layer_id=layer_id,
                        actual=actual_predecessor,
                    )
                )
        elif actual_predecessor != expected_predecessor:
            issues.append(
                issue(
                    "LAYER_PREDECESSOR",
                    "Layer predecessors must form one ordered chain.",
                    layer_id=layer_id,
                    expected=expected_predecessor,
                    actual=actual_predecessor,
                )
            )

    nodes = project["nodes"]
    if not isinstance(nodes, list) or not nodes:
        issues.append(issue("PROJECT_NODES", "nodes must be a non-empty list."))
        nodes = []
    seen_node_ids: set[str] = set()
    for position, node in enumerate(nodes):
        if not isinstance(node, dict):
            issues.append(issue("NODE_SCHEMA", "Each node must be an object.", position=position))
            continue
        node_id = node.get("id")
        if not isinstance(node_id, str) or not node_id:
            issues.append(issue("NODE_ID", "Node id must be a non-empty string.", position=position))
        elif node_id in seen_node_ids:
            issues.append(issue("NODE_ID_DUPLICATE", f"Duplicate node id: {node_id}", node_id=node_id))
        else:
            seen_node_ids.add(node_id)
        memory_bytes = node.get("memory_bytes")
        if not _is_int(memory_bytes) or memory_bytes <= 0:
            issues.append(
                issue(
                    "NODE_MEMORY",
                    "Node memory_bytes must be a positive integer.",
                    node_id=node_id,
                    actual=memory_bytes,
                )
            )
        compute_weight = node.get("compute_weight")
        if not _is_number(compute_weight) or compute_weight <= 0:
            issues.append(
                issue(
                    "NODE_COMPUTE_WEIGHT",
                    "Node compute_weight must be a positive number.",
                    node_id=node_id,
                    actual=compute_weight,
                )
            )

    plans = project["stage_plans"]
    if not isinstance(plans, list) or not plans:
        issues.append(issue("PROJECT_PLANS", "stage_plans must be a non-empty list."))
        plans = []
    seen_plan_ids: set[str] = set()
    for position, plan in enumerate(plans):
        if not isinstance(plan, dict):
            issues.append(issue("PLAN_SCHEMA", "Each stage plan must be an object.", position=position))
            continue
        plan_id = plan.get("id")
        if not isinstance(plan_id, str) or not plan_id:
            issues.append(issue("PLAN_ID", "Plan id must be a non-empty string.", position=position))
        elif plan_id in seen_plan_ids:
            issues.append(issue("PLAN_ID_DUPLICATE", f"Duplicate plan id: {plan_id}", plan_id=plan_id))
        else:
            seen_plan_ids.add(plan_id)

    if project["default_plan_id"] not in seen_plan_ids:
        issues.append(
            issue(
                "DEFAULT_PLAN_NOT_FOUND",
                "default_plan_id does not identify a stage plan.",
                default_plan_id=project["default_plan_id"],
            )
        )

    micro_batch_counts = project["micro_batch_counts"]
    if not isinstance(micro_batch_counts, list) or not micro_batch_counts:
        issues.append(issue("MICRO_BATCH_COUNTS", "micro_batch_counts must be a non-empty list."))
        micro_batch_counts = []
    else:
        for value in micro_batch_counts:
            if not _is_int(value) or value <= 0:
                issues.append(
                    issue(
                        "MICRO_BATCH_COUNT",
                        "Every micro-batch count must be a positive integer.",
                        actual=value,
                    )
                )
        if len(set(micro_batch_counts)) != len(micro_batch_counts):
            issues.append(issue("MICRO_BATCH_COUNT_DUPLICATE", "micro_batch_counts contains duplicates."))
    default_micro_batches = project["default_micro_batch_count"]
    if not _is_int(default_micro_batches) or default_micro_batches <= 0:
        issues.append(
            issue(
                "DEFAULT_MICRO_BATCH_COUNT",
                "default_micro_batch_count must be a positive integer.",
            )
        )
    elif default_micro_batches not in micro_batch_counts:
        issues.append(
            issue(
                "DEFAULT_MICRO_BATCH_COUNT",
                "default_micro_batch_count must be included in micro_batch_counts.",
            )
        )

    train_rounds = project["train_rounds"]
    if not _is_int(train_rounds) or train_rounds <= 0:
        issues.append(issue("TRAIN_ROUNDS", "train_rounds must be a positive integer."))
        train_rounds = 0
    sync_units = project["sync_overhead_units"]
    if not _is_int(sync_units) or sync_units < 0:
        issues.append(issue("SYNC_OVERHEAD", "sync_overhead_units must be a non-negative integer."))
    seconds_per_unit = project["seconds_per_time_unit"]
    if not _is_number(seconds_per_unit) or seconds_per_unit <= 0:
        issues.append(
            issue("SECONDS_PER_UNIT", "seconds_per_time_unit must be a positive number.")
        )

    batches = project["sample_batches"]
    if not isinstance(batches, list):
        issues.append(issue("SAMPLE_BATCHES", "sample_batches must be a list."))
        batches = []
    seen_batch_ids: set[str] = set()
    round_sample_counts = {round_index: 0 for round_index in range(train_rounds)}
    for position, batch in enumerate(batches):
        if not isinstance(batch, dict):
            issues.append(issue("SAMPLE_BATCH_SCHEMA", "Each sample batch must be an object.", position=position))
            continue
        batch_id = batch.get("id")
        if not isinstance(batch_id, str) or not batch_id:
            issues.append(issue("SAMPLE_BATCH_ID", "Batch id must be a non-empty string.", position=position))
        elif batch_id in seen_batch_ids:
            issues.append(issue("SAMPLE_BATCH_ID_DUPLICATE", f"Duplicate batch id: {batch_id}", batch_id=batch_id))
        else:
            seen_batch_ids.add(batch_id)
        round_index = batch.get("round_index")
        if not _is_int(round_index) or round_index < 0 or round_index >= train_rounds:
            issues.append(
                issue(
                    "SAMPLE_BATCH_ROUND",
                    "Batch round_index is outside train_rounds.",
                    batch_id=batch_id,
                    actual=round_index,
                    train_rounds=train_rounds,
                )
            )
            continue
        samples = batch.get("samples")
        if not _is_int(samples) or samples <= 0:
            issues.append(
                issue(
                    "SAMPLE_BATCH_SAMPLES",
                    "Batch samples must be a positive integer.",
                    batch_id=batch_id,
                    actual=samples,
                )
            )
            continue
        round_sample_counts[round_index] += samples
    for round_index in range(train_rounds):
        if round_sample_counts.get(round_index, 0) <= 0:
            issues.append(
                issue(
                    "TRAIN_ROUND_WITHOUT_SAMPLES",
                    "Every training round must contain at least one sample batch.",
                    round_index=round_index,
                )
            )

    if issues:
        raise PipelineError(
            "PROJECT_SCHEMA_ERROR",
            "Project validation failed.",
            EXIT_LOAD,
            {"issues": issues},
        )


def validate_plan(project: dict[str, Any], plan: dict[str, Any]) -> list[dict[str, Any]]:
    """Return all structural issues for one stage plan without raising."""

    issues: list[dict[str, Any]] = []
    plan_id = plan.get("id") if isinstance(plan, dict) else None
    ranges = plan.get("layer_ranges") if isinstance(plan, dict) else None
    node_ids = plan.get("node_ids") if isinstance(plan, dict) else None
    stage_count = plan.get("stage_count") if isinstance(plan, dict) else None
    layers = project["layers"]
    nodes_by_id = {node["id"]: node for node in project["nodes"]}

    if not isinstance(ranges, list):
        issues.append(
            issue(
                "PLAN_RANGES_INVALID",
                "layer_ranges must be a list of inclusive [start, end] pairs.",
                plan_id=plan_id,
            )
        )
        return issues
    if not isinstance(stage_count, int) or isinstance(stage_count, bool) or stage_count <= 0:
        issues.append(
            issue(
                "PLAN_STAGE_COUNT_INVALID",
                "stage_count must be a positive integer.",
                plan_id=plan_id,
                actual=stage_count,
            )
        )
    if stage_count != len(ranges):
        issues.append(
            issue(
                "PLAN_STAGE_COUNT_MISMATCH",
                "stage_count must equal len(layer_ranges).",
                plan_id=plan_id,
                stage_count=stage_count,
                range_count=len(ranges),
            )
        )
    if not isinstance(node_ids, list):
        issues.append(
            issue("PLAN_NODES_INVALID", "node_ids must be a list.", plan_id=plan_id)
        )
        node_ids = []
    if len(node_ids) != len(ranges):
        issues.append(
            issue(
                "PLAN_NODE_COUNT_MISMATCH",
                "node_ids length must equal the stage count.",
                plan_id=plan_id,
                node_count=len(node_ids),
                stage_count=len(ranges),
            )
        )
    seen_nodes: set[str] = set()
    for node_id in node_ids:
        if node_id not in nodes_by_id:
            issues.append(
                issue(
                    "PLAN_NODE_UNKNOWN",
                    f"Unknown node id: {node_id!r}",
                    plan_id=plan_id,
                    node_id=node_id,
                )
            )
        elif node_id in seen_nodes:
            issues.append(
                issue(
                    "PLAN_NODE_DUPLICATE",
                    f"A node may host only one stage in a plan: {node_id}",
                    plan_id=plan_id,
                    node_id=node_id,
                )
            )
        else:
            seen_nodes.add(node_id)

    previous_end = -1
    for stage_index, layer_range in enumerate(ranges):
        if (
            not isinstance(layer_range, list)
            or len(layer_range) != 2
            or not all(_is_int(value) for value in layer_range)
        ):
            issues.append(
                issue(
                    "PLAN_RANGE_INVALID",
                    "Each range must be an inclusive [start, end] integer pair.",
                    plan_id=plan_id,
                    stage_index=stage_index,
                    actual=layer_range,
                )
            )
            continue
        start, end = layer_range
        if start > end or start < 0 or end >= len(layers):
            issues.append(
                issue(
                    "PLAN_RANGE_INVALID",
                    "Range must be non-empty, non-negative, and inside the layer list.",
                    plan_id=plan_id,
                    stage_index=stage_index,
                    layer_range=layer_range,
                    layer_count=len(layers),
                )
            )
        if start != previous_end + 1:
            issues.append(
                issue(
                    "PLAN_RANGE_COVERAGE",
                    "Ranges must be contiguous and cover every layer exactly once.",
                    plan_id=plan_id,
                    stage_index=stage_index,
                    expected_start=previous_end + 1,
                    actual_start=start,
                )
            )
        previous_end = end
    if ranges and ranges[-1][-1] != len(layers) - 1:
        issues.append(
            issue(
                "PLAN_RANGE_COVERAGE",
                "The last range must end at the final layer.",
                plan_id=plan_id,
                expected_end=len(layers) - 1,
                actual_end=ranges[-1][-1],
            )
        )
    return issues


def get_plan(project: dict[str, Any], plan_id: str | None = None) -> dict[str, Any]:
    selected_id = plan_id or project["default_plan_id"]
    for plan in project["stage_plans"]:
        if plan.get("id") == selected_id:
            return plan
    raise PipelineError(
        "PLAN_NOT_FOUND",
        f"Stage plan not found: {selected_id}",
        EXIT_INVALID,
        {"plan_id": selected_id},
    )


def parse_ranges(spec: str) -> list[list[int]]:
    """Parse '0-3,4-7,8-11' into inclusive integer ranges."""

    ranges: list[list[int]] = []
    try:
        for token in spec.split(","):
            token = token.strip()
            if not token:
                raise ValueError("empty range")
            if "-" not in token:
                value = int(token)
                ranges.append([value, value])
                continue
            parts = token.split("-", 1)
            start = int(parts[0].strip())
            end = int(parts[1].strip())
            ranges.append([start, end])
    except ValueError as exc:
        raise PipelineError(
            "CLI_RANGE_SYNTAX",
            "Ranges must look like '0-3,4-7,8-11'.",
            EXIT_INVALID,
            {"spec": spec, "reason": str(exc)},
        ) from exc
    return ranges


def parse_node_ids(spec: str) -> list[str]:
    node_ids = [token.strip() for token in spec.split(",") if token.strip()]
    if not node_ids:
        raise PipelineError(
            "CLI_NODES_SYNTAX",
            "Node assignment must contain at least one node id.",
            EXIT_INVALID,
            {"spec": spec},
        )
    return node_ids


def make_custom_plan(
    project: dict[str, Any],
    plan_id: str,
    ranges: list[list[int]],
    node_ids: list[str],
) -> dict[str, Any]:
    plan = {
        "id": plan_id,
        "stage_count": len(ranges),
        "layer_ranges": ranges,
        "node_ids": node_ids,
    }
    issues = validate_plan(project, plan)
    if issues:
        raise PipelineError(
            "INVALID_PLAN",
            "The requested stage plan is invalid.",
            EXIT_INVALID,
            {"plan_id": plan_id, "issues": issues},
        )
    return plan


def derive_balanced_plan(
    project: dict[str, Any],
    stage_count: int,
    node_ids: Iterable[str] | None = None,
) -> dict[str, Any]:
    available_nodes = [node["id"] for node in project["nodes"]]
    nodes = list(node_ids) if node_ids is not None else available_nodes[:stage_count]
    return make_custom_plan(
        project,
        "cli-balanced",
        balanced_ranges(len(project["layers"]), stage_count),
        nodes,
    )


def plan_layer_entries(project: dict[str, Any], plan: dict[str, Any], stage_index: int) -> list[dict[str, Any]]:
    start, end = plan["layer_ranges"][stage_index]
    return project["layers"][start : end + 1]


def layer_ids_for_range(project: dict[str, Any], layer_range: list[int]) -> list[str]:
    start, end = layer_range
    return [layer["id"] for layer in project["layers"][start : end + 1]]
