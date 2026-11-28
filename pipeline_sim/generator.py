"""Deterministic generation of training-project samples."""

from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Any


SCHEMA_VERSION = "1.0"
GENERATOR_NAME = "pipeline-accounting"


def balanced_ranges(layer_count: int, stage_count: int) -> list[list[int]]:
    """Split [0, layer_count) into contiguous, non-empty inclusive ranges."""

    base, remainder = divmod(layer_count, stage_count)
    ranges: list[list[int]] = []
    start = 0
    for stage_index in range(stage_count):
        size = base + (1 if stage_index < remainder else 0)
        ranges.append([start, start + size - 1])
        start += size
    return ranges


def front_heavy_ranges(layer_count: int, stage_count: int) -> list[list[int]]:
    """Give the first two stages most layers and leave at least one for others."""

    if stage_count == 1:
        return [[0, layer_count - 1]]
    if stage_count == 2:
        first = min(layer_count - 1, max(1, math.ceil(layer_count * 0.65)))
        return [[0, first - 1], [first, layer_count - 1]]

    sizes = [1] * stage_count
    extra = layer_count - stage_count
    first_extra = int(extra * 0.45)
    second_extra = int(extra * 0.3)
    sizes[0] += first_extra
    sizes[1] += second_extra
    leftover = extra - first_extra - second_extra
    cursor = 0
    while leftover > 0:
        sizes[cursor] += 1
        cursor = (cursor + 1) % min(2, stage_count)
        leftover -= 1

    ranges: list[list[int]] = []
    start = 0
    for size in sizes:
        ranges.append([start, start + size - 1])
        start += size
    return ranges


def _round_up(value: int, unit: int = 1024) -> int:
    return int(math.ceil(value / unit) * unit)


def generate_project(
    seed: int = 42,
    layer_count: int = 12,
    node_count: int = 4,
    train_rounds: int = 3,
) -> dict[str, Any]:
    """Build a complete, repeatable training project from a random seed."""

    if layer_count < 2:
        raise ValueError("layer_count must be at least 2")
    if node_count < 1:
        raise ValueError("node_count must be at least 1")
    if node_count > layer_count:
        raise ValueError("node_count must not exceed layer_count")
    if train_rounds < 1:
        raise ValueError("train_rounds must be at least 1")

    rng = random.Random(seed)

    layers: list[dict[str, Any]] = []
    for layer_index in range(layer_count):
        layer_id = f"layer-{layer_index:02d}"
        layer = {
            "id": layer_id,
            "index": layer_index,
            "compute_units": rng.randint(2, 7),
            "param_bytes": _round_up(rng.randint(280, 920) * 1024),
            "activation_bytes": _round_up(rng.randint(72, 240) * 1024),
            "predecessor": "input" if layer_index == 0 else f"layer-{layer_index - 1:02d}",
        }
        layers.append(layer)

    weight_choices = [0.75, 1.0, 1.25, 1.5]
    nodes: list[dict[str, Any]] = []
    for node_index in range(node_count):
        nodes.append(
            {
                "id": f"gpu-{node_index}",
                "memory_bytes": rng.randint(6, 11) * 1024 * 1024,
                "compute_weight": weight_choices[(node_index + seed) % len(weight_choices)],
            }
        )

    stage_counts: list[int] = []
    for candidate in (2, 3, 4):
        if candidate <= min(node_count, layer_count) and candidate not in stage_counts:
            stage_counts.append(candidate)
    if not stage_counts:
        stage_counts.append(1)

    stage_plans: list[dict[str, Any]] = []
    for stage_count in stage_counts:
        node_ids = [node["id"] for node in nodes[:stage_count]]
        stage_plans.append(
            {
                "id": f"balanced-{stage_count}",
                "stage_count": stage_count,
                "layer_ranges": balanced_ranges(layer_count, stage_count),
                "node_ids": node_ids,
            }
        )

    primary_stage_count = 3 if 3 in stage_counts else stage_counts[0]
    if node_count >= primary_stage_count and layer_count >= primary_stage_count:
        rotated_nodes = [
            nodes[(index + 1) % node_count]["id"] for index in range(primary_stage_count)
        ]
        stage_plans.append(
            {
                "id": f"balanced-{primary_stage_count}-alt-nodes",
                "stage_count": primary_stage_count,
                "layer_ranges": balanced_ranges(layer_count, primary_stage_count),
                "node_ids": rotated_nodes,
            }
        )

    if primary_stage_count >= 2:
        stage_plans.append(
            {
                "id": f"front-heavy-{primary_stage_count}",
                "stage_count": primary_stage_count,
                "layer_ranges": front_heavy_ranges(layer_count, primary_stage_count),
                "node_ids": [node["id"] for node in nodes[:primary_stage_count]],
            }
        )

    sample_batches: list[dict[str, Any]] = []
    for round_index in range(train_rounds):
        batch_count = 2 + (round_index % 2)
        for batch_index in range(batch_count):
            sample_batches.append(
                {
                    "id": f"batch-r{round_index}-{batch_index:02d}",
                    "round_index": round_index,
                    "samples": rng.randint(48, 160),
                }
            )

    default_plan_id = f"balanced-{primary_stage_count}"
    return {
        "schema_version": SCHEMA_VERSION,
        "generator": {
            "name": GENERATOR_NAME,
            "seed": seed,
            "layer_count": layer_count,
            "node_count": node_count,
        },
        "time_unit": "abstract_unit",
        "seconds_per_time_unit": 0.001,
        "train_rounds": train_rounds,
        "sync_overhead_units": 2,
        "layers": layers,
        "nodes": nodes,
        "stage_plans": stage_plans,
        "default_plan_id": default_plan_id,
        "micro_batch_counts": [1, 2, 4, 8],
        "default_micro_batch_count": 4,
        "sample_batches": sample_batches,
    }


def canonical_json_bytes(project: dict[str, Any]) -> bytes:
    """Serialize a project so equal configurations produce identical bytes."""

    text = json.dumps(project, ensure_ascii=False, indent=2, sort_keys=True)
    return (text + "\n").encode("utf-8")


def write_project(project: dict[str, Any], output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_bytes(canonical_json_bytes(project))
    temporary.replace(path)
    return path


def generate_project_bytes(
    seed: int = 42,
    layer_count: int = 12,
    node_count: int = 4,
    train_rounds: int = 3,
) -> bytes:
    return canonical_json_bytes(
        generate_project(
            seed=seed,
            layer_count=layer_count,
            node_count=node_count,
            train_rounds=train_rounds,
        )
    )
