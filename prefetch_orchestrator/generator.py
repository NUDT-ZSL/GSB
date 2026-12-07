"""Fixed-seed generator for terminal manifests and communication parameters."""

from __future__ import annotations

import random
from typing import Any

from .assembler import assemble_queue


DEFAULT_SEED = 20261208
DEFAULT_CONFIG: dict[str, Any] = {
    "batch_size": 4,
    "gpu_count": 2,
    "buffer_capacity_samples": 12,
    "gpu_capacity_per_card_samples": 6,
    "depth_candidates": [1, 2, 3, 4],
    "load_time_per_sample": 2,
}


def _new_record(
    number: int,
    terminal_id: str,
    arrival: int,
    *,
    annotation: str | None = None,
) -> dict[str, Any]:
    return {
        "terminal_id": terminal_id,
        "segment_id": f"SEG-{number:03d}",
        "recording_id": f"REC-{number:03d}",
        "annotation": (
            f"平行语句 {number:02d}：{terminal_id} 田野调查录音转写"
            if annotation is None
            else annotation
        ),
        "declared_arrival": arrival,
    }


def generate_scenario(seed: int = DEFAULT_SEED) -> dict[str, Any]:
    """Generate the complete, reproducible scenario for a seed."""

    rng = random.Random(seed)
    terminal_ids = [f"T{index:02d}" for index in range(1, 7)]
    valid_record_count = 47
    arrival = 0
    records: list[dict[str, Any]] = []

    for number in range(1, valid_record_count + 1):
        terminal_id = terminal_ids[(number - 1) % len(terminal_ids)]
        arrival += rng.choice([0, 1, 2, 2, 3, 5, 7])
        records.append(_new_record(number, terminal_id, arrival))

    duplicate_source = dict(records[8])
    duplicate_source["manifest_index_note"] = "duplicate injection"
    records.insert(17, duplicate_source)

    missing = _new_record(
        901,
        terminal_ids[3],
        arrival + 2,
        annotation="",
    )
    missing["manifest_index_note"] = "missing annotation injection"
    records.insert(30, missing)

    late_index = 36
    prior_max = max(
        record["declared_arrival"]
        for record in records[:late_index]
        if isinstance(record.get("declared_arrival"), int)
        and str(record.get("annotation") or "").strip()
    )
    records[late_index]["declared_arrival"] = max(0, prior_max - 3)
    records[late_index]["manifest_index_note"] = "early arrival injection"

    for index, record in enumerate(records):
        record["manifest_index"] = index

    config = dict(DEFAULT_CONFIG)
    queue = assemble_queue(
        manifest=records,
        batch_size=config["batch_size"],
        load_time_per_sample=config["load_time_per_sample"],
    )
    step_count = len(queue.batches)

    compute_durations = [rng.randint(4, 10) for _ in range(step_count)]
    comm_durations = [rng.randint(3, 18) for _ in range(step_count)]
    comm_durations[0] = max(comm_durations[0], 18)
    short_comm_step = min(3, step_count - 1)
    comm_durations[short_comm_step] = 1

    first_depth_window = sum(
        batch.sample_count
        for batch in queue.batches[: min(3, step_count)]
    )
    if first_depth_window != config["buffer_capacity_samples"]:
        raise RuntimeError(
            "generator invariant failed: depth-3 warmup must exactly fill buffer"
        )
    if queue.summary["last_batch_sample_count"] >= config["batch_size"]:
        raise RuntimeError(
            "generator invariant failed: final batch must be undersized"
        )

    boundary_coverage = {
        "short_comm_window": {
            "step": short_comm_step,
            "duration": comm_durations[short_comm_step],
        },
        "buffer_exactly_full": {
            "depth": 3,
            "samples": first_depth_window,
            "buffer_capacity_samples": config["buffer_capacity_samples"],
        },
        "undersized_last_batch": {
            "batch_id": queue.batches[-1].batch_id,
            "sample_count": queue.summary["last_batch_sample_count"],
            "batch_size": config["batch_size"],
        },
    }

    return {
        "schema_version": "1.0.0",
        "generator": {
            "name": "field_terminal_fixed_seed",
            "version": "1.0.0",
            "seed": seed,
            "valid_record_target": valid_record_count,
            "injections": [
                "duplicate_segment_id@17",
                "missing_annotation@30",
                "arrival_before_frontier@36",
            ],
        },
        "config": config,
        "manifest": records,
        "step_params": {
            "compute_durations": compute_durations,
            "comm_durations": comm_durations,
        },
        "boundary_coverage": boundary_coverage,
    }


def scenario_checksum(scenario: dict[str, Any]) -> str:
    from .model import digest

    return digest(scenario)
