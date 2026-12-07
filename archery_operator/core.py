"""Partitioned Gather and deterministic Scatter-Add reduction."""

from __future__ import annotations

import json
import math
import struct
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path
from typing import Any, Iterable

import numpy as np

from .common import (
    ROUNDING_MODE,
    InputError,
    dtype_from_name,
    json_write,
    sha256_file,
)


@dataclass(frozen=True)
class Dataset:
    manifest: dict[str, Any]
    manifest_path: Path
    table: np.ndarray
    table_path: Path
    rows: int
    dim: int
    storage_dtype: str
    accumulator_dtype: str
    output_dtype: str
    rounding: str


@dataclass(frozen=True)
class RawEntry:
    frame_id: int
    frame_position: int
    entry_position: int
    source_order: int
    index: Any
    weight: Any
    locator: str


@dataclass
class ParsedInput:
    frames: list[dict[str, Any]]
    entries: list[RawEntry]
    rejections: list[dict[str, Any]]
    rejection_by_source: dict[int, dict[str, Any]]


@dataclass(frozen=True)
class Contribution:
    frame_id: int
    index: int
    source_order: int
    weight_f32: np.float32
    weight_bits: int
    vector_f32: np.ndarray


@dataclass
class BlockKey:
    frame_id: int
    index: int
    count: int
    compensated_vector: np.ndarray
    compensation_vector: np.ndarray
    exact_vector: list[Fraction] = field(repr=False)
    source_orders: list[int] = field(default_factory=list)
    max_abs_error: float = 0.0
    max_error_dimension: int = 0


@dataclass
class ProcessedBlock:
    block_id: int
    source_entries: list[RawEntry]
    contributions: list[Contribution]
    keys: dict[tuple[int, int], BlockKey]
    report: dict[str, Any]
    gather_report: dict[str, Any]
    scatter_report: dict[str, Any]
    error_report: dict[str, Any]


@dataclass
class AnalysisResult:
    dataset: Dataset
    chunk_capacity: int
    parsed: ParsedInput
    processed_blocks: list[ProcessedBlock]
    frame_aggregates: dict[str, Any]
    merge_order: dict[str, Any]
    error_partition: dict[str, Any]
    tree_merge: dict[str, Any]
    provenance: dict[str, Any]
    block_error_report: dict[str, Any]
    meta: dict[str, Any]

    @property
    def frame_vectors(self) -> dict[int, np.ndarray]:
        return {
            int(frame["frame_id"]): np.asarray(
                frame["vector"], dtype=self.dataset.output_dtype
            )
            for frame in self.frame_aggregates["frames"]
        }


def load_dataset(manifest_path: str | Path) -> Dataset:
    path = Path(manifest_path).resolve()
    try:
        with path.open("r", encoding="utf-8") as stream:
            manifest = json.load(stream)
    except FileNotFoundError as exc:
        raise InputError(f"manifest not found: {path}") from exc
    except json.JSONDecodeError as exc:
        raise InputError(f"invalid manifest JSON: {path}: {exc}") from exc

    descriptor = manifest.get("embedding_table")
    if not isinstance(descriptor, dict):
        raise InputError("manifest.embedding_table must be an object")
    for required in ("path", "rows", "dim", "storage_dtype"):
        if required not in descriptor:
            raise InputError(f"embedding_table missing {required!r}")

    table_path = Path(str(descriptor["path"]))
    if not table_path.is_absolute():
        table_path = (path.parent / table_path).resolve()
    if not table_path.exists():
        raise InputError(f"embedding table not found: {table_path}")

    rows = int(descriptor["rows"])
    dim = int(descriptor["dim"])
    storage_dtype = np.dtype(descriptor["storage_dtype"]).name
    dtype_from_name(storage_dtype)
    try:
        table = np.load(table_path, allow_pickle=False)
    except (OSError, ValueError) as exc:
        raise InputError(f"cannot load embedding table: {table_path}: {exc}") from exc
    if table.ndim != 2:
        raise InputError("embedding table must be a 2-D array")
    if table.shape != (rows, dim):
        raise InputError(
            f"embedding table shape {table.shape} does not match descriptor "
            f"({rows}, {dim})"
        )
    if np.dtype(table.dtype).name != storage_dtype:
        raise InputError(
            f"embedding table dtype {table.dtype} does not match storage_dtype "
            f"{storage_dtype}"
        )
    if not np.all(np.isfinite(table)):
        raise InputError("embedding table contains non-finite values")

    accumulator_dtype = np.dtype(
        descriptor.get("accumulator_dtype", "float32")
    ).name
    dtype_from_name(accumulator_dtype)
    output_dtype = np.dtype(descriptor.get("output_dtype", storage_dtype)).name
    dtype_from_name(output_dtype)
    rounding = str(descriptor.get("rounding", ROUNDING_MODE))
    if rounding != ROUNDING_MODE:
        raise InputError(f"unsupported rounding mode: {rounding!r}")

    frames = manifest.get("frames")
    if not isinstance(frames, list):
        raise InputError("manifest.frames must be a list")
    return Dataset(
        manifest=manifest,
        manifest_path=path,
        table=table,
        table_path=table_path,
        rows=rows,
        dim=dim,
        storage_dtype=storage_dtype,
        accumulator_dtype=accumulator_dtype,
        output_dtype=output_dtype,
        rounding=rounding,
    )


def _locator(frame_position: int, entry_position: int | None = None) -> str:
    if entry_position is None:
        return f"frames[{frame_position}]"
    return f"frames[{frame_position}].entries[{entry_position}]"


def _parse_input(dataset: Dataset) -> ParsedInput:
    raw_entries: list[RawEntry] = []
    rejections: list[dict[str, Any]] = []
    rejection_by_source: dict[int, dict[str, Any]] = {}
    frame_reports: list[dict[str, Any]] = []
    frame_ids: set[int] = set()
    source_order = 0

    for frame_position, frame in enumerate(dataset.manifest["frames"]):
        if not isinstance(frame, dict):
            raise InputError(f"frames[{frame_position}] must be an object")
        frame_id = frame.get("frame_id")
        if isinstance(frame_id, bool) or not isinstance(frame_id, int):
            raise InputError(f"frames[{frame_position}].frame_id must be an integer")
        if frame_id in frame_ids:
            raise InputError(f"duplicate frame_id {frame_id}")
        frame_ids.add(frame_id)
        entries = frame.get("entries", [])
        if not isinstance(entries, list):
            raise InputError(f"frames[{frame_position}].entries must be a list")
        if not entries:
            rejection = {
                "code": "EMPTY_FRAME",
                "frame_id": frame_id,
                "frame_position": frame_position,
                "entry_position": None,
                "source_order": None,
                "locator": _locator(frame_position),
                "message": "empty pose frame rejected; processing continues",
            }
            rejections.append(rejection)
        valid_count = 0
        invalid_count = 0
        for entry_position, entry in enumerate(entries):
            locator = _locator(frame_position, entry_position)
            if not isinstance(entry, dict):
                rejection = {
                    "code": "INVALID_ENTRY",
                    "frame_id": frame_id,
                    "frame_position": frame_position,
                    "entry_position": entry_position,
                    "source_order": source_order,
                    "locator": locator,
                    "message": "entry is not an object",
                }
            else:
                index = entry.get("index")
                weight = entry.get("weight")
                rejection = None
                if isinstance(index, bool) or not isinstance(index, int):
                    rejection = {
                        "code": "INDEX_NOT_INTEGER",
                        "frame_id": frame_id,
                        "frame_position": frame_position,
                        "entry_position": entry_position,
                        "source_order": source_order,
                        "locator": locator,
                        "index": index,
                        "message": "keypoint index is not an integer",
                    }
                elif not 0 <= index < dataset.rows:
                    rejection = {
                        "code": "INDEX_OUT_OF_RANGE",
                        "frame_id": frame_id,
                        "frame_position": frame_position,
                        "entry_position": entry_position,
                        "source_order": source_order,
                        "locator": locator,
                        "index": index,
                        "valid_range": [0, dataset.rows - 1],
                        "message": "keypoint index skipped; other entries continue",
                    }
                elif (
                    isinstance(weight, bool)
                    or not isinstance(weight, (int, float))
                    or not math.isfinite(float(weight))
                ):
                    rejection = {
                        "code": "INVALID_WEIGHT",
                        "frame_id": frame_id,
                        "frame_position": frame_position,
                        "entry_position": entry_position,
                        "source_order": source_order,
                        "locator": locator,
                        "weight": weight,
                        "message": "weight is not a finite number",
                    }

            if rejection is not None:
                rejections.append(rejection)
                rejection_by_source[source_order] = rejection
                invalid_count += 1
            else:
                valid_count += 1
            raw_entries.append(
                RawEntry(
                    frame_id=frame_id,
                    frame_position=frame_position,
                    entry_position=entry_position,
                    source_order=source_order,
                    index=(entry.get("index") if isinstance(entry, dict) else None),
                    weight=(entry.get("weight") if isinstance(entry, dict) else None),
                    locator=locator,
                )
            )
            source_order += 1

        frame_reports.append(
            {
                "frame_id": frame_id,
                "frame_position": frame_position,
                "entry_count": len(entries),
                "valid_entry_count": valid_count,
                "invalid_entry_count": invalid_count,
            }
        )

    return ParsedInput(
        frames=frame_reports,
        entries=raw_entries,
        rejections=rejections,
        rejection_by_source=rejection_by_source,
    )


def _source_blocks(entries: list[RawEntry], capacity: int) -> list[list[RawEntry]]:
    if capacity <= 0:
        raise InputError("chunk capacity must be positive")
    return [
        entries[start : start + capacity]
        for start in range(0, len(entries), capacity)
    ]


def _is_valid_entry(
    entry: RawEntry, parsed: ParsedInput, dataset: Dataset
) -> bool:
    rejection = parsed.rejection_by_source.get(entry.source_order)
    return (
        rejection is None
        and isinstance(entry.index, int)
        and not isinstance(entry.index, bool)
        and 0 <= entry.index < dataset.rows
    )


def _block_basic_report(
    block_id: int,
    entries: list[RawEntry],
    parsed: ParsedInput,
    dataset: Dataset,
) -> dict[str, Any]:
    frame_ids = sorted({entry.frame_id for entry in entries})
    frame_counts = Counter(entry.frame_id for entry in entries)
    valid_entries = [
        entry for entry in entries if _is_valid_entry(entry, parsed, dataset)
    ]
    invalid_entries = [entry for entry in entries if entry not in valid_entries]
    valid_counts = Counter(entry.frame_id for entry in valid_entries)
    index_counts = Counter(int(entry.index) for entry in valid_entries)
    invalid_codes = Counter(
        parsed.rejection_by_source[entry.source_order]["code"]
        for entry in invalid_entries
        if entry.source_order in parsed.rejection_by_source
    )
    return {
        "block_id": block_id,
        "source_order_range": [
            entries[0].source_order,
            entries[-1].source_order,
        ],
        "frame_range": [frame_ids[0], frame_ids[-1]],
        "frame_ids": frame_ids,
        "entry_count": len(entries),
        "valid_entry_count": len(valid_entries),
        "invalid_entry_count": len(invalid_entries),
        "invalid_rejection_codes": {
            code: count for code, count in sorted(invalid_codes.items())
        },
        "frame_entry_counts": {
            str(frame_id): frame_counts[frame_id] for frame_id in frame_ids
        },
        "frame_valid_entry_counts": {
            str(frame_id): valid_counts[frame_id] for frame_id in frame_ids
        },
        "keypoint_repetition": {
            str(index): count for index, count in sorted(index_counts.items())
        },
        "unique_keypoint_count": len(index_counts),
        "within_block_duplicate_entries": len(valid_entries) - len(index_counts),
    }


def _float32_bits(value: np.float32) -> int:
    return int(struct.unpack("<I", np.float32(value).tobytes())[0])


def _neumaier_sum_vectors(
    vectors: Iterable[np.ndarray], dim: int
) -> tuple[np.ndarray, np.ndarray]:
    total = np.zeros(dim, dtype=np.float32)
    compensation = np.zeros(dim, dtype=np.float64)
    for vector in vectors:
        value = np.asarray(vector, dtype=np.float32)
        old = total.astype(np.float64)
        candidate = old + value.astype(np.float64)
        use_total = np.abs(old) >= np.abs(value.astype(np.float64))
        compensation += np.where(
            use_total,
            (old - candidate) + value.astype(np.float64),
            (value.astype(np.float64) - candidate) + old,
        )
        total = candidate.astype(np.float32)
    compensated = (total.astype(np.float64) + compensation).astype(np.float32)
    return compensated, compensation


def _exact_sum_vectors(vectors: Iterable[np.ndarray], dim: int) -> list[Fraction]:
    totals = [Fraction(0, 1) for _ in range(dim)]
    for vector in vectors:
        for dimension in range(dim):
            totals[dimension] += Fraction.from_float(float(vector[dimension]))
    return totals


def _exact_add(left: list[Fraction], right: list[Fraction]) -> list[Fraction]:
    return [left[dimension] + right[dimension] for dimension in range(len(left))]


def _quantize_exact(
    value: list[Fraction], dtype_name: str
) -> tuple[np.ndarray, list[dict[str, Any]]]:
    dtype = dtype_from_name(dtype_name)
    limit = float(np.finfo(dtype).max)
    reported: list[float] = []
    events: list[dict[str, Any]] = []
    for dimension, component in enumerate(value):
        clipped = False
        if component > Fraction.from_float(limit):
            numeric = limit
            clipped = True
        elif component < -Fraction.from_float(limit):
            numeric = -limit
            clipped = True
        else:
            numeric = float(component)
        if clipped:
            events.append(
                {
                    "dimension": dimension,
                    "exact_numeric": (
                        float(component)
                        if abs(float(component)) <= 1.7976931348623157e308
                        else ("+overflow" if component > 0 else "-overflow")
                    ),
                    "clamped_to": numeric,
                }
            )
        reported.append(float(np.asarray(numeric, dtype=dtype)))
    return np.asarray(reported, dtype=dtype), events


def _max_error(reported: np.ndarray, exact: list[Fraction]) -> tuple[float, int]:
    if not len(exact):
        return 0.0, 0
    errors = [
        abs(float(reported[dimension]) - float(exact[dimension]))
        for dimension in range(len(exact))
    ]
    dimension = int(np.argmax(errors))
    return float(errors[dimension]), dimension


@dataclass
class _ExactNode:
    node_id: str
    vector: list[Fraction]
    count: int


def _exact_binary_tree(
    leaves: list[_ExactNode], family_prefix: str
) -> tuple[_ExactNode, list[list[dict[str, Any]]]]:
    if not leaves:
        raise ValueError("binary tree needs at least one leaf")
    nodes = leaves
    rounds: list[list[dict[str, Any]]] = []
    level = 0
    while len(nodes) > 1:
        next_nodes: list[_ExactNode] = []
        records: list[dict[str, Any]] = []
        for position in range(0, len(nodes), 2):
            left = nodes[position]
            if position + 1 >= len(nodes):
                next_nodes.append(left)
                continue
            right = nodes[position + 1]
            result_id = f"{family_prefix}:N{level}.{position // 2}"
            combined = _ExactNode(
                node_id=result_id,
                vector=_exact_add(left.vector, right.vector),
                count=left.count + right.count,
            )
            records.append(
                {
                    "level": level,
                    "left_id": left.node_id,
                    "right_id": right.node_id,
                    "result_id": result_id,
                    "left_count": left.count,
                    "right_count": right.count,
                    "result_count": combined.count,
                }
            )
            next_nodes.append(combined)
        if records:
            rounds.append(records)
        nodes = next_nodes
        level += 1
    return nodes[0], rounds


def _process_blocks(
    dataset: Dataset,
    parsed: ParsedInput,
    source_blocks: list[list[RawEntry]],
) -> tuple[list[ProcessedBlock], list[dict[str, Any]]]:
    processed: list[ProcessedBlock] = []
    weighted_saturations: list[dict[str, Any]] = []

    for block_id, entries in enumerate(source_blocks):
        basic = _block_basic_report(block_id, entries, parsed, dataset)
        valid_entries = [
            entry for entry in entries if _is_valid_entry(entry, parsed, dataset)
        ]
        valid_indices = np.asarray(
            [int(entry.index) for entry in valid_entries], dtype=np.int64
        )
        if len(valid_indices):
            gathered = np.asarray(
                dataset.table[valid_indices], dtype=dataset.accumulator_dtype
            )
            weights = np.asarray(
                [float(entry.weight) for entry in valid_entries],
                dtype=dataset.accumulator_dtype,
            )
            products = np.asarray(
                gathered * weights[:, None], dtype=dataset.accumulator_dtype
            )
        else:
            gathered = np.empty(
                (0, dataset.dim), dtype=dataset.accumulator_dtype
            )
            weights = np.empty((0,), dtype=dataset.accumulator_dtype)
            products = np.empty(
                (0, dataset.dim), dtype=dataset.accumulator_dtype
            )

        contributions: list[Contribution] = []
        for entry, weight, product in zip(
            valid_entries, weights, products, strict=True
        ):
            weight_f32 = np.float32(weight)
            vector = np.asarray(product, dtype=np.float32)
            contributions.append(
                Contribution(
                    frame_id=entry.frame_id,
                    index=int(entry.index),
                    source_order=entry.source_order,
                    weight_f32=weight_f32,
                    weight_bits=_float32_bits(weight_f32),
                    vector_f32=vector,
                )
            )
            over = np.flatnonzero(np.abs(vector) > 65504.0)
            if len(over):
                weighted_saturations.append(
                    {
                        "stage": "weighted_contribution",
                        "frame_id": entry.frame_id,
                        "index": int(entry.index),
                        "source_order": entry.source_order,
                        "dimensions": [int(value) for value in over.tolist()],
                    }
                )

        grouped: dict[tuple[int, int], list[Contribution]] = defaultdict(list)
        for contribution in contributions:
            grouped[(contribution.frame_id, contribution.index)].append(
                contribution
            )

        block_keys: dict[tuple[int, int], BlockKey] = {}
        scatter_keys: list[dict[str, Any]] = []
        block_saturations: list[dict[str, Any]] = []
        for (frame_id, index), group in sorted(
            grouped.items(), key=lambda item: (item[0][0], item[0][1])
        ):
            ordered = sorted(
                group,
                key=lambda item: (
                    item.weight_bits,
                    item.vector_f32.tobytes(),
                    item.source_order,
                ),
            )
            compensated, compensation = _neumaier_sum_vectors(
                [item.vector_f32 for item in ordered], dataset.dim
            )
            exact = _exact_sum_vectors(
                [item.vector_f32 for item in ordered], dataset.dim
            )
            max_error, max_dimension = _max_error(compensated, exact)
            block_key = BlockKey(
                frame_id=frame_id,
                index=index,
                count=len(group),
                compensated_vector=compensated,
                compensation_vector=compensation,
                exact_vector=exact,
                source_orders=sorted(item.source_order for item in group),
                max_abs_error=max_error,
                max_error_dimension=max_dimension,
            )
            block_keys[(frame_id, index)] = block_key
            saturated_dimensions = [
                dimension
                for dimension, component in enumerate(exact)
                if abs(component) > Fraction.from_float(65504.0)
            ]
            for dimension in saturated_dimensions:
                block_saturations.append(
                    {
                        "stage": "block_key_sum",
                        "block_id": block_id,
                        "frame_id": frame_id,
                        "index": index,
                        "dimension": dimension,
                    }
                )
            scatter_keys.append(
                {
                    "frame_id": frame_id,
                    "index": index,
                    "count": len(group),
                    "accumulator_dtype": dataset.accumulator_dtype,
                    "value": [float(value) for value in compensated.tolist()],
                    "compensation": [
                        float(value) for value in compensation.tolist()
                    ],
                    "max_abs_error_vs_exact": max_error,
                    "max_error_dimension": max_dimension,
                    "saturated_dimensions": saturated_dimensions,
                    "source_orders": sorted(
                        item.source_order for item in group
                    ),
                }
            )

        invalid_index_skips = sum(
            1
            for entry in entries
            if parsed.rejection_by_source.get(entry.source_order, {}).get("code")
            == "INDEX_OUT_OF_RANGE"
        )
        invalid_weight_skips = sum(
            1
            for entry in entries
            if parsed.rejection_by_source.get(entry.source_order, {}).get("code")
            == "INVALID_WEIGHT"
        )
        other_invalid_skips = len(entries) - len(valid_entries) - (
            invalid_index_skips + invalid_weight_skips
        )
        storage_itemsize = np.dtype(dataset.storage_dtype).itemsize
        gather_report = {
            "block_id": block_id,
            "frame_range": basic["frame_range"],
            "entries_considered": len(entries),
            "gather_calls": 1 if len(valid_entries) else 0,
            "rows_read": len(valid_entries),
            "embedding_elements_read": len(valid_entries) * dataset.dim,
            "embedding_bytes_read": (
                len(valid_entries) * dataset.dim * storage_itemsize
            ),
            "weight_elements_read": len(valid_entries),
            "invalid_index_skips": invalid_index_skips,
            "invalid_weight_skips": invalid_weight_skips,
            "other_invalid_skips": other_invalid_skips,
            "invalid_skip_total": len(entries) - len(valid_entries),
            "unique_frame_key_pairs": len(grouped),
        }
        scatter_report = {
            "block_id": block_id,
            "frame_range": basic["frame_range"],
            "block_local_grouping_rule": (
                "sort by keypoint index ascending; ties sorted by "
                "float32 weight bits, embedding bytes, source_order"
            ),
            "cross_block_keys_are_not_folded_here": True,
            "keys": scatter_keys,
        }
        block_error = {
            "block_id": block_id,
            "frame_range": basic["frame_range"],
            "keys": [
                {
                    "frame_id": key.frame_id,
                    "index": key.index,
                    "count": key.count,
                    "max_abs_error_vs_exact": key.max_abs_error,
                    "max_error_dimension": key.max_error_dimension,
                }
                for key in sorted(
                    block_keys.values(),
                    key=lambda value: (value.frame_id, value.index),
                )
            ],
            "saturations": block_saturations,
        }
        processed.append(
            ProcessedBlock(
                block_id=block_id,
                source_entries=entries,
                contributions=contributions,
                keys=block_keys,
                report=basic,
                gather_report=gather_report,
                scatter_report=scatter_report,
                error_report=block_error,
            )
        )

    return processed, weighted_saturations


def _canonical_reduction(
    dataset: Dataset, processed_blocks: list[ProcessedBlock]
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any], dict[str, Any]]:
    all_contributions: list[Contribution] = [
        contribution
        for block in processed_blocks
        for contribution in block.contributions
    ]
    grouped: dict[tuple[int, int], list[Contribution]] = defaultdict(list)
    for contribution in all_contributions:
        grouped[(contribution.frame_id, contribution.index)].append(contribution)

    block_for_source = {
        contribution.source_order: block.block_id
        for block in processed_blocks
        for contribution in block.contributions
    }
    key_roots: dict[tuple[int, int], _ExactNode] = {}
    merge_frames: dict[int, list[dict[str, Any]]] = defaultdict(list)
    error_frames: dict[int, list[dict[str, Any]]] = defaultdict(list)
    provenance_records: dict[str, Any] = {}
    global_max_error = 0.0
    global_max_location: dict[str, Any] | None = None
    final_saturations: list[dict[str, Any]] = []

    for (frame_id, index), group in sorted(
        grouped.items(), key=lambda item: (item[0][0], item[0][1])
    ):
        ordered = sorted(group, key=lambda item: item.source_order)
        leaves = [
            _ExactNode(
                node_id=f"F{frame_id}:K{index}:E{item.source_order}",
                vector=[
                    Fraction.from_float(float(component))
                    for component in item.vector_f32
                ],
                count=1,
            )
            for item in ordered
        ]
        root, rounds = _exact_binary_tree(
            leaves, family_prefix=f"F{frame_id}:K{index}"
        )
        reported, saturation_components = _quantize_exact(
            root.vector, dataset.output_dtype
        )
        for event in saturation_components:
            final_saturations.append(
                {
                    "stage": "final_key_sum",
                    "frame_id": frame_id,
                    "index": index,
                    **event,
                }
            )
        max_error, max_dimension = _max_error(reported, root.vector)
        component_errors = [
            abs(float(reported[dimension]) - float(root.vector[dimension]))
            for dimension in range(dataset.dim)
        ]
        mean_error = sum(component_errors) / dataset.dim
        merge_records = {
            "frame_id": frame_id,
            "index": index,
            "count": len(ordered),
            "source_orders": [item.source_order for item in ordered],
            "leaf_ids": [leaf.node_id for leaf in leaves],
            "rounds": rounds,
            "result_id": root.node_id,
        }
        error_record = {
            "frame_id": frame_id,
            "index": index,
            "count": len(ordered),
            "max_abs_error": max_error,
            "mean_abs_error": mean_error,
            "max_error_dimension": max_dimension,
            "max_error_location": {
                "frame_id": frame_id,
                "index": index,
                "dimension": max_dimension,
            },
            "reported_vector": [float(value) for value in reported.tolist()],
            "saturated_dimensions": [
                int(event["dimension"]) for event in saturation_components
            ],
        }
        key_roots[(frame_id, index)] = root
        merge_frames[frame_id].append(merge_records)
        error_frames[frame_id].append(error_record)
        provenance_key = f"{frame_id}:{index}"
        block_memberships: dict[int, list[Contribution]] = defaultdict(list)
        for contribution in group:
            block_memberships[block_for_source[contribution.source_order]].append(
                contribution
            )
        provenance_records[provenance_key] = {
            "frame_id": frame_id,
            "index": index,
            "count": len(ordered),
            "source_orders": [item.source_order for item in ordered],
            "final_reported_vector": [
                float(value) for value in reported.tolist()
            ],
            "max_abs_error": max_error,
            "max_error_location": {
                "frame_id": frame_id,
                "index": index,
                "dimension": max_dimension,
            },
            "blocks": [
                {
                    "block_id": block_id,
                    "count": len(members),
                    "source_orders": sorted(
                        item.source_order for item in members
                    ),
                    "max_abs_error_vs_exact": next(
                        (
                            block_key.max_abs_error
                            for (key_frame, key_index), block_key in processed_blocks[
                                block_id
                            ].keys.items()
                            if key_frame == frame_id and key_index == index
                        ),
                        0.0,
                    ),
                }
                for block_id, members in sorted(block_memberships.items())
            ],
        }
        if max_error > global_max_error:
            global_max_error = max_error
            global_max_location = {"scope": "keypoint", **error_record["max_error_location"]}

    frame_records: list[dict[str, Any]] = []
    frame_error_records: list[dict[str, Any]] = []
    frame_groups: dict[int, list[dict[str, Any]]] = defaultdict(list)
    for (frame_id, index), root in sorted(key_roots.items()):
        key_record = next(
            record
            for record in merge_frames[frame_id]
            if record["index"] == index
        )
        frame_groups[frame_id].append(key_record)

    for frame_id, keys in sorted(frame_groups.items()):
        total = [Fraction(0, 1) for _ in range(dataset.dim)]
        for key in keys:
            total = _exact_add(total, key_roots[(frame_id, key["index"])].vector)
        reported, saturation_components = _quantize_exact(
            total, dataset.output_dtype
        )
        for event in saturation_components:
            final_saturations.append(
                {
                    "stage": "frame_vector_sum",
                    "frame_id": frame_id,
                    "index": None,
                    **event,
                }
            )
        max_error, max_dimension = _max_error(reported, total)
        frame_error_records.append(
            {
                "frame_id": frame_id,
                "max_abs_error": max_error,
                "max_error_dimension": max_dimension,
                "max_error_location": {
                    "frame_id": frame_id,
                    "dimension": max_dimension,
                },
                "reported_vector": [float(value) for value in reported.tolist()],
                "saturated_dimensions": [
                    int(event["dimension"])
                    for event in saturation_components
                ],
            }
        )
        frame_records.append(
            {
                "frame_id": frame_id,
                "vector": [float(value) for value in reported.tolist()],
                "output_dtype": dataset.output_dtype,
                "index_counts": {
                    str(key["index"]): key["count"]
                    for key in sorted(keys, key=lambda item: item["index"])
                },
                "valid_index_count": sum(key["count"] for key in keys),
                "unique_keypoint_count": len(keys),
            }
        )
        if max_error > global_max_error:
            global_max_error = max_error
            global_max_location = {
                "scope": "frame_vector",
                **frame_error_records[-1]["max_error_location"],
            }

    frame_aggregates = {
        "schema_version": 1,
        "rounding": dataset.rounding,
        "output_dtype": dataset.output_dtype,
        "frame_order": "frame_id ascending; empty frames listed in rejections",
        "frames": frame_records,
    }

    merge_order = {
        "schema_version": 1,
        "leaf_order": "source_order ascending; no block ids",
        "tree_rule": "fixed adjacent-pair binary reduction per frame/key",
        "frames": [
            {
                "frame_id": frame_id,
                "keys": sorted(keys, key=lambda item: item["index"]),
            }
            for frame_id, keys in sorted(merge_frames.items())
        ],
    }
    error_partition = {
        "schema_version": 1,
        "rounding": dataset.rounding,
        "output_dtype": dataset.output_dtype,
        "reference": "exact rational sum of float32 weighted contributions",
        "global": {
            "max_abs_error": global_max_error,
            "max_error_location": global_max_location,
        },
        "frame_vectors": frame_error_records,
        "frames": [
            {
                "frame_id": frame_id,
                "keys": sorted(keys, key=lambda item: item["index"]),
            }
            for frame_id, keys in sorted(error_frames.items())
        ],
        "saturations": sorted(
            final_saturations,
            key=lambda item: (
                item["stage"],
                item["frame_id"],
                -1 if item.get("index") is None else item["index"],
                item["dimension"],
            ),
        ),
    }
    provenance = {
        "schema_version": 1,
        "query_key_format": "frame_id:index",
        "keys": provenance_records,
    }
    return frame_aggregates, merge_order, error_partition, provenance


def _operational_tree(
    dataset: Dataset, processed_blocks: list[ProcessedBlock]
) -> dict[str, Any]:
    by_frame: dict[int, dict[int, list[tuple[int, BlockKey]]]] = defaultdict(
        lambda: defaultdict(list)
    )
    for block in processed_blocks:
        for (frame_id, index), key in block.keys.items():
            by_frame[frame_id][index].append((block.block_id, key))

    frame_records: list[dict[str, Any]] = []
    for frame_id, keys in sorted(by_frame.items()):
        key_records: list[dict[str, Any]] = []
        for index, block_keys in sorted(keys.items()):
            leaves = [
                _ExactNode(
                    node_id=f"F{frame_id}:K{index}:B{block_id}",
                    vector=block_key.exact_vector,
                    count=block_key.count,
                )
                for block_id, block_key in sorted(block_keys)
            ]
            root, rounds = _exact_binary_tree(
                leaves, family_prefix=f"F{frame_id}:K{index}:OP"
            )
            reported, _ = _quantize_exact(
                root.vector, dataset.output_dtype
            )
            key_records.append(
                {
                    "index": index,
                    "count": root.count,
                    "leaf_blocks": [
                        {
                            "block_id": block_id,
                            "count": block_key.count,
                        }
                        for block_id, block_key in sorted(block_keys)
                    ],
                    "rounds": rounds,
                    "result_id": root.node_id,
                    "value": [float(value) for value in reported.tolist()],
                }
            )
        frame_records.append({"frame_id": frame_id, "keys": key_records})
    return {
        "schema_version": 1,
        "tree_rule": (
            "adjacent-pair binary reduction over ascending block_id leases "
            "for each frame/key; block-local duplicate folding happens first"
        ),
        "frame_vectors_use": (
            "dimension-wise exact sum across keypoint key results, then "
            "one output quantization"
        ),
        "frames": frame_records,
    }


def analyze_dataset(dataset: Dataset, chunk_capacity: int) -> AnalysisResult:
    if chunk_capacity <= 0:
        raise InputError("chunk capacity must be positive")
    parsed = _parse_input(dataset)
    blocks = _source_blocks(parsed.entries, chunk_capacity)
    processed, weighted_saturations = _process_blocks(dataset, parsed, blocks)
    frame_aggs, merge_order, error_partition, provenance = _canonical_reduction(
        dataset, processed
    )
    operational = _operational_tree(dataset, processed)
    error_partition["saturations"] = sorted(
        weighted_saturations + error_partition["saturations"],
        key=lambda item: (
            item["stage"],
            item["frame_id"],
            item["index"],
            item.get("source_order", -1),
            item.get("dimension", -1),
        ),
    )
    block_error_report = {
        "schema_version": 1,
        "rounding": dataset.rounding,
        "blocks": [block.error_report for block in processed],
    }
    basic_blocks = [block.report for block in processed]
    gather_ledger = {
        "schema_version": 1,
        "blocks": [block.gather_report for block in processed],
    }
    scatter_blocks = {
        "schema_version": 1,
        "blocks": [block.scatter_report for block in processed],
    }
    rejections = {
        "schema_version": 1,
        "rejections": parsed.rejections,
    }
    meta = {
        "chunk_capacity": chunk_capacity,
        "input_manifest": str(dataset.manifest_path),
        "input_manifest_sha256": sha256_file(dataset.manifest_path),
        "embedding_table": str(dataset.table_path),
        "embedding_table_sha256": sha256_file(dataset.table_path),
        "frame_count": len(parsed.frames),
        "total_source_entries": len(parsed.entries),
        "valid_entries": sum(len(block.contributions) for block in processed),
        "rejected_entries": len(parsed.rejections),
        "block_count": len(processed),
        "storage_dtype": dataset.storage_dtype,
        "accumulator_dtype": dataset.accumulator_dtype,
        "output_dtype": dataset.output_dtype,
        "rounding": dataset.rounding,
    }
    return AnalysisResult(
        dataset=dataset,
        chunk_capacity=chunk_capacity,
        parsed=parsed,
        processed_blocks=processed,
        frame_aggregates=frame_aggs,
        merge_order=merge_order,
        error_partition=error_partition,
        tree_merge=operational,
        provenance=provenance,
        block_error_report=block_error_report,
        meta=meta,
    )


def result_reports(result: AnalysisResult) -> dict[str, Any]:
    return {
        "chunk_capacity": result.chunk_capacity,
        "meta": result.meta,
        "rejections": {
            "schema_version": 1,
            "rejections": result.parsed.rejections,
        },
        "blocks": {
            "schema_version": 1,
            "chunk_rule": "flattened source entries split by chunk_capacity",
            "chunk_capacity": result.chunk_capacity,
            "blocks": [block.report for block in result.processed_blocks],
        },
        "gather_ledger": {
            "schema_version": 1,
            "blocks": [
                block.gather_report for block in result.processed_blocks
            ],
        },
        "scatter_add_blocks": {
            "schema_version": 1,
            "blocks": [
                block.scatter_report for block in result.processed_blocks
            ],
        },
        "tree_merge": result.tree_merge,
        "frame_aggregates": result.frame_aggregates,
        "merge_order": result.merge_order,
        "error_partition": result.error_partition,
        "block_error_report": result.block_error_report,
        "provenance": result.provenance,
    }


def write_analysis(result: AnalysisResult, output_dir: str | Path) -> dict[str, str]:
    output_path = Path(output_dir)
    output_path.mkdir(parents=True, exist_ok=True)
    reports = result_reports(result)
    file_names = {
        "meta": "run_meta.json",
        "rejections": "rejections.json",
        "blocks": "blocks.json",
        "gather_ledger": "gather_ledger.json",
        "scatter_add_blocks": "scatter_add_blocks.json",
        "tree_merge": "tree_merge.json",
        "frame_aggregates": "frame_aggregates.json",
        "merge_order": "merge_order.json",
        "error_partition": "error_partition.json",
        "block_error_report": "block_error_report.json",
        "provenance": "provenance.json",
    }
    paths: dict[str, str] = {}
    for key, filename in file_names.items():
        path = output_path / filename
        json_write(path, reports[key])
        paths[key] = filename
    return paths
