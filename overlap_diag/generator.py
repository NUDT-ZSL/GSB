from __future__ import annotations

import copy
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .util import DEFAULT_SEED, digest, write_json


EVENTS_SCHEMA = "grad-overlap.events.v1"
BUCKETS_SCHEMA = "grad-overlap.buckets.v1"
REPLAY_SCHEMA = "grad-overlap.replay.v1"

# The model list is in forward order. Each training step stores the reverse
# traversal order, which is what a backward pass actually executes.
LAYER_DEFS = [
    ("L16.heads.cls", 160_000),
    ("L15.heads.aux", 90_000),
    ("L14.stage4.block3", 1_250_000),
    ("L13.stage4.block2", 1_250_000),
    ("L12.stage4.block1", 1_250_000),
    ("L11.stage3.block2", 1_150_000),
    ("L10.stage3.block1", 1_150_000),
    ("L09.stage2.block3", 900_000),
    ("L08.stage2.block2", 900_000),
    ("L07.stage2.block1", 900_000),
    ("L06.stage1.block3", 720_000),
    ("L05.stage1.block2", 720_000),
    ("L04.stage1.block1", 720_000),
    ("L03.stem.conv2", 35_000),
    ("L02.stem.conv1", 32_000),
    ("L01.input.norm", 8_000),
]


@dataclass(frozen=True)
class SchemeSpec:
    scheme_id: str
    description: str
    groups: list[list[str]]
    filename: str


def _layer_ids_forward() -> list[str]:
    return [layer_id for layer_id, _ in LAYER_DEFS]


def _layer_elements() -> dict[str, int]:
    return {layer_id: elements for layer_id, elements in LAYER_DEFS}


def _even_groups(layers: list[str], count: int) -> list[list[str]]:
    count = max(1, min(count, len(layers)))
    sizes = [len(layers) // count] * count
    for index in range(len(layers) % count):
        sizes[index] += 1
    groups: list[list[str]] = []
    cursor = 0
    for size in sizes:
        groups.append(layers[cursor : cursor + size])
        cursor += size
    return groups


def scheme_specs() -> list[SchemeSpec]:
    backprop_layers = list(reversed(_layer_ids_forward()))
    return [
        SchemeSpec(
            "single_bucket",
            "one bucket for the whole model; latest possible readiness",
            [backprop_layers],
            "single_bucket.json",
        ),
        SchemeSpec(
            "coarse_2",
            "two capacity-heavy buckets",
            _even_groups(backprop_layers, 2),
            "coarse_2.json",
        ),
        SchemeSpec(
            "balanced_4",
            "four medium buckets balancing readiness and launch overhead",
            _even_groups(backprop_layers, 4),
            "balanced_4.json",
        ),
        SchemeSpec(
            "balanced_8",
            "eight small buckets",
            _even_groups(backprop_layers, 8),
            "balanced_8.json",
        ),
        SchemeSpec(
            "per_layer",
            "one bucket per layer; minimum capacity and maximum launch count",
            [[layer_id] for layer_id in backprop_layers],
            "per_layer.json",
        ),
    ]


def _make_bucket_scheme(spec: SchemeSpec) -> dict[str, Any]:
    elements = _layer_elements()
    buckets = []
    for bucket_id, layers in enumerate(spec.groups, start=1):
        buckets.append(
            {
                "bucket_id": bucket_id,
                "layers": layers,
                "capacity_elements": sum(elements[layer_id] for layer_id in layers),
            }
        )
    return {
        "schema": BUCKETS_SCHEMA,
        "scheme_id": spec.scheme_id,
        "description": spec.description,
        "buckets": buckets,
    }


def _base_backward_us(layer_id: str, elements: int) -> float:
    tiny_layer_bonus = 510.0 if layer_id in {"L01.input.norm", "L02.stem.conv1", "L03.stem.conv2"} else 0.0
    return 640.0 + tiny_layer_bonus + elements / 330.0


def generate_events(
    *,
    seed: int = DEFAULT_SEED,
    steps: int = 12,
    bandwidth_gbps: float = 25.0,
    startup_us: float = 2_800.0,
    bytes_per_element: int = 4,
) -> dict[str, Any]:
    if steps < 1:
        raise ValueError("steps must be at least 1")
    if bandwidth_gbps <= 0 or startup_us < 0 or bytes_per_element <= 0:
        raise ValueError("hardware values must be positive")

    rng = np.random.default_rng(seed)
    model_layers = [
        {"layer_id": layer_id, "grad_elements": elements}
        for layer_id, elements in LAYER_DEFS
    ]
    total_parameters = sum(elements for _, elements in LAYER_DEFS)
    backprop_layers = list(reversed(_layer_ids_forward()))
    elements_by_layer = _layer_elements()

    step_payloads: list[dict[str, Any]] = []
    for step in range(1, steps + 1):
        jitter = rng.uniform(0.88, 1.12, size=len(backprop_layers))
        step_layers = []
        for index, layer_id in enumerate(backprop_layers):
            base_us = _base_backward_us(layer_id, elements_by_layer[layer_id])
            backward_us = round(base_us * float(jitter[index]), 3)
            step_layers.append(
                {
                    "layer_id": layer_id,
                    "backward_us": backward_us,
                    "grad_elements": elements_by_layer[layer_id],
                }
            )
        step_payloads.append({"step": step, "layers": step_layers})

    incident_step_1 = max(2, int(round(steps * 0.58)))
    incident_step_2 = max(3, int(round(steps * 0.82)))
    incidents = [
        {
            "step": incident_step_1,
            "kind": "bandwidth_drop",
            "factor": 0.32,
            "note": "seeded burst: link share collapses",
        },
        {
            "step": incident_step_2,
            "kind": "startup_spike",
            "factor": 3.5,
            "note": "seeded burst: all-reduce launch cost spikes",
        },
    ]

    events = {
        "schema": EVENTS_SCHEMA,
        "generator": "overlap_diag.generator.v1",
        "seed": seed,
        "model": {
            "name": "product_recognition_resnet16",
            "forward_order": _layer_ids_forward(),
            "layers": model_layers,
            "total_parameters": total_parameters,
        },
        "hardware": {
            "bandwidth_gbps": bandwidth_gbps,
            "allreduce_startup_us": startup_us,
            "bytes_per_element": bytes_per_element,
            "allreduce_volume": "one gradient payload per bucket",
            "schedule": "single FIFO all-reduce stream, readiness gated",
        },
        "steps": step_payloads,
        "incidents": incidents,
    }
    return events


def compute_intervals(step_payload: dict[str, Any]) -> list[dict[str, Any]]:
    cursor = 0.0
    intervals = []
    for layer in step_payload["layers"]:
        end = cursor + float(layer["backward_us"])
        intervals.append(
            {
                "layer_id": layer["layer_id"],
                "start_us": round(cursor, 3),
                "end_us": round(end, 3),
                "backward_us": round(float(layer["backward_us"]), 3),
            }
        )
        cursor = end
    return intervals


def build_replay(events: dict[str, Any], schemes: list[dict[str, Any]]) -> dict[str, Any]:
    by_step = {}
    for step_payload in events["steps"]:
        intervals = compute_intervals(step_payload)
        end_by_layer = {item["layer_id"]: item["end_us"] for item in intervals}
        by_step[str(step_payload["step"])] = {
            "compute_intervals": intervals,
            "compute_end_us": round(max(item["end_us"] for item in intervals), 3),
            "end_by_layer": end_by_layer,
        }

    scheme_replays = {}
    for scheme in schemes:
        bucket_steps = []
        for step_payload in events["steps"]:
            step_number = int(step_payload["step"])
            base = by_step[str(step_number)]
            readiness = {}
            for bucket in scheme["buckets"]:
                readiness[str(bucket["bucket_id"])] = round(
                    max(base["end_by_layer"][layer_id] for layer_id in bucket["layers"]), 3
                )
            bucket_steps.append(
                {
                    "step": step_number,
                    "bucket_ready_at_us": readiness,
                }
            )
        scheme_replays[scheme["scheme_id"]] = {
            "scheme_digest": digest(scheme),
            "steps": bucket_steps,
        }

    return {
        "schema": REPLAY_SCHEMA,
        "seed": events["seed"],
        "events_digest": digest(events),
        "hardware": events["hardware"],
        "compute_steps": by_step,
        "bucket_readiness": scheme_replays,
    }


def generate_samples(
    output_dir: str | Path,
    *,
    seed: int = DEFAULT_SEED,
    steps: int = 12,
    bandwidth_gbps: float = 25.0,
    startup_us: float = 2_800.0,
) -> dict[str, Any]:
    output_dir = Path(output_dir)
    events = generate_events(
        seed=seed,
        steps=steps,
        bandwidth_gbps=bandwidth_gbps,
        startup_us=startup_us,
    )
    schemes = [_make_bucket_scheme(spec) for spec in scheme_specs()]
    elements_by_layer = _layer_elements()
    replay = build_replay(events, schemes)

    event_path = output_dir / f"events_seed_{seed}.json"
    replay_path = output_dir / f"replay_seed_{seed}.json"
    scheme_dir = output_dir / "buckets"
    events_sha = write_json(event_path, events)
    replay_sha = write_json(replay_path, replay)

    scheme_paths = {}
    for spec, scheme in zip(scheme_specs(), schemes):
        path = scheme_dir / spec.filename
        scheme_paths[scheme["scheme_id"]] = {
            "path": str(path),
            "sha256": write_json(path, scheme),
        }

    invalid_dir = output_dir / "invalid"
    invalid_paths: dict[str, dict[str, str]] = {}
    invalid_events = copy.deepcopy(events)
    target_step = invalid_events["steps"][min(2, len(invalid_events["steps"]) - 1)]
    del target_step["layers"][4]["grad_elements"]
    missing_path = invalid_dir / "events_missing_grad.json"
    invalid_paths["events_missing_grad"] = {
        "path": str(missing_path),
        "sha256": write_json(missing_path, invalid_events),
    }

    base_scheme = copy.deepcopy(schemes[2])
    invalid_schemes: dict[str, dict[str, Any]] = {}
    unknown = copy.deepcopy(base_scheme)
    unknown["scheme_id"] = "invalid_unknown_layer"
    unknown["buckets"][0]["layers"].append("L404.unknown")
    invalid_schemes["unknown_layer"] = unknown

    gap = copy.deepcopy(base_scheme)
    gap["scheme_id"] = "invalid_bucket_gap"
    gap["buckets"][1]["bucket_id"] = 9
    invalid_schemes["bucket_gap"] = gap

    overlap = copy.deepcopy(base_scheme)
    overlap["scheme_id"] = "invalid_overlap"
    overlap["buckets"][1]["layers"].append(overlap["buckets"][0]["layers"][0])
    invalid_schemes["overlap"] = overlap

    coverage = copy.deepcopy(base_scheme)
    coverage["scheme_id"] = "invalid_coverage"
    removed_layer = coverage["buckets"][3]["layers"].pop()
    removed_elements = elements_by_layer[removed_layer]
    coverage["buckets"][3]["capacity_elements"] -= removed_elements
    invalid_schemes["coverage"] = coverage

    size = copy.deepcopy(base_scheme)
    size["scheme_id"] = "invalid_size"
    size["buckets"][2]["capacity_elements"] += 1
    invalid_schemes["size"] = size

    for name, invalid_scheme in invalid_schemes.items():
        invalid_path = invalid_dir / f"buckets_{name}.json"
        invalid_paths[name] = {
            "path": str(invalid_path),
            "sha256": write_json(invalid_path, invalid_scheme),
        }

    return {
        "ok": True,
        "seed": seed,
        "steps": steps,
        "events_path": str(event_path),
        "events_sha256": events_sha,
        "replay_path": str(replay_path),
        "replay_sha256": replay_sha,
        "schemes": scheme_paths,
        "invalid_samples": invalid_paths,
        "incidents": events["incidents"],
    }

