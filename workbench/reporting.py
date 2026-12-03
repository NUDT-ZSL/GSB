"""Build the stable workbench report and save deterministic artifacts."""

from __future__ import annotations

import hashlib
import json
import os
import time
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .activations import (
    ActivationTrace,
    apply_activation,
    serializable_intermediates,
    whole_activation_reference,
)
from .config import WorkbenchConfig
from .generator import generate_embedding, generate_partition, validate_partition
from .layout import (
    c_strides_elements,
    chunk_to_layout,
    sequence_axis,
    target_flat_runs,
    target_shape_and_permutation,
    target_slice,
    whole_to_layout_reference,
)
from .timing import (
    TIMING_MODEL,
    estimate_activation_ns,
    estimate_transpose_ns,
    timing_payload,
)


ARTIFACT_FILES = {
    "embedding": "sample_embedding.npy",
    "chunked_activation": "chunked_activation.npy",
    "reference_activation": "activation_reference.npy",
    "chunked_transpose": "transposed_chunked.npy",
    "reference_transpose": "transposed_reference.npy",
}

ACCOUNTING_DEFINITION = {
    "activation_read_bytes": (
        "logical bytes of the original embedding chunk read by the activation stage"
    ),
    "activation_write_bytes": (
        "activation output bytes plus retained GELU/ReLU intermediate bytes"
    ),
    "transpose_read_bytes": "logical bytes of the block activation consumed by layout transform",
    "transpose_write_bytes": (
        "bytes written to the per-block C-contiguous layout buffer plus bytes "
        "written into the final target tensor"
    ),
    "note": (
        "These are deterministic logical traffic counts, not hardware counters. "
        "They intentionally ignore allocator metadata and cache effects so chunk "
        "configurations can be compared reproducibly."
    ),
}


@dataclass(slots=True)
class WorkbenchResult:
    report: dict
    embedding: np.ndarray
    chunked_activation: np.ndarray
    reference_activation: np.ndarray
    chunked_transpose: np.ndarray
    reference_transpose: np.ndarray


def array_sha256(values: np.ndarray) -> str:
    contiguous = np.ascontiguousarray(values)
    return hashlib.sha256(contiguous.tobytes(order="C")).hexdigest()


def array_stats(values: np.ndarray) -> dict:
    contiguous = np.ascontiguousarray(values)
    return {
        "shape": [int(v) for v in contiguous.shape],
        "dtype": str(contiguous.dtype),
        "min": float(np.min(contiguous)),
        "max": float(np.max(contiguous)),
        "mean": float(np.mean(contiguous)),
        "sum": float(np.sum(contiguous)),
        "nonzero_count": int(np.count_nonzero(contiguous)),
        "sha256": array_sha256(contiguous),
    }


def _block_for_residue(residue: int, chunk_size: int) -> int:
    return int(residue) // int(chunk_size)


def _activation_location(
    block: dict,
    local_residue: int,
    embedding_index: int,
    candidate_value: float,
    reference_value: float,
    absolute_error: float,
) -> dict:
    return {
        "block_index": int(block["block_index"]),
        "block_local_residue": int(local_residue),
        "residue": int(block["start_residue"]) + int(local_residue),
        "embedding_index": int(embedding_index),
        "is_tail_remainder": bool(block["is_tail_remainder"]),
        "chunked_value": float(candidate_value),
        "reference_value": float(reference_value),
        "abs_error": float(absolute_error),
    }


def _transpose_location(
    block: dict,
    position: tuple[int, ...],
    candidate_value: float,
    reference_value: float,
    absolute_error: float,
    config: WorkbenchConfig,
) -> dict:
    if config.target_layout == "heads_head_dim_sequence":
        head, head_dim_index, local_residue = (int(v) for v in position)
    else:
        head, local_residue, head_dim_index = (int(v) for v in position)

    residue = int(block["start_residue"]) + local_residue
    return {
        "block_index": int(block["block_index"]),
        "head": head,
        "head_dim_index": head_dim_index,
        "embedding_index": head * config.head_dim + head_dim_index,
        "block_local_residue": local_residue,
        "residue": residue,
        "is_tail_remainder": bool(block["is_tail_remainder"]),
        "chunked_value": float(candidate_value),
        "reference_value": float(reference_value),
        "abs_error": float(absolute_error),
    }


def _activation_block_comparison(
    candidate: np.ndarray,
    reference: np.ndarray,
    block: dict,
    tolerance: float,
) -> dict:
    difference = np.abs(candidate - reference)
    max_abs_error = float(np.max(difference))
    maximum_position = tuple(int(v) for v in np.unravel_index(np.argmax(difference), difference.shape))
    local_residue, embedding_index = maximum_position
    maximum_location = _activation_location(
        block,
        local_residue,
        embedding_index,
        candidate[local_residue, embedding_index],
        reference[local_residue, embedding_index],
        max_abs_error,
    )

    mismatch_mask = difference > tolerance
    mismatch_count = int(np.count_nonzero(mismatch_mask))
    first_mismatch_location = None
    if mismatch_count:
        first_position = tuple(
            int(v) for v in np.argwhere(mismatch_mask)[0]
        )
        local_row, embedding_index = first_position
        first_mismatch_location = _activation_location(
            block,
            local_row,
            embedding_index,
            candidate[local_row, embedding_index],
            reference[local_row, embedding_index],
            float(difference[local_row, embedding_index]),
        )

    return {
        "block_index": int(block["block_index"]),
        "start_residue": int(block["start_residue"]),
        "end_residue_exclusive": int(block["end_residue_exclusive"]),
        "length": int(block["length"]),
        "is_tail_remainder": bool(block["is_tail_remainder"]),
        "max_abs_error": max_abs_error,
        "mean_abs_error": float(np.mean(difference)),
        "mismatch_count_above_tolerance": mismatch_count,
        "max_abs_error_location": maximum_location,
        "first_mismatch_location": first_mismatch_location,
    }


def _transpose_block_comparison(
    candidate: np.ndarray,
    reference: np.ndarray,
    block: dict,
    config: WorkbenchConfig,
) -> dict:
    difference = np.abs(candidate - reference)
    max_abs_error = float(np.max(difference))
    maximum_position = tuple(int(v) for v in np.unravel_index(np.argmax(difference), difference.shape))
    maximum_location = _transpose_location(
        block,
        maximum_position,
        candidate[maximum_position],
        reference[maximum_position],
        max_abs_error,
        config,
    )

    mismatch_mask = difference > config.comparison_tolerance
    mismatch_count = int(np.count_nonzero(mismatch_mask))
    first_mismatch_location = None
    if mismatch_count:
        first_position = tuple(int(v) for v in np.argwhere(mismatch_mask)[0])
        first_mismatch_location = _transpose_location(
            block,
            first_position,
            candidate[first_position],
            reference[first_position],
            float(difference[first_position]),
            config,
        )

    return {
        "block_index": int(block["block_index"]),
        "start_residue": int(block["start_residue"]),
        "end_residue_exclusive": int(block["end_residue_exclusive"]),
        "length": int(block["length"]),
        "is_tail_remainder": bool(block["is_tail_remainder"]),
        "max_abs_error": max_abs_error,
        "mean_abs_error": float(np.mean(difference)),
        "mismatch_count_above_tolerance": mismatch_count,
        "max_abs_error_location": maximum_location,
        "first_mismatch_location": first_mismatch_location,
    }


def _global_activation_comparison(
    candidate: np.ndarray,
    reference: np.ndarray,
    blocks: list[dict],
    config: WorkbenchConfig,
) -> dict:
    difference = np.abs(candidate - reference)
    max_abs_error = float(np.max(difference))
    position = tuple(int(v) for v in np.unravel_index(np.argmax(difference), difference.shape))
    residue, embedding_index = position
    block = blocks[_block_for_residue(residue, config.chunk_size)]
    maximum_location = _activation_location(
        block,
        residue - block["start_residue"],
        embedding_index,
        candidate[residue, embedding_index],
        reference[residue, embedding_index],
        max_abs_error,
    )

    mismatch_mask = difference > config.comparison_tolerance
    mismatch_count = int(np.count_nonzero(mismatch_mask))
    first_mismatch_location = None
    if mismatch_count:
        first_position = tuple(int(v) for v in np.argwhere(mismatch_mask)[0])
        first_residue, first_embedding_index = first_position
        first_block = blocks[_block_for_residue(first_residue, config.chunk_size)]
        first_mismatch_location = _activation_location(
            first_block,
            first_residue - first_block["start_residue"],
            first_embedding_index,
            candidate[first_residue, first_embedding_index],
            reference[first_residue, first_embedding_index],
            float(difference[first_residue, first_embedding_index]),
        )

    return {
        "comparison_tolerance": float(config.comparison_tolerance),
        "max_abs_error": max_abs_error,
        "max_abs_error_location": maximum_location,
        "mismatch_count_above_tolerance": mismatch_count,
        "first_mismatch_location": first_mismatch_location,
    }


def _global_transpose_comparison(
    candidate: np.ndarray,
    reference: np.ndarray,
    blocks: list[dict],
    config: WorkbenchConfig,
) -> dict:
    difference = np.abs(candidate - reference)
    max_abs_error = float(np.max(difference))
    position = tuple(int(v) for v in np.unravel_index(np.argmax(difference), difference.shape))
    if config.target_layout == "heads_head_dim_sequence":
        _, _, residue = position
    else:
        _, residue, _ = position
    block = blocks[_block_for_residue(residue, config.chunk_size)]
    maximum_location = _transpose_location(
        block,
        position,
        candidate[position],
        reference[position],
        max_abs_error,
        config,
    )

    mismatch_mask = difference > config.comparison_tolerance
    mismatch_count = int(np.count_nonzero(mismatch_mask))
    first_mismatch_location = None
    if mismatch_count:
        first_position = tuple(int(v) for v in np.argwhere(mismatch_mask)[0])
        if config.target_layout == "heads_head_dim_sequence":
            _, _, first_residue = first_position
        else:
            _, first_residue, _ = first_position
        first_block = blocks[_block_for_residue(first_residue, config.chunk_size)]
        first_mismatch_location = _transpose_location(
            first_block,
            first_position,
            candidate[first_position],
            reference[first_position],
            float(difference[first_position]),
            config,
        )

    return {
        "comparison_tolerance": float(config.comparison_tolerance),
        "max_abs_error": max_abs_error,
        "max_abs_error_location": maximum_location,
        "mismatch_count_above_tolerance": mismatch_count,
        "first_mismatch_location": first_mismatch_location,
    }


def _near_saturation(values: np.ndarray, block: dict, threshold: float) -> dict:
    absolute_values = np.abs(values)
    mask = absolute_values >= threshold
    locations = []
    for local_residue, embedding_index in np.argwhere(mask):
        local_residue = int(local_residue)
        embedding_index = int(embedding_index)
        locations.append(
            {
                "block_local_residue": local_residue,
                "residue": int(block["start_residue"]) + local_residue,
                "embedding_index": embedding_index,
                "input_value": float(values[local_residue, embedding_index]),
            }
        )
    return {
        "criterion": "abs(input_value) >= saturation_threshold",
        "threshold": float(threshold),
        "exists": bool(locations),
        "count": len(locations),
        "max_abs_input": float(np.max(absolute_values)),
        "locations": locations,
    }


def _block_memory_and_timing(
    trace: ActivationTrace,
    input_nbytes: int,
    layout_bytes: int,
    activation: str,
    measured_activation_ns: int | None,
    measured_transpose_ns: int | None,
) -> tuple[dict, dict]:
    activation_read = int(input_nbytes)
    activation_write = int(trace.output.nbytes + trace.intermediate_write_bytes)
    activation_memory = {
        "input_read_bytes": activation_read,
        "activation_output_write_bytes": int(trace.output.nbytes),
        "intermediate_write_bytes": int(trace.intermediate_write_bytes),
        "total_read_bytes": activation_read,
        "total_write_bytes": activation_write,
        "total_bytes": activation_read + activation_write,
    }
    activation_timing = timing_payload(
        estimate_activation_ns(
            activation,
            activation_read,
            activation_write,
            int(trace.output.size),
        ),
        measured_activation_ns,
    )

    transpose_read = int(trace.output.nbytes)
    transpose_write = int(2 * layout_bytes)
    transpose_memory = {
        "activation_read_bytes": transpose_read,
        "chunk_layout_write_bytes": int(layout_bytes),
        "target_tensor_write_bytes": int(layout_bytes),
        "total_read_bytes": transpose_read,
        "total_write_bytes": transpose_write,
        "total_bytes": transpose_read + transpose_write,
    }
    transpose_timing = timing_payload(
        estimate_transpose_ns(
            transpose_read,
            transpose_write,
            int(trace.output.size),
        ),
        measured_transpose_ns,
    )
    return {**activation_memory, "timing": activation_timing}, {
        **transpose_memory,
        "timing": transpose_timing,
    }


def build_workbench(
    config: WorkbenchConfig, embedding: np.ndarray | None = None
) -> WorkbenchResult:
    """Run the chunked path and the independent whole-sequence reference."""

    if embedding is None:
        embedding = generate_embedding(config)
    else:
        embedding = np.ascontiguousarray(embedding, dtype=np.float64)
        if embedding.shape != (config.sequence_length, config.embedding_dim):
            raise ValueError(
                "embedding shape does not match configuration: "
                f"got {embedding.shape}, expected "
                f"{(config.sequence_length, config.embedding_dim)}"
            )
        if not np.all(np.isfinite(embedding)):
            raise ValueError("embedding contains non-finite values")

    blocks = generate_partition(config.sequence_length, config.chunk_size)
    coverage = validate_partition(
        config.sequence_length, config.chunk_size, blocks
    )
    if not coverage["valid"]:
        raise RuntimeError(f"invalid sequence partition: {coverage}")

    target_shape, _ = target_shape_and_permutation(config)
    target = np.empty(target_shape, dtype=np.float64)
    chunked_activation = np.empty(
        (config.sequence_length, config.embedding_dim), dtype=np.float64
    )

    activation_blocks: list[dict] = []
    transpose_blocks: list[dict] = []
    block_layouts: list[np.ndarray] = []
    accounting_blocks: list[dict] = []

    for block in blocks:
        start = int(block["start_residue"])
        end = int(block["end_residue_exclusive"])
        length = int(block["length"])
        chunk_input = embedding[start:end]

        activation_start_ns = time.perf_counter_ns()
        trace = apply_activation(chunk_input, config.activation)
        activation_elapsed_ns = time.perf_counter_ns() - activation_start_ns
        chunked_activation[start:end] = trace.output

        activation_sha = array_sha256(trace.output)
        block_activation = {
            "block_index": int(block["block_index"]),
            "start_residue": start,
            "end_residue_exclusive": end,
            "end_residue_inclusive": int(block["end_residue_inclusive"]),
            "length": length,
            "is_tail_remainder": bool(block["is_tail_remainder"]),
            "shape": [length, config.embedding_dim],
            "activation_values": trace.output.tolist(),
            "activation_sha256": activation_sha,
            "intermediates": serializable_intermediates(trace),
            "near_saturation": _near_saturation(
                chunk_input, block, config.saturation_threshold
            ),
        }

        transpose_start_ns = time.perf_counter_ns()
        layout = chunk_to_layout(trace.output, config)
        destination = target_slice(target, config, start, end)
        destination[...] = layout.values
        transpose_elapsed_ns = time.perf_counter_ns() - transpose_start_ns
        block_layouts.append(layout.values)

        destination_strides_elements = tuple(
            int(v) // destination.itemsize for v in destination.strides
        )
        runs = target_flat_runs(config, start, end)
        runs.sort(key=lambda item: item["flat_start"])
        transpose_block = {
            "block_index": int(block["block_index"]),
            "start_residue": start,
            "end_residue_exclusive": end,
            "length": length,
            "is_tail_remainder": bool(block["is_tail_remainder"]),
            "source_activation_shape": [length, config.embedding_dim],
            "reshaped_source_strides_elements": list(
                layout.source_strides_elements
            ),
            "chunk_layout_shape": [int(v) for v in layout.values.shape],
            "chunk_layout_strides_elements": list(
                c_strides_elements(layout.values.shape)
            ),
            "chunk_layout_strides_bytes": [
                int(v) * layout.values.itemsize
                for v in c_strides_elements(layout.values.shape)
            ],
            "chunk_layout_c_contiguous": bool(layout.values.flags.c_contiguous),
            "transpose_view_strides_elements": list(
                layout.transpose_view_strides_elements
            ),
            "source_strides_elements": list(layout.source_strides_elements),
            "target_slice_shape": [int(v) for v in destination.shape],
            "target_slice_strides_elements": list(destination_strides_elements),
            "target_slice_strides_bytes": [
                int(v) * destination.itemsize
                for v in destination_strides_elements
            ],
            "target_flat_index_runs": runs,
            "target_flat_index_run_count": len(runs),
            "target_element_count": int(layout.values.size),
            "target_flat_index_ascending_within_block": True,
            "chunk_layout_values": layout.values.tolist(),
            "chunk_layout_sha256": array_sha256(layout.values),
        }

        activation_memory, transpose_memory = _block_memory_and_timing(
            trace=trace,
            input_nbytes=chunk_input.nbytes,
            layout_bytes=layout.values.nbytes,
            activation=config.activation,
            measured_activation_ns=(
                activation_elapsed_ns if config.timing_mode == "measured" else None
            ),
            measured_transpose_ns=(
                transpose_elapsed_ns if config.timing_mode == "measured" else None
            ),
        )
        block_activation["memory"] = activation_memory
        block_activation["timing"] = activation_memory["timing"]
        transpose_block["memory"] = transpose_memory
        transpose_block["timing"] = transpose_memory["timing"]

        combined = {
            "block_index": int(block["block_index"]),
            "is_tail_remainder": bool(block["is_tail_remainder"]),
            "activation": {
                "read_bytes": activation_memory["total_read_bytes"],
                "write_bytes": activation_memory["total_write_bytes"],
                "estimated_ns": activation_memory["timing"]["estimated_ns"],
            },
            "transpose": {
                "read_bytes": transpose_memory["total_read_bytes"],
                "write_bytes": transpose_memory["total_write_bytes"],
                "estimated_ns": transpose_memory["timing"]["estimated_ns"],
            },
            "combined": {
                "read_bytes": (
                    activation_memory["total_read_bytes"]
                    + transpose_memory["total_read_bytes"]
                ),
                "write_bytes": (
                    activation_memory["total_write_bytes"]
                    + transpose_memory["total_write_bytes"]
                ),
                "estimated_ns": (
                    activation_memory["timing"]["estimated_ns"]
                    + transpose_memory["timing"]["estimated_ns"]
                ),
            },
        }
        if config.timing_mode == "measured":
            combined["activation"]["measured_ns"] = activation_memory["timing"][
                "measured_ns"
            ]
            combined["transpose"]["measured_ns"] = transpose_memory["timing"][
                "measured_ns"
            ]
            combined["combined"]["measured_ns"] = (
                activation_memory["timing"]["measured_ns"]
                + transpose_memory["timing"]["measured_ns"]
            )
        accounting_blocks.append(combined)

        activation_blocks.append(block_activation)
        transpose_blocks.append(transpose_block)

    reference_activation = whole_activation_reference(embedding, config.activation)
    reference_transpose = whole_to_layout_reference(reference_activation, config)
    if not target.flags.c_contiguous:
        target = np.ascontiguousarray(target)

    activation_per_block = [
        _activation_block_comparison(
            chunked_activation[
                int(block["start_residue"]) : int(block["end_residue_exclusive"])
            ],
            reference_activation[
                int(block["start_residue"]) : int(block["end_residue_exclusive"])
            ],
            block,
            config.comparison_tolerance,
        )
        for block in blocks
    ]
    transpose_per_block = [
        _transpose_block_comparison(
            block_layouts[index],
            target_slice(
                reference_transpose,
                config,
                int(blocks[index]["start_residue"]),
                int(blocks[index]["end_residue_exclusive"]),
            ),
            blocks[index],
            config,
        )
        for index in range(len(blocks))
    ]
    activation_global = _global_activation_comparison(
        chunked_activation, reference_activation, blocks, config
    )
    transpose_global = _global_transpose_comparison(
        target, reference_transpose, blocks, config
    )
    activation_global["per_block"] = activation_per_block
    activation_global["tail_block_separately_flagged"] = bool(
        config.has_tail_remainder
    )
    activation_global["tail_block_error"] = (
        activation_per_block[-1] if config.has_tail_remainder else None
    )
    activation_global["reference_implementation"] = (
        "whole_activation_reference over the complete [sequence, embedding] tensor"
    )
    transpose_global["per_block"] = transpose_per_block
    transpose_global["tail_block_separately_flagged"] = bool(
        config.has_tail_remainder
    )
    transpose_global["tail_block_error"] = (
        transpose_per_block[-1] if config.has_tail_remainder else None
    )
    transpose_global["reference_implementation"] = (
        "whole_to_layout_reference over the complete activation tensor"
    )

    total_read_bytes = sum(
        item["combined"]["read_bytes"] for item in accounting_blocks
    )
    total_write_bytes = sum(
        item["combined"]["write_bytes"] for item in accounting_blocks
    )
    total_estimated_ns = sum(
        item["combined"]["estimated_ns"] for item in accounting_blocks
    )
    totals = {
        "read_bytes": int(total_read_bytes),
        "write_bytes": int(total_write_bytes),
        "total_bytes": int(total_read_bytes + total_write_bytes),
        "estimated_ns": int(total_estimated_ns),
        "estimated_ms": float(total_estimated_ns) / 1_000_000.0,
    }
    if config.timing_mode == "measured":
        totals["measured_ns"] = int(
            sum(item["combined"]["measured_ns"] for item in accounting_blocks)
        )
        totals["measured_ms"] = float(totals["measured_ns"]) / 1_000_000.0

    tail_validation = {
        "present": bool(config.has_tail_remainder),
        "remainder": int(config.remainder),
        "integer_remainder_formula": "sequence_length % chunk_size",
        "tail_block_index": (
            int(blocks[-1]["block_index"]) if config.has_tail_remainder else None
        ),
        "expected_tail_length": (
            int(config.remainder) if config.has_tail_remainder else 0
        ),
        "actual_tail_length": (
            int(blocks[-1]["length"]) if config.has_tail_remainder else 0
        ),
        "length_matches_remainder": bool(
            (not config.has_tail_remainder)
            or int(blocks[-1]["length"]) == int(config.remainder)
        ),
        "tail_activation_values": (
            activation_blocks[-1]["activation_values"]
            if config.has_tail_remainder
            else None
        ),
        "marked_in_activation_comparison": bool(
            config.has_tail_remainder
            and activation_per_block[-1]["is_tail_remainder"]
        ),
        "marked_in_transpose_comparison": bool(
            config.has_tail_remainder
            and transpose_per_block[-1]["is_tail_remainder"]
        ),
    }

    activation_location = activation_global["max_abs_error_location"]
    transpose_location = transpose_global["max_abs_error_location"]
    within_tolerance = (
        activation_global["mismatch_count_above_tolerance"] == 0
        and transpose_global["mismatch_count_above_tolerance"] == 0
    )
    residue_block_map = [int(residue) // config.chunk_size for residue in range(config.sequence_length)]
    all_flat_runs = sorted(
        (
            run
            for block_record in transpose_blocks
            for run in block_record["target_flat_index_runs"]
        ),
        key=lambda item: item["flat_start"],
    )
    expected_flat_position = 0
    flat_runs_cover_target_once = True
    for run in all_flat_runs:
        if (
            int(run["flat_start"]) != expected_flat_position
            or int(run["flat_end_exclusive"]) <= int(run["flat_start"])
        ):
            flat_runs_cover_target_once = False
            break
        expected_flat_position = int(run["flat_end_exclusive"])
    flat_runs_cover_target_once = bool(
        flat_runs_cover_target_once and expected_flat_position == int(target.size)
    )

    report = {
        "schema_version": "1.0.0",
        "workbench": "protein_chunked_attention_layout_workbench",
        "determinism": {
            "stable_report_by_default": True,
            "stable_timing_mode": "deterministic",
            "timing_mode_used": config.timing_mode,
            "serialization": "json.dumps(sort_keys=True, indent=2, allow_nan=False)",
            "volatile_data_note": (
                "Wall-clock measurements are included only when timing_mode='measured'; "
                "that mode is not guaranteed to produce byte-identical reports."
            ),
        },
        "config": config.to_report_dict(),
        "input": {
            "shape": [int(v) for v in embedding.shape],
            "dtype": str(embedding.dtype),
            "artifact_file": ARTIFACT_FILES["embedding"],
            "summary": array_stats(embedding),
        },
        "chunking": {
            "chunk_size": config.chunk_size,
            "chunk_count": len(blocks),
            "remainder": int(config.remainder),
            "has_tail_remainder": bool(config.has_tail_remainder),
            "boundaries": blocks,
            "coverage": coverage,
        },
        "activation_result": {
            "activation": config.activation,
            "shape": [int(v) for v in chunked_activation.shape],
            "dtype": str(chunked_activation.dtype),
            "artifact_file": ARTIFACT_FILES["chunked_activation"],
            "summary": array_stats(chunked_activation),
            "per_block": activation_blocks,
        },
        "transpose_result": {
            "target_layout": config.target_layout,
            "shape": [int(v) for v in target.shape],
            "dtype": str(target.dtype),
            "strides_elements": list(c_strides_elements(target.shape)),
            "strides_bytes": [
                int(v) * target.itemsize for v in c_strides_elements(target.shape)
            ],
            "c_contiguous": bool(target.flags.c_contiguous),
            "artifact_file": ARTIFACT_FILES["chunked_transpose"],
            "summary": array_stats(target),
            "full_values": target.tolist(),
            "per_block": transpose_blocks,
            "provenance": {
                "target_layout": config.target_layout,
                "sequence_axis": sequence_axis(config),
                "write_policy": (
                    "Blocks are processed in ascending residue order. Each block's "
                    "C-contiguous transposed layout is written into the corresponding "
                    "sequence slice of the final target tensor; flat-index runs are "
                    "sorted ascending within each block."
                ),
                "residue_to_block_map": residue_block_map,
                "residue_block_assignment_is_unique": bool(coverage["valid"]),
                "target_element_count": int(target.size),
                "target_flat_index_run_count": len(all_flat_runs),
                "target_flat_index_runs_are_non_overlapping": bool(
                    flat_runs_cover_target_once
                ),
                "target_flat_index_runs_cover_all_elements_once": bool(
                    flat_runs_cover_target_once
                ),
            },
        },
        "reference": {
            "activation": {
                "implementation": "independent_whole_tensor_scalar_loop",
                "artifact_file": ARTIFACT_FILES["reference_activation"],
                "summary": array_stats(reference_activation),
            },
            "transpose": {
                "implementation": "independent_whole_tensor_reshape_transpose",
                "artifact_file": ARTIFACT_FILES["reference_transpose"],
                "shape": [int(v) for v in reference_transpose.shape],
                "dtype": str(reference_transpose.dtype),
                "summary": array_stats(reference_transpose),
            },
        },
        "comparisons": {
            "activation": activation_global,
            "transpose": transpose_global,
        },
        "tail_validation": tail_validation,
        "memory_timing_accounting": {
            "accounting_definition": ACCOUNTING_DEFINITION,
            "timing_model": TIMING_MODEL,
            "blocks": accounting_blocks,
            "totals": totals,
        },
        "result_summary": {
            "chunk_count": len(blocks),
            "partition_covers_sequence_once": bool(coverage["valid"]),
            "has_tail_remainder": bool(config.has_tail_remainder),
            "tail_block_index": (
                int(blocks[-1]["block_index"]) if config.has_tail_remainder else None
            ),
            "tail_actual_length": (
                int(blocks[-1]["length"]) if config.has_tail_remainder else 0
            ),
            "activation_max_abs_error": float(
                activation_global["max_abs_error"]
            ),
            "activation_max_abs_error_block_index": int(
                activation_location["block_index"]
            ),
            "activation_max_abs_error_residue": int(
                activation_location["residue"]
            ),
            "activation_max_abs_error_embedding_index": int(
                activation_location["embedding_index"]
            ),
            "transpose_max_abs_error": float(transpose_global["max_abs_error"]),
            "transpose_max_abs_error_block_index": int(
                transpose_location["block_index"]
            ),
            "transpose_max_abs_error_residue": int(
                transpose_location["residue"]
            ),
            "transpose_max_abs_error_embedding_index": int(
                transpose_location["embedding_index"]
            ),
            "activation_exact_match": bool(
                activation_global["max_abs_error"] == 0.0
            ),
            "transpose_exact_match": bool(transpose_global["max_abs_error"] == 0.0),
            "within_comparison_tolerance": bool(within_tolerance),
            "target_c_contiguous": bool(target.flags.c_contiguous),
            "chunked_activation_sha256": array_sha256(chunked_activation),
            "reference_activation_sha256": array_sha256(reference_activation),
            "chunked_transpose_sha256": array_sha256(target),
            "reference_transpose_sha256": array_sha256(reference_transpose),
            "blocks_with_activation_error": [
                int(item["block_index"])
                for item in activation_per_block
                if item["mismatch_count_above_tolerance"] > 0
            ],
            "blocks_with_transpose_error": [
                int(item["block_index"])
                for item in transpose_per_block
                if item["mismatch_count_above_tolerance"] > 0
            ],
        },
    }

    return WorkbenchResult(
        report=report,
        embedding=embedding,
        chunked_activation=chunked_activation,
        reference_activation=reference_activation,
        chunked_transpose=target,
        reference_transpose=reference_transpose,
    )


def report_json(report: dict) -> str:
    return json.dumps(
        report,
        indent=2,
        sort_keys=True,
        ensure_ascii=False,
        allow_nan=False,
    ) + "\n"


def write_report(report: dict, output_path: str | Path) -> Path:
    path = Path(output_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = report_json(report)
    temporary = path.with_name(path.name + ".tmp")
    temporary.write_text(payload, encoding="utf-8")
    os.replace(temporary, path)
    return path


def save_artifacts(result: WorkbenchResult, artifact_dir: str | Path) -> dict[str, Path]:
    directory = Path(artifact_dir)
    directory.mkdir(parents=True, exist_ok=True)
    paths = {
        "embedding": directory / ARTIFACT_FILES["embedding"],
        "chunked_activation": directory / ARTIFACT_FILES["chunked_activation"],
        "reference_activation": directory / ARTIFACT_FILES["reference_activation"],
        "chunked_transpose": directory / ARTIFACT_FILES["chunked_transpose"],
        "reference_transpose": directory / ARTIFACT_FILES["reference_transpose"],
    }
    np.save(paths["embedding"], result.embedding, allow_pickle=False)
    np.save(paths["chunked_activation"], result.chunked_activation, allow_pickle=False)
    np.save(paths["reference_activation"], result.reference_activation, allow_pickle=False)
    np.save(paths["chunked_transpose"], result.chunked_transpose, allow_pickle=False)
    np.save(paths["reference_transpose"], result.reference_transpose, allow_pickle=False)
    return paths
