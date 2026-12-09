"""Masked sparse-telemetry aggregation."""

from __future__ import annotations

import numpy as np

from .types import FeatureSet, SegmentRecord


def aggregate_segment(record: SegmentRecord, feature_dim: int) -> tuple[np.ndarray, np.ndarray]:
    """Return (masked-mean feature row, touched-position mask).

    The denominator is the number of valid telemetry instants, not the number
    of sparse entries. Thus a high-missing short segment with at least one
    valid instant is not diluted merely because it has fewer entries. Masked
    false positions are excluded from both the numerator and touched mask.
    """

    row = np.zeros(feature_dim, dtype=np.float64)
    touched = np.zeros(feature_dim, dtype=bool)
    denominator = max(record.valid_step_count, 1)

    for step in record.steps:
        if step.valid_count == 0:
            continue
        indices = step.indices[step.valid]
        values = step.values[step.valid]
        if indices.size:
            np.add.at(row, indices, values)
            touched[indices] = True

    if record.valid_step_count:
        row /= denominator
    return row, touched


def build_feature_set(records: list[SegmentRecord], feature_dim: int) -> FeatureSet:
    count = len(records)
    matrix = np.zeros((count, feature_dim), dtype=np.float64)
    touched = np.zeros((count, feature_dim), dtype=bool)
    valid_step_counts = np.empty(count, dtype=np.int64)
    valid_entry_counts = np.empty(count, dtype=np.int64)
    missing_ratios = np.empty(count, dtype=np.float64)
    labels = np.empty(count, dtype=np.int64)
    segment_ids: list[str] = []

    for index, record in enumerate(records):
        row, row_touched = aggregate_segment(record, feature_dim)
        matrix[index] = row
        touched[index] = row_touched
        valid_step_counts[index] = record.valid_step_count
        valid_entry_counts[index] = record.valid_entry_count
        missing_ratios[index] = record.missing_ratio
        labels[index] = record.label
        segment_ids.append(record.segment_id)

    return FeatureSet(
        segment_ids=segment_ids,
        matrix=matrix,
        touched=touched,
        valid_step_counts=valid_step_counts,
        valid_entry_counts=valid_entry_counts,
        missing_ratios=missing_ratios,
        labels=labels,
    )

