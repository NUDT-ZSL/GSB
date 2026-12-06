from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Mapping, Sequence

import numpy as np


class SparseCSR:
    """A small, dependency-free compressed sparse row matrix."""

    __slots__ = ("shape", "data", "indices", "indptr")

    def __init__(
        self,
        shape: tuple[int, int],
        data: np.ndarray,
        indices: np.ndarray,
        indptr: np.ndarray,
    ) -> None:
        rows, cols = (int(shape[0]), int(shape[1]))
        self.shape = (rows, cols)
        self.data = np.ascontiguousarray(data, dtype=np.float64)
        self.indices = np.ascontiguousarray(indices, dtype=np.int64)
        self.indptr = np.ascontiguousarray(indptr, dtype=np.int64)

    @classmethod
    def empty(cls, rows: int, cols: int) -> "SparseCSR":
        return cls(
            (rows, cols),
            np.empty(0, dtype=np.float64),
            np.empty(0, dtype=np.int64),
            np.zeros(rows + 1, dtype=np.int64),
        )

    @property
    def rows(self) -> int:
        return self.shape[0]

    @property
    def cols(self) -> int:
        return self.shape[1]

    @property
    def nnz(self) -> int:
        return int(self.data.size)

    def copy(self) -> "SparseCSR":
        return SparseCSR(
            self.shape, self.data.copy(), self.indices.copy(), self.indptr.copy()
        )

    def to_dense(self) -> np.ndarray:
        dense = np.zeros(self.shape, dtype=np.float64)
        for row in range(self.rows):
            start, end = int(self.indptr[row]), int(self.indptr[row + 1])
            dense[row, self.indices[start:end]] = self.data[start:end]
        return dense

    def block_dense(
        self, row_start: int, row_stop: int, col_start: int, col_stop: int
    ) -> np.ndarray:
        """Materialize a rectangular submatrix including requested padded tails."""
        out = np.zeros((row_stop - row_start, col_stop - col_start), dtype=np.float64)
        if out.size == 0:
            return out
        for local_row, row in enumerate(range(row_start, row_stop)):
            if row >= self.rows:
                continue
            start, end = int(self.indptr[row]), int(self.indptr[row + 1])
            cols = self.indices[start:end]
            keep = (cols >= col_start) & (cols < col_stop)
            if keep.any():
                out[local_row, cols[keep] - col_start] = self.data[start:end][keep]
        return out

    def nonempty_block_counts(
        self, row_size: int, feature_size: int
    ) -> tuple[int, list[tuple[int, int, int]]]:
        """Return (row_block_count, feature_block_count), active block descriptors."""
        row_blocks = 0 if self.rows == 0 else (self.rows + row_size - 1) // row_size
        feature_blocks = (
            0 if self.cols == 0 else (self.cols + feature_size - 1) // feature_size
        )
        counts = np.zeros((row_blocks, feature_blocks), dtype=np.int64)
        for row in range(self.rows):
            rb = row // row_size
            start, end = int(self.indptr[row]), int(self.indptr[row + 1])
            if start == end:
                continue
            col_blocks = self.indices[start:end] // feature_size
            unique = np.unique(col_blocks)
            counts[rb, unique] += 1
        active = [
            (rb, cb, int(counts[rb, cb]))
            for rb in range(row_blocks)
            for cb in range(feature_blocks)
            if counts[rb, cb] > 0
        ]
        return row_blocks, active

    def block_view(self, row_block: int, feature_block: int, sizes: tuple[int, int]):
        row_size, feature_size = sizes
        r0, r1 = row_block * row_size, min((row_block + 1) * row_size, self.rows)
        c0 = feature_block * feature_size
        c1 = min((feature_block + 1) * feature_size, self.cols)
        return self.block_dense(r0, r1, c0, c1)

    def validate_structure(self) -> list[str]:
        errors: list[str] = []
        if self.indptr.size != self.rows + 1:
            errors.append(
                f"indptr length {self.indptr.size} != rows+1 ({self.rows + 1})"
            )
            return errors
        if self.indptr[0] != 0:
            errors.append("indptr[0] must be 0")
        if self.indptr[-1] != self.data.size:
            errors.append("indptr[-1] must equal nnz")
        if np.any(self.indptr[1:] < self.indptr[:-1]):
            errors.append("indptr must be nondecreasing")
        if self.data.size and (
            self.indices.min() < 0 or self.indices.max() >= self.cols
        ):
            errors.append("column index outside the matrix")
        if self.indices.size != self.data.size:
            errors.append("indices length must equal data length")
        return errors

    def fingerprint_payload(self) -> dict[str, np.ndarray]:
        return {
            "data": self.data.astype("<f8", copy=False),
            "indices": self.indices.astype("<i8", copy=False),
            "indptr": self.indptr.astype("<i8", copy=False),
        }


@dataclass(frozen=True, slots=True)
class GroupSpec:
    group_id: str
    samples: int
    features: int
    alias_names: tuple[str, ...]
    nnz: int
    sparsity: float
    distribution: str = "uniform"
    distribution_params: Mapping[str, Any] = field(default_factory=dict)

    @property
    def aliases(self) -> int:
        return len(self.alias_names)

    @property
    def cells(self) -> int:
        return self.samples * self.features

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "samples": self.samples,
            "features": self.features,
            "alias_names": list(self.alias_names),
            "nnz": self.nnz,
            "sparsity": self.sparsity,
            "distribution": self.distribution,
            "distribution_params": dict(self.distribution_params),
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "GroupSpec":
        return cls(
            group_id=str(payload["group_id"]),
            samples=int(payload["samples"]),
            features=int(payload["features"]),
            alias_names=tuple(str(v) for v in payload["alias_names"]),
            nnz=int(payload["nnz"]),
            sparsity=float(payload["sparsity"]),
            distribution=str(payload.get("distribution", "uniform")),
            distribution_params=dict(payload.get("distribution_params", {})),
        )


@dataclass(frozen=True, slots=True)
class DatasetConfig:
    seed: int
    groups: tuple[GroupSpec, ...]
    value_scale: float = 0.4
    schema_version: int = 1

    def to_dict(self) -> dict[str, Any]:
        return {
            "seed": self.seed,
            "value_scale": self.value_scale,
            "schema_version": self.schema_version,
            "groups": [group.to_dict() for group in self.groups],
        }

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "DatasetConfig":
        return cls(
            seed=int(payload["seed"]),
            groups=tuple(GroupSpec.from_dict(item) for item in payload["groups"]),
            value_scale=float(payload.get("value_scale", 0.4)),
            schema_version=int(payload.get("schema_version", 1)),
        )


@dataclass(frozen=True, slots=True)
class ScheduleConfig:
    scheme_version: str = "adaptive-v1"
    block_rows: int = 32
    block_cols: int = 64
    block_padding_threshold: float = 0.85
    merge_size_ratio_threshold: float = 0.20
    merge_max_rows: int = 24
    merge_max_groups: int = 4
    rtol: float = 1e-9
    atol: float = 1e-10
    benchmark_warmups: int = 1
    benchmark_repeats: int = 3

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, payload: Mapping[str, Any]) -> "ScheduleConfig":
        known = {
            "scheme_version",
            "block_rows",
            "block_cols",
            "block_padding_threshold",
            "merge_size_ratio_threshold",
            "merge_max_rows",
            "merge_max_groups",
            "rtol",
            "atol",
            "benchmark_warmups",
            "benchmark_repeats",
        }
        return cls(**{key: payload[key] for key in known if key in payload})

    def validate(self) -> list[str]:
        errors: list[str] = []
        if self.block_rows <= 0:
            errors.append("schedule.block_rows must be positive")
        if self.block_cols <= 0:
            errors.append("schedule.block_cols must be positive")
        if not 0.0 <= self.block_padding_threshold <= 1.0:
            errors.append("schedule.block_padding_threshold must be in [0, 1]")
        if not 0.0 <= self.merge_size_ratio_threshold <= 1.0:
            errors.append("schedule.merge_size_ratio_threshold must be in [0, 1]")
        if self.merge_max_rows <= 0:
            errors.append("schedule.merge_max_rows must be positive")
        if self.merge_max_groups <= 0:
            errors.append("schedule.merge_max_groups must be positive")
        if self.rtol < 0 or self.atol < 0:
            errors.append("schedule tolerances must be nonnegative")
        if self.benchmark_repeats <= 0:
            errors.append("schedule.benchmark_repeats must be positive")
        if self.benchmark_warmups < 0:
            errors.append("schedule.benchmark_warmups must be nonnegative")
        if not self.scheme_version:
            errors.append("schedule.scheme_version must be nonempty")
        return errors


@dataclass(slots=True)
class Dataset:
    config: DatasetConfig
    features: dict[str, SparseCSR | None]
    weights: dict[str, np.ndarray | None]
    fingerprint: str = ""
    generation_metadata: dict[str, Any] = field(default_factory=dict)

    @property
    def specs(self) -> tuple[GroupSpec, ...]:
        return self.config.groups

    def spec_map(self) -> dict[str, GroupSpec]:
        return {spec.group_id: spec for spec in self.specs}


@dataclass(slots=True)
class GroupPlan:
    group_id: str
    strategy: str
    row_blocks: int
    feature_blocks: int
    block_rows: int
    block_cols: int
    capacity_rows: int
    capacity_features: int
    alias_capacity: int
    allocated_elements: int
    padding_elements: int
    alignment_padding_elements: int
    implicit_zero_elements: int
    padding_rate: float
    alignment_padding_rate: float
    useful_ops: int
    padded_ops: int
    estimated_bytes: int
    row_size_ratio: float
    footprint_size_ratio: float
    rationale: str
    selection_inputs: dict[str, Any] = field(default_factory=dict)
    merge_chunk_id: str | None = None
    merge_group_ids: tuple[str, ...] = ()
    actual_block_shape: tuple[int, ...] = ()
    padding_cause: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "group_id": self.group_id,
            "strategy": self.strategy,
            "row_blocks": self.row_blocks,
            "feature_blocks": self.feature_blocks,
            "block_rows": self.block_rows,
            "block_cols": self.block_cols,
            "capacity_rows": self.capacity_rows,
            "capacity_features": self.capacity_features,
            "alias_capacity": self.alias_capacity,
            "allocated_elements": self.allocated_elements,
            "padding_elements": self.padding_elements,
            "alignment_padding_elements": self.alignment_padding_elements,
            "implicit_zero_elements": self.implicit_zero_elements,
            "padding_rate": self.padding_rate,
            "alignment_padding_rate": self.alignment_padding_rate,
            "useful_ops": self.useful_ops,
            "padded_ops": self.padded_ops,
            "estimated_bytes": self.estimated_bytes,
            "row_size_ratio": self.row_size_ratio,
            "footprint_size_ratio": self.footprint_size_ratio,
            "rationale": self.rationale,
            "selection_inputs": self.selection_inputs,
            "merge_chunk_id": self.merge_chunk_id,
            "merge_group_ids": list(self.merge_group_ids),
            "actual_block_shape": list(self.actual_block_shape),
            "padding_cause": self.padding_cause,
        }


@dataclass(slots=True)
class ExecutionResult:
    groups: dict[str, np.ndarray]
    rankings: dict[str, list[dict[str, Any]]]
    elapsed_seconds: float
    plans: list[GroupPlan]


def as_sequence(values: Sequence[Any]) -> list[Any]:
    return list(values)
