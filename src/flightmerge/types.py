"""Core data contracts for the flight-segment merge kernel."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Sequence

import numpy as np


FEATURE_DIM = 4096
ALLOWED_WINDOWS = (2, 4, 8)
ALLOWED_PARTITIONS = (1, 2, 4, 8)


class InputError(ValueError):
    """Raised when a telemetry transaction cannot be interpreted."""


@dataclass(frozen=True)
class SparseStep:
    """One sparse telemetry instant.

    ``valid`` applies position-by-position to ``indices``. Entries whose mask
    is false must never contribute to feature aggregation or gradients.
    """

    indices: np.ndarray
    values: np.ndarray
    valid: np.ndarray

    def __post_init__(self) -> None:
        indices = np.asarray(self.indices, dtype=np.int64)
        values = np.asarray(self.values, dtype=np.float64)
        valid = np.asarray(self.valid, dtype=bool)
        if indices.ndim != 1 or values.ndim != 1 or valid.ndim != 1:
            raise InputError("step indices, values, and valid must be one-dimensional")
        if not (indices.size == values.size == valid.size):
            raise InputError("step indices, values, and valid must have equal length")
        if indices.size and np.any(indices < 0):
            raise InputError("feature indices must be non-negative")
        if not np.all(np.isfinite(values)):
            raise InputError("feature values must be finite")
        if indices.size > 1 and np.any(indices[1:] < indices[:-1]):
            raise InputError("feature indices within a step must be sorted")
        object.__setattr__(self, "indices", indices)
        object.__setattr__(self, "values", values)
        object.__setattr__(self, "valid", valid)

    @property
    def valid_count(self) -> int:
        return int(np.count_nonzero(self.valid))

    def payload_bytes(self) -> bytes:
        return b"".join(
            (
                self.indices.astype("<i8", copy=False).tobytes(),
                self.values.astype("<f8", copy=False).tobytes(),
                self.valid.astype(np.uint8, copy=False).tobytes(),
            )
        )


@dataclass(frozen=True)
class SegmentTransaction:
    """A reported transaction. Multiple transactions may map to one segment."""

    transaction_id: str
    segment_id: str
    task_card_id: str
    report_seq: int
    arrival_seq: int
    label: int
    steps: tuple[SparseStep, ...]

    def __post_init__(self) -> None:
        for name in ("transaction_id", "segment_id", "task_card_id"):
            value = getattr(self, name)
            if not isinstance(value, str) or not value:
                raise InputError(f"{name} must be a non-empty string")
        if int(self.label) not in (0, 1):
            raise InputError("label must be 0 or 1")
        if int(self.report_seq) < 0 or int(self.arrival_seq) < 0:
            raise InputError("report_seq and arrival_seq must be non-negative")
        object.__setattr__(self, "report_seq", int(self.report_seq))
        object.__setattr__(self, "arrival_seq", int(self.arrival_seq))
        object.__setattr__(self, "label", int(self.label))
        object.__setattr__(self, "steps", tuple(self.steps))

    @property
    def step_count(self) -> int:
        return len(self.steps)

    @property
    def entry_count(self) -> int:
        return sum(step.indices.size for step in self.steps)

    @property
    def valid_entry_count(self) -> int:
        return sum(step.valid_count for step in self.steps)

    @property
    def valid_step_count(self) -> int:
        return sum(1 for step in self.steps if step.valid_count > 0)

    @property
    def missing_ratio(self) -> float:
        entries = self.entry_count
        if entries == 0:
            return 1.0
        return 1.0 - (self.valid_entry_count / entries)


@dataclass(frozen=True)
class WindowAssignment:
    transaction_id: str
    partition_id: int
    window_index: int
    window_id: str
    is_partial_tail: bool
    arrival_ordinal: int


@dataclass
class SegmentRecord:
    """Canonical, de-duplicated segment ready for accounting and training."""

    segment_id: str
    task_card_id: str
    report_seq: int
    label: int
    steps: tuple[SparseStep, ...]
    retained_transaction_id: str
    transaction_ids: list[str]
    payload_digest: str
    duplicate_count: int
    valid_step_count: int
    valid_entry_count: int
    entry_count: int
    missing_ratio: float
    rejection_reason: str | None = None
    disposition_tags: list[str] = field(default_factory=list)
    window_ids: list[str] = field(default_factory=list)
    partitions: list[int] = field(default_factory=list)
    primary_window_id: str = ""
    primary_partition: int = -1

    @property
    def trainable(self) -> bool:
        return self.rejection_reason is None

    @property
    def step_count(self) -> int:
        return len(self.steps)


@dataclass(frozen=True)
class MergeConfig:
    window_length: int = 4
    partitions: int = 4
    seed: int = 20261210
    learning_rate: float = 0.10
    feature_dim: int = FEATURE_DIM
    high_missing_threshold: float = 0.80
    max_observation_records: int = 24

    def __post_init__(self) -> None:
        if self.window_length not in ALLOWED_WINDOWS:
            raise InputError(f"window_length must be one of {ALLOWED_WINDOWS}")
        if self.partitions not in ALLOWED_PARTITIONS:
            raise InputError(f"partitions must be one of {ALLOWED_PARTITIONS}")
        if self.feature_dim <= 0:
            raise InputError("feature_dim must be positive")
        if not 0.0 <= self.high_missing_threshold <= 1.0:
            raise InputError("high_missing_threshold must be in [0, 1]")
        if self.learning_rate <= 0.0:
            raise InputError("learning_rate must be positive")


@dataclass
class CanonicalBatch:
    records: list[SegmentRecord]
    all_records: list[SegmentRecord]
    batch_rejections: list[dict[str, Any]]
    batch_fingerprint: str
    unique_segment_count: int
    trainable_segment_count: int
    duplicate_transaction_count: int
    duplicate_segment_count: int

    @property
    def trainable_records(self) -> list[SegmentRecord]:
        return [record for record in self.records if record.trainable]


@dataclass(frozen=True)
class WindowInfo:
    window_id: str
    partition_id: int
    window_index: int
    transaction_ids: tuple[str, ...]
    arrival_start: int
    arrival_stop_exclusive: int
    is_partial_tail: bool


@dataclass
class PartitionPlan:
    assignments: dict[str, WindowAssignment]
    windows: list[WindowInfo]
    partial_tail_windows: list[str]
    ordered_transaction_ids: list[str]
    batch_shorter_than_window: bool
    tail_segment_count: int
    arrival_order_matches_report: bool
    out_of_report_order_transaction_count: int


@dataclass
class FeatureSet:
    segment_ids: list[str]
    matrix: np.ndarray
    touched: np.ndarray
    valid_step_counts: np.ndarray
    valid_entry_counts: np.ndarray
    missing_ratios: np.ndarray
    labels: np.ndarray

    @property
    def count(self) -> int:
        return len(self.segment_ids)


def normalize_steps(steps: Iterable[SparseStep | Sequence[Any] | dict[str, Any]]) -> tuple[SparseStep, ...]:
    normalized: list[SparseStep] = []
    for step in steps:
        if isinstance(step, SparseStep):
            normalized.append(step)
        elif isinstance(step, dict):
            normalized.append(
                SparseStep(
                    indices=step["indices"],
                    values=step["values"],
                    valid=step.get("valid", np.ones(len(step["indices"]), dtype=bool)),
                )
            )
        else:
            indices, values, valid = step
            normalized.append(SparseStep(indices=indices, values=values, valid=valid))
    return tuple(normalized)


def canonical_float(value: float) -> float:
    """Return a JSON-stable representation without signed zero noise."""

    result = float(value)
    if result == 0.0:
        return 0.0
    return result


def relative_error(actual: Any, reference: Any) -> float:
    """Max component relative error with an explicit tiny denominator floor."""

    actual_array = np.asarray(actual, dtype=np.float64)
    reference_array = np.asarray(reference, dtype=np.float64)
    if actual_array.shape != reference_array.shape:
        raise ValueError("relative_error operands must have the same shape")
    difference = np.abs(actual_array - reference_array)
    denominator = np.maximum(np.abs(reference_array), 1e-12)
    return float(np.max(difference / denominator, initial=0.0))

