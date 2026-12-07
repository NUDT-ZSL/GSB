"""Fused rotary-position encoding and canonical contiguous reordering."""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Any

import numpy as np

from rope_spec import RopeConfig, inverse_frequencies


@dataclass(frozen=True)
class BlockRecord:
    """One disjoint schedule block spanning complete dimension pairs."""

    block_id: int
    batch: int
    head: int
    start_position: int
    length: int
    is_boundary: bool
    valid_positions: int
    dim_start: int
    dim_length: int
    source_row_start: int
    dest_row_start: int

    @property
    def end_position_exclusive(self) -> int:
        return self.start_position + self.length

    @property
    def valid_elements(self) -> int:
        return self.valid_positions * self.dim_length

    def to_dict(self) -> dict[str, Any]:
        return {
            "block_id": self.block_id,
            "batch": self.batch,
            "head": self.head,
            "start_position": self.start_position,
            "end_position_exclusive": self.end_position_exclusive,
            "length": self.length,
            "is_boundary": self.is_boundary,
            "valid_positions": self.valid_positions,
            "valid_elements": self.valid_elements,
            "dim_start": self.dim_start,
            "dim_length": self.dim_length,
            "dim_pair_start": self.dim_start // 2,
            "dim_pair_count": self.dim_length // 2,
            "source_row_start": self.source_row_start,
            "source_row_end_exclusive": self.source_row_start + self.valid_positions,
            "dest_row_start": self.dest_row_start,
            "dest_row_end_exclusive": self.dest_row_start + self.valid_positions,
        }


@dataclass(frozen=True)
class BlockPlan:
    config: RopeConfig
    blocks: tuple[BlockRecord, ...]
    total_rows: int
    total_elements: int

    @property
    def boundary_blocks(self) -> tuple[BlockRecord, ...]:
        return tuple(block for block in self.blocks if block.is_boundary)

    def row_mapping(self) -> list[dict[str, int]]:
        """Map every destination row to its unique source block and row."""

        mapping: list[dict[str, int] | None] = [None] * self.total_rows
        for block in self.blocks:
            for local_row in range(block.valid_positions):
                dest_row = block.dest_row_start + local_row
                if mapping[dest_row] is not None:
                    raise RuntimeError(f"destination row {dest_row} written more than once")
                mapping[dest_row] = {
                    "destination_row": dest_row,
                    "source_row": block.source_row_start + local_row,
                    "block_id": block.block_id,
                    "local_position": local_row,
                    "batch": block.batch,
                    "head": block.head,
                    "position": block.start_position + local_row,
                }
        if any(item is None for item in mapping):
            raise RuntimeError("destination row mapping contains uncovered rows")
        return [item for item in mapping if item is not None]

    def to_dict(self) -> dict[str, Any]:
        mapping = self.row_mapping()
        mapping_bytes = json.dumps(mapping, sort_keys=True, separators=(",", ":")).encode("ascii")
        mapped_destination_elements = sum(block.valid_elements for block in self.blocks)
        mapped_source_blocks = {block.block_id for block in self.blocks}
        unique_source_rows = len({item["source_row"] for item in mapping})
        covered: set[tuple[int, int, int]] = set()
        duplicates: list[tuple[int, int, int]] = []
        for block in self.blocks:
            for position in range(block.start_position, block.end_position_exclusive):
                key = (block.batch, block.head, position)
                if key in covered:
                    duplicates.append(key)
                covered.add(key)
        expected = {
            (batch, head, position)
            for batch in range(self.config.batch_size)
            for head in range(self.config.num_heads)
            for position in range(self.config.sequence_length)
        }
        missing = expected.difference(covered)
        unexpected = covered.difference(expected)
        boundary = [block.to_dict() for block in self.boundary_blocks]
        return {
            "schema_version": "1.0.0",
            "shape": list(self.config.shape),
            "block_capacity_positions": self.config.block_positions,
            "total_blocks": len(self.blocks),
            "total_position_rows": self.total_rows,
            "total_values": self.total_elements,
            "blocks": [block.to_dict() for block in self.blocks],
            "boundary_blocks": boundary,
            "coverage": {
                "expected_position_rows": len(expected),
                "covered_position_rows": len(covered),
                "missing_position_rows": len(missing),
                "duplicate_position_rows": len(duplicates),
                "unexpected_position_rows": len(unexpected),
                "complete": len(missing) == 0 and len(unexpected) == 0,
                "non_overlapping": len(duplicates) == 0,
            },
            "row_mapping": mapping,
            "row_mapping_unique": all(
                mapping[index]["destination_row"] == index for index in range(len(mapping))
            ),
            "source_rows_unique": unique_source_rows == self.total_rows,
            "row_mapping_sha256": hashlib.sha256(mapping_bytes).hexdigest(),
            "element_mapping": {
                "rule": (
                    "destination element (row_mapping.destination_row, dimension) maps to "
                    "source element (row_mapping.source_row, dimension)"
                ),
                "destination_elements": self.total_elements,
                "mapped_destination_elements": mapped_destination_elements,
                "unique_source_blocks": len(mapped_source_blocks),
                "unique_source_rows": unique_source_rows,
                "all_destination_elements_assigned_once": bool(
                    mapped_destination_elements == self.total_elements
                    and len(mapped_source_blocks) == len(self.blocks)
                    and unique_source_rows == self.total_rows
                    and all(
                        mapping[index]["destination_row"] == index
                        for index in range(len(mapping))
                    )
                ),
            },
        }


def build_block_plan(config: RopeConfig) -> BlockPlan:
    """Split every head's positions into disjoint blocks of full dimension width."""

    blocks: list[BlockRecord] = []
    block_id = 0
    for batch in range(config.batch_size):
        for head in range(config.num_heads):
            for start in range(0, config.sequence_length, config.block_positions):
                length = min(config.block_positions, config.sequence_length - start)
                row_start = (batch * config.num_heads + head) * config.sequence_length + start
                blocks.append(
                    BlockRecord(
                        block_id=block_id,
                        batch=batch,
                        head=head,
                        start_position=start,
                        length=length,
                        is_boundary=length < config.block_positions,
                        valid_positions=length,
                        dim_start=0,
                        dim_length=config.head_dim,
                        source_row_start=row_start,
                        dest_row_start=row_start,
                    )
                )
                block_id += 1
    total_rows = config.batch_size * config.num_heads * config.sequence_length
    total_elements = total_rows * config.head_dim
    return BlockPlan(config=config, blocks=tuple(blocks), total_rows=total_rows, total_elements=total_elements)


class RotaryTable:
    """Per-position and per-pair cos/sin table."""

    def __init__(self, config: RopeConfig):
        self.config = config
        self.inverse_frequencies = inverse_frequencies(config)
        positions = np.arange(config.sequence_length, dtype=np.float64)
        base_angles = positions[:, None] * self.inverse_frequencies[None, :]
        phase_correction = float(config.position_offset) * self.inverse_frequencies
        self.angles_float64 = base_angles + phase_correction[None, :]
        self.cos = np.cos(self.angles_float64).astype(np.float32)
        self.sin = np.sin(self.angles_float64).astype(np.float32)
        unit_error = self.cos.astype(np.float64) ** 2 + self.sin.astype(np.float64) ** 2 - 1.0
        self.max_orthogonality_error = float(np.max(np.abs(unit_error)))
        self.phase_correction = phase_correction

    def table_report(self) -> dict[str, Any]:
        direct_cos = np.cos(self.angles_float64).astype(np.float32)
        direct_sin = np.sin(self.angles_float64).astype(np.float32)
        return {
            "shape": [self.config.sequence_length, self.config.head_dim // 2],
            "dtype": "float32",
            "theta_base": float(self.config.theta_base),
            "position_offset": float(self.config.position_offset),
            "inverse_frequencies": [float(value) for value in self.inverse_frequencies],
            "phase_correction_per_pair": [float(value) for value in self.phase_correction],
            "offset_correction_applied": bool(self.config.position_offset != 0.0),
            "max_orthogonality_error": self.max_orthogonality_error,
            "max_cos_table_error_vs_direct": float(np.max(np.abs(self.cos - direct_cos))),
            "max_sin_table_error_vs_direct": float(np.max(np.abs(self.sin - direct_sin))),
        }


@dataclass
class KernelResult:
    query: np.ndarray
    key: np.ndarray
    block_times_ns: tuple[int, ...]


def _rotate_into(src: np.ndarray, dst: np.ndarray, cos: np.ndarray, sin: np.ndarray) -> None:
    """Read one source block once and write its rotated pairs into dst."""

    even = np.array(src[:, 0::2], dtype=np.float32, order="C", copy=True)
    odd = np.array(src[:, 1::2], dtype=np.float32, order="C", copy=True)
    dst[:, 0::2] = even * cos - odd * sin
    dst[:, 1::2] = even * sin + odd * cos


def _validate_inputs(q: np.ndarray, k: np.ndarray, config: RopeConfig) -> None:
    if q.shape != config.shape or k.shape != config.shape:
        raise ValueError(f"expected q and k shapes {config.shape}, got {q.shape} and {k.shape}")
    if q.dtype != np.float32 or k.dtype != np.float32:
        raise TypeError("q and k must both be float32")


def fused_rope_reorder(
    q: np.ndarray,
    k: np.ndarray,
    config: RopeConfig,
    plan: BlockPlan | None = None,
    table: RotaryTable | None = None,
    collect_timings: bool = True,
) -> KernelResult:
    """Rotate adjacent dimension pairs and gather rows into one C-contiguous pass."""

    import time

    _validate_inputs(q, k, config)
    plan = plan or build_block_plan(config)
    table = table or RotaryTable(config)
    out_q = np.empty(config.shape, dtype=np.float32, order="C")
    out_k = np.empty(config.shape, dtype=np.float32, order="C")
    block_times: list[int] = []

    for block in plan.blocks:
        start_ns = time.perf_counter_ns()
        positions = slice(block.start_position, block.end_position_exclusive)
        cos = table.cos[positions, :]
        sin = table.sin[positions, :]
        q_src = q[block.batch, block.head, positions, :]
        k_src = k[block.batch, block.head, positions, :]
        q_dst = out_q[block.batch, block.head, positions, :]
        k_dst = out_k[block.batch, block.head, positions, :]
        _rotate_into(q_src, q_dst, cos, sin)
        _rotate_into(k_src, k_dst, cos, sin)
        if collect_timings:
            block_times.append(time.perf_counter_ns() - start_ns)

    return KernelResult(
        query=out_q,
        key=out_k,
        block_times_ns=tuple(block_times),
    )


@dataclass
class TwoStageResult:
    query: np.ndarray
    key: np.ndarray
    rotation_block_times_ns: tuple[int, ...]
    reorder_block_times_ns: tuple[int, ...]


def two_stage_rope_then_reorder(
    q: np.ndarray,
    k: np.ndarray,
    config: RopeConfig,
    plan: BlockPlan | None = None,
    table: RotaryTable | None = None,
    collect_timings: bool = True,
) -> TwoStageResult:
    """Reference cost path: full rotary pass to scratch, then a reorder copy pass."""

    import time

    _validate_inputs(q, k, config)
    plan = plan or build_block_plan(config)
    table = table or RotaryTable(config)
    rotated_q = np.empty(config.shape, dtype=np.float32, order="C")
    rotated_k = np.empty(config.shape, dtype=np.float32, order="C")
    out_q = np.empty(config.shape, dtype=np.float32, order="C")
    out_k = np.empty(config.shape, dtype=np.float32, order="C")
    rotation_times: list[int] = []
    reorder_times: list[int] = []

    for block in plan.blocks:
        start_ns = time.perf_counter_ns()
        positions = slice(block.start_position, block.end_position_exclusive)
        cos = table.cos[positions, :]
        sin = table.sin[positions, :]
        _rotate_into(
            q[block.batch, block.head, positions, :],
            rotated_q[block.batch, block.head, positions, :],
            cos,
            sin,
        )
        _rotate_into(
            k[block.batch, block.head, positions, :],
            rotated_k[block.batch, block.head, positions, :],
            cos,
            sin,
        )
        if collect_timings:
            rotation_times.append(time.perf_counter_ns() - start_ns)

    for block in plan.blocks:
        start_ns = time.perf_counter_ns()
        positions = slice(block.start_position, block.end_position_exclusive)
        out_q[block.batch, block.head, positions, :] = rotated_q[
            block.batch, block.head, positions, :
        ]
        out_k[block.batch, block.head, positions, :] = rotated_k[
            block.batch, block.head, positions, :
        ]
        if collect_timings:
            reorder_times.append(time.perf_counter_ns() - start_ns)

    return TwoStageResult(
        query=out_q,
        key=out_k,
        rotation_block_times_ns=tuple(rotation_times),
        reorder_block_times_ns=tuple(reorder_times),
    )


def fused_output_layout(result: KernelResult) -> dict[str, Any]:
    from rope_spec import layout_description

    q_layout = layout_description(result.query)
    k_layout = layout_description(result.key)
    return {
        "query": q_layout,
        "key": k_layout,
        "canonical_order": "C",
        "same_logical_shape": True,
        "both_c_contiguous": q_layout["c_contiguous"] and k_layout["c_contiguous"],
    }
