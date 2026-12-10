from __future__ import annotations

import json
import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .model import (
    MODEL_DEFAULTS,
    MODEL_TENSOR_NAMES,
    default_checkpoint,
    save_monolithic_checkpoint,
)
from .protocol import write_json


@dataclass(frozen=True)
class ScenarioSpec:
    name: str
    component_count: int
    length_min: int
    length_max: int
    valid_ratio_low: float
    valid_ratio_high: float
    duplicate_rate: float
    wrong_position_rate: float
    seed: int
    equal_lengths: bool = False
    high_padding: bool = False
    boundary_cases: bool = False
    batch_sizes: tuple[int, ...] = ()
    group_count: int = 1
    shard_count: int = 7


def _component_positions(count: int) -> list[dict[str, Any]]:
    buildings = ("A", "B", "C")
    positions: list[dict[str, Any]] = []
    for building in buildings:
        for floor in range(1, 8):
            for bay in ("north", "center", "south"):
                positions.append(
                    {
                        "building": building,
                        "floor": floor,
                        "bay": bay,
                        "archive": f"{building}-{floor}-{bay}",
                    }
                )
    if count > len(positions):
        span = math.ceil(count / len(positions))
        expanded: list[dict[str, Any]] = []
        for repeat in range(span):
            for position in positions:
                row = dict(position)
                row["archive"] = f"{position['archive']}-{repeat:02d}"
                expanded.append(row)
        positions = expanded
    return positions[:count]


def _adjacent_position(position: dict[str, Any]) -> dict[str, Any]:
    wrong = dict(position)
    wrong["floor"] = int(wrong["floor"]) + (1 if int(wrong["floor"]) < 7 else -1)
    wrong["archive"] = f"{wrong['building']}-{wrong['floor']}-{wrong['bay']}"
    return wrong


def _variant_lengths(spec: ScenarioSpec, rng: np.random.Generator) -> list[int]:
    if spec.equal_lengths:
        return [max(spec.length_min, 96)] * spec.component_count
    lengths: list[int] = []
    for index in range(spec.component_count):
        if index < 8:
            lengths.append(32 + index)
        elif index % 29 == 0:
            lengths.append(int(rng.integers(spec.length_max // 2, spec.length_max + 1)))
        elif index % 7 == 0:
            lengths.append(int(rng.integers(512, max(513, spec.length_max // 2))))
        else:
            lengths.append(int(rng.integers(spec.length_min, min(spec.length_max, 640) + 1)))
    return lengths


def _valid_counts(
    spec: ScenarioSpec,
    lengths: list[int],
    rng: np.random.Generator,
) -> list[int]:
    counts: list[int] = []
    for index, length in enumerate(lengths):
        if spec.boundary_cases and index == 0:
            counts.append(0)
            continue
        if spec.boundary_cases and index == 1:
            counts.append(1 if length else 0)
            continue
        low = min(0.98, max(0.0, spec.valid_ratio_low))
        high = min(1.0, max(low, spec.valid_ratio_high))
        ratio = float(rng.uniform(low, high))
        count = int(round(ratio * length))
        if count == 0 and length:
            count = 1
        counts.append(min(length, count))
    if spec.high_padding:
        total = sum(lengths)
        padding = total - sum(counts)
        if total and padding / total <= 0.62:
            raise AssertionError("high-padding scenario did not exceed 60% padding")
    return counts


def _sequence_payload(
    length: int,
    valid_count: int,
    base_value: float,
    rng: np.random.Generator,
) -> tuple[list[float], list[int]]:
    if length == 0:
        return [], []
    values = np.zeros(length, dtype=np.float64)
    mask = np.zeros(length, dtype=np.int8)
    if valid_count:
        indices = rng.choice(length, size=valid_count, replace=False)
        noise = rng.normal(0.0, 0.025, size=valid_count)
        values[indices] = np.clip(base_value + noise, 0.0, 1.0)
        mask[indices] = 1
    return [round(float(value), 7) for value in values], mask.tolist()


def _split_batches(
    component_ids: list[str],
    batch_sizes: tuple[int, ...],
) -> list[dict[str, Any]]:
    if not batch_sizes:
        target = min(4, max(1, len(component_ids)))
        size = math.ceil(len(component_ids) / target)
        batch_sizes = tuple(size for _ in range(target))
    batches: list[dict[str, Any]] = []
    start = 0
    for index, requested in enumerate(batch_sizes):
        if start >= len(component_ids):
            break
        end = min(len(component_ids), start + max(int(requested), 1))
        ids = component_ids[start:end]
        batches.append(
            {
                "batch_id": f"batch-{index:03d}",
                "component_start": start,
                "component_end": end,
                "component_ids": ids,
            }
        )
        start = end
    if start < len(component_ids):
        batches.append(
            {
                "batch_id": f"batch-{len(batches):03d}",
                "component_start": start,
                "component_end": len(component_ids),
                "component_ids": component_ids[start:],
            }
        )
    return batches


def generate_scenario(
    out_dir: str | Path,
    spec: ScenarioSpec,
) -> dict[str, Any]:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(spec.seed)
    component_ids = [f"C-{index:05d}" for index in range(spec.component_count)]
    position_pool = _component_positions(spec.component_count)
    positions = [
        position_pool[index % len(position_pool)]
        for index in range(spec.component_count)
    ]
    lengths = _variant_lengths(spec, rng)
    valid_counts = _valid_counts(spec, lengths, rng)
    quality_bases = np.array([0.18, 0.50, 0.82], dtype=np.float64)[
        rng.integers(0, 3, size=spec.component_count)
    ]

    ledger_path = out_dir / "ledger.jsonl"
    records_path = out_dir / "records.jsonl"
    with ledger_path.open("w", encoding="utf-8") as ledger_file:
        for index, component_id in enumerate(component_ids):
            ledger_file.write(
                json.dumps(
                    {
                        "component_id": component_id,
                        "position": positions[index],
                        "sequence_length": lengths[index],
                        "valid_position_count": valid_counts[index],
                    },
                    ensure_ascii=False,
                    separators=(",", ":"),
                )
                + "\n"
            )

    rows: list[dict[str, Any]] = []
    arrival = 0
    for index, component_id in enumerate(component_ids):
        sequence, mask = _sequence_payload(
            lengths[index], valid_counts[index], float(quality_bases[index]), rng
        )
        accepted = False if index % 37 == 0 else True
        reported_position = positions[index]
        if rng.random() < spec.wrong_position_rate:
            reported_position = _adjacent_position(positions[index])
        base_row = {
            "component_id": component_id,
            "sequence": sequence,
            "mask": mask,
            "accepted": accepted,
            "arrival_seq": arrival,
            "reported_position": reported_position,
        }
        rows.append(base_row)
        arrival += 1
        if rng.random() < spec.duplicate_rate:
            duplicate = dict(base_row)
            duplicate["arrival_seq"] = arrival
            if rng.random() < 0.5:
                duplicate["reported_position"] = _adjacent_position(positions[index])
            rows.append(duplicate)
            arrival += 1
    rows.sort(key=lambda row: row["arrival_seq"])
    order = np.arange(len(rows))
    rng.shuffle(order)
    with records_path.open("w", encoding="utf-8") as records_file:
        for index in order:
            records_file.write(
                json.dumps(rows[int(index)], ensure_ascii=False, separators=(",", ":"))
                + "\n"
            )

    batches = _split_batches(component_ids, spec.batch_sizes)
    checkpoint = default_checkpoint(spec.seed)
    checkpoint_path = out_dir / "monolithic.pt"
    save_monolithic_checkpoint(checkpoint, checkpoint_path)
    archive_dir = out_dir / "archive"
    write_sharded_archive(
        archive_dir,
        checkpoint,
        batches,
        shard_count=spec.shard_count,
        group_count=spec.group_count,
        seed=spec.seed,
    )
    config = {
        "processes": [2, 4],
        "micro_batches": [8, 32],
        "accum_windows": [256, 2048],
        "score_tolerance": 1e-5,
        "shard_tolerance": 1e-6,
        "grade_agreement_min": 0.995,
        "runtime_limit_seconds": 150,
        "memory_limit_mib": 640,
        "high_padding_ratio": 0.60,
    }
    write_json(out_dir / "config.json", config)
    total_positions = sum(lengths)
    total_valid = sum(valid_counts)
    return {
        "scenario": spec.name,
        "out_dir": str(out_dir),
        "ledger": str(ledger_path),
        "records": str(records_path),
        "archive": str(archive_dir),
        "monolithic_checkpoint": str(checkpoint_path),
        "config": str(out_dir / "config.json"),
        "component_count": spec.component_count,
        "record_count": len(rows),
        "report_multiplier": len(rows) / max(spec.component_count, 1),
        "total_positions": total_positions,
        "valid_positions": total_valid,
        "padding_ratio": (
            float(total_positions - total_valid) / float(total_positions)
            if total_positions
            else 0.0
        ),
        "minimum_length": min(lengths),
        "maximum_length": max(lengths),
        "batch_count": len(batches),
        "boundary_cases": spec.boundary_cases,
        "high_padding": spec.high_padding,
        "group_count": spec.group_count,
        "shard_count": spec.shard_count,
    }


def _tensor_metric_payload(
    tensor_name: str,
    array: np.ndarray,
    shard_ids: list[str],
    rng: np.random.Generator,
    shard_file_keys: dict[str, dict[str, np.ndarray]],
) -> dict[str, Any]:
    flat = np.asarray(array, dtype=np.float64).reshape(-1)
    if flat.size == 0:
        boundaries = [0]
    else:
        part_count = min(flat.size, max(1, len(shard_ids)))
        cuts = np.sort(
            rng.choice(
                np.arange(1, flat.size),
                size=min(part_count - 1, max(flat.size - 1, 0)),
                replace=False,
            )
        )
        boundaries = [0] + [int(value) for value in cuts] + [flat.size]
    parts: list[dict[str, Any]] = []
    for part_index, (start, end) in enumerate(zip(boundaries[:-1], boundaries[1:])):
        shard_id = shard_ids[part_index % len(shard_ids)]
        key = f"{tensor_name}__part_{part_index:04d}"
        shard_file_keys.setdefault(shard_id, {})[key] = flat[start:end].copy()
        parts.append(
            {
                "shard_id": shard_id,
                "key": key,
                "flat_start": int(start),
                "flat_end": int(end),
                "flat_length": int(end - start),
                "dtype": "float64",
            }
        )
    return {
        "shape": list(array.shape),
        "dtype": "float64",
        "parts": parts,
    }


def _write_manifest_shards(
    archive_dir: Path,
    shard_file_keys: dict[str, dict[str, np.ndarray]],
) -> list[dict[str, Any]]:
    records: list[dict[str, Any]] = []
    shards_dir = archive_dir / "shards"
    shards_dir.mkdir(parents=True, exist_ok=True)
    for shard_id, arrays in shard_file_keys.items():
        filename = f"{shard_id}.npz"
        np.savez_compressed(shards_dir / filename, **arrays)
        records.append(
            {
                "shard_id": shard_id,
                "path": f"shards/{filename}",
            }
        )
    return records


def write_sharded_archive(
    archive_dir: str | Path,
    checkpoint: dict[str, Any],
    component_batches: list[dict[str, Any]],
    *,
    shard_count: int = 7,
    group_count: int = 1,
    seed: int = 20261211,
    corrupt_mode: str | None = None,
    corrupt_group: int = 0,
) -> dict[str, Any]:
    archive_dir = Path(archive_dir)
    if archive_dir.exists():
        shutil.rmtree(archive_dir)
    archive_dir.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(seed)
    if group_count < 1:
        raise ValueError("group_count must be >= 1")
    groups_payload: list[dict[str, Any]] = []
    all_shard_records: list[dict[str, Any]] = []
    shard_file_keys: dict[str, dict[str, np.ndarray]] = {}
    assigned_batches: list[list[str]] = []
    if group_count == 1:
        assigned_batches = [[batch["batch_id"] for batch in component_batches]]
    else:
        groups_total = min(group_count, max(len(component_batches), 1))
        assignment = np.array_split(np.arange(len(component_batches)), groups_total)
        assigned_batches = [
            [component_batches[int(index)]["batch_id"] for index in indices]
            for indices in assignment
            if len(indices)
        ]
        group_count = len(assigned_batches)
    if not assigned_batches:
        assigned_batches = [[]]
        group_count = 1

    for group_index in range(group_count):
        shard_ids = [
            f"g{group_index:02d}_s{part_index:02d}"
            for part_index in range(max(int(shard_count), 1))
        ]
        model_descriptors: dict[str, Any] = {}
        for tensor_name in MODEL_TENSOR_NAMES:
            model_descriptors[tensor_name] = _tensor_metric_payload(
                f"model.{tensor_name}",
                np.asarray(checkpoint["model_state_dict"][tensor_name], dtype=np.float64),
                shard_ids,
                rng,
                shard_file_keys,
            )
        optimizer_state = checkpoint["optimizer_state_dict"]["state"]
        optimizer_descriptors: dict[str, Any] = {}
        optimizer_scalars: dict[str, Any] = {}
        for param_name, state in optimizer_state.items():
            optimizer_scalars[param_name] = {}
            for field_name, value in state.items():
                if isinstance(value, np.ndarray):
                    metric = f"optimizer.{param_name}.{field_name}"
                    optimizer_descriptors[metric] = _tensor_metric_payload(
                        metric, value, shard_ids, rng, shard_file_keys
                    )
                else:
                    optimizer_scalars[param_name][field_name] = value
        groups_payload.append(
            {
                "group_id": f"model-group-{group_index:03d}",
                "batch_ids": assigned_batches[group_index],
                "shards": shard_ids,
                "model": model_descriptors,
                "optimizer": {
                    "state": optimizer_scalars,
                    "param_groups": checkpoint["optimizer_state_dict"].get(
                        "param_groups", []
                    ),
                    "tensors": optimizer_descriptors,
                },
            }
        )

    shard_entries = _write_manifest_shards(archive_dir, shard_file_keys)
    all_shard_records.extend(shard_entries)
    if corrupt_mode == "duplicate_shard_id":
        target_group = min(corrupt_group, len(groups_payload) - 1)
        target_shard_id = groups_payload[target_group]["shards"][0]
        target_record = next(
            item for item in shard_entries if item["shard_id"] == target_shard_id
        )
        all_shard_records.append(dict(target_record))
    elif corrupt_mode == "missing_entry":
        target_group = min(corrupt_group, len(groups_payload) - 1)
        target_shard_id = groups_payload[target_group]["shards"][0]
        all_shard_records = [
            item
            for item in all_shard_records
            if item["shard_id"] != target_shard_id
        ]
    elif corrupt_mode == "missing_file":
        target_group = min(corrupt_group, len(groups_payload) - 1)
        target_shard_id = groups_payload[target_group]["shards"][0]
        target_record = next(
            item for item in shard_entries if item["shard_id"] == target_shard_id
        )
        (archive_dir / target_record["path"]).unlink(missing_ok=True)
    elif corrupt_mode not in {None}:
        raise ValueError(f"unknown corrupt_mode {corrupt_mode!r}")

    manifest = {
        "format": "component-quality-shards/v1",
        "model_config": dict(MODEL_DEFAULTS),
        "component_batches": component_batches,
        "shards": all_shard_records,
        "groups": groups_payload,
    }
    write_json(archive_dir / "manifest.json", manifest)
    return {
        "archive": str(archive_dir),
        "manifest": str(archive_dir / "manifest.json"),
        "group_count": len(groups_payload),
        "shard_count": int(shard_count),
        "corrupt_mode": corrupt_mode,
        "corrupt_group": corrupt_group if corrupt_mode else None,
    }


def default_scenarios() -> list[ScenarioSpec]:
    return [
        ScenarioSpec(
            name="low_validity",
            component_count=600,
            length_min=32,
            length_max=3072,
            valid_ratio_low=0.10,
            valid_ratio_high=0.34,
            duplicate_rate=0.12,
            wrong_position_rate=0.06,
            seed=20261211,
            high_padding=True,
            boundary_cases=True,
        ),
        ScenarioSpec(
            name="high_validity",
            component_count=600,
            length_min=32,
            length_max=3072,
            valid_ratio_low=0.68,
            valid_ratio_high=0.94,
            duplicate_rate=0.10,
            wrong_position_rate=0.05,
            seed=20261212,
            high_padding=False,
            boundary_cases=True,
        ),
        ScenarioSpec(
            name="high_padding_reordered",
            component_count=700,
            length_min=48,
            length_max=4096,
            valid_ratio_low=0.04,
            valid_ratio_high=0.30,
            duplicate_rate=0.18,
            wrong_position_rate=0.10,
            seed=20261213,
            high_padding=True,
            boundary_cases=True,
        ),
        ScenarioSpec(
            name="boundary_equal_lengths",
            component_count=23,
            length_min=96,
            length_max=96,
            valid_ratio_low=0.03,
            valid_ratio_high=0.25,
            duplicate_rate=0.20,
            wrong_position_rate=0.10,
            seed=20261214,
            equal_lengths=True,
            boundary_cases=True,
            batch_sizes=(1, 3, 5, 7, 7),
        ),
    ]


__all__ = [
    "ScenarioSpec",
    "default_scenarios",
    "generate_scenario",
    "write_sharded_archive",
]
