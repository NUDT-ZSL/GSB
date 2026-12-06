"""Compact and independent elementwise reductions for segmented curves."""

from __future__ import annotations

import math
from decimal import Decimal
from typing import Any

import numpy as np

from .config import Markers
from .dataio import DetectionBatch, Segment


def _shape(length: int) -> str:
    if length == 0:
        return "empty_collection"
    if length == 1:
        return "single_element"
    return "multi_element"


def _unavailable_result(
    segment: Segment,
    *,
    status: str,
    marker: str,
) -> dict[str, Any]:
    return {
        "segment_id": segment.segment_id,
        "order": segment.order,
        "shape": _shape(segment.length),
        "length": segment.length,
        "valid_count": 0,
        "compact_valid_count": 0,
        "status": status,
        "marker": marker,
        "mean": None,
        "max": None,
        "min": None,
        "sum": None,
        "sum_sq": None,
    }


class NeumaierAccumulator:
    """Neumaier compensated summation accumulator."""

    __slots__ = ("_sum", "_correction")

    def __init__(self) -> None:
        self._sum = 0.0
        self._correction = 0.0

    def add(self, value: float) -> None:
        total = self._sum + value
        if abs(self._sum) >= abs(value):
            self._correction += (self._sum - total) + value
        else:
            self._correction += (value - total) + self._sum
        self._sum = total

    @property
    def value(self) -> float:
        return self._sum + self._correction


def compact_reduce(segment: Segment, markers: Markers) -> dict[str, Any]:
    """Reduce using one compact view of mask-valid readings."""

    if segment.length == 0:
        return _unavailable_result(
            segment, status="empty_segment", marker=markers.empty_segment
        )

    compact = segment.compact_values()
    valid_count = int(compact.size)
    if valid_count == 0:
        return _unavailable_result(
            segment, status="all_masked", marker=markers.all_masked
        )

    sum_acc = NeumaierAccumulator()
    sum_sq_acc = NeumaierAccumulator()
    for value in compact:
        number = float(value)
        sum_acc.add(number)
        sum_sq_acc.add(number * number)

    total = sum_acc.value
    return {
        "segment_id": segment.segment_id,
        "order": segment.order,
        "shape": _shape(segment.length),
        "length": segment.length,
        "valid_count": valid_count,
        "compact_valid_count": valid_count,
        "status": "valid",
        "marker": None,
        "mean": total / valid_count,
        "max": float(np.max(compact)),
        "min": float(np.min(compact)),
        "sum": total,
        "sum_sq": sum_sq_acc.value,
    }


def reference_reduce(segment: Segment, markers: Markers) -> dict[str, Any]:
    """Independent elementwise reference; it deliberately does not use compact_reduce."""

    if segment.length == 0:
        result = _unavailable_result(
            segment, status="empty_segment", marker=markers.empty_segment
        )
        result["method"] = "elementwise_python_reference"
        return result

    count = 0
    minimum = math.inf
    maximum = -math.inf
    valid_values: list[float] = []
    for index in range(segment.length):
        if not bool(segment.valid_mask[index]):
            continue
        value = float(segment.values[index])
        count += 1
        minimum = min(minimum, value)
        maximum = max(maximum, value)
        valid_values.append(value)

    if count == 0:
        result = _unavailable_result(
            segment, status="all_masked", marker=markers.all_masked
        )
        result["method"] = "elementwise_python_reference"
        return result

    total = math.fsum(valid_values)
    return {
        "segment_id": segment.segment_id,
        "order": segment.order,
        "shape": _shape(segment.length),
        "length": segment.length,
        "valid_count": count,
        "status": "valid",
        "marker": None,
        "mean": total / count,
        "max": maximum,
        "min": minimum,
        "sum": total,
        "sum_sq": math.fsum(value * value for value in valid_values),
        "method": "elementwise_python_reference",
    }


def compare_reductions(
    compact: dict[str, Any],
    reference: dict[str, Any],
    tolerance: float,
) -> dict[str, Any]:
    """Compare compact and elementwise outputs with explicit per-field checks."""

    numeric_fields = ("mean", "max", "min", "sum")

    def numeric_equal(left: Any, right: Any) -> bool:
        if left is None and right is None:
            return True
        if left is None or right is None:
            return False
        return math.isclose(
            float(left), float(right), rel_tol=tolerance, abs_tol=tolerance
        )

    checks = {
        "status": compact["status"] == reference["status"],
        "marker": compact["marker"] == reference["marker"],
        "length": compact["length"] == reference["length"],
        "shape": compact["shape"] == reference["shape"],
        "valid_count": compact["valid_count"] == reference["valid_count"],
    }
    for field in numeric_fields:
        checks[field] = numeric_equal(compact[field], reference[field])

    differences: dict[str, dict[str, Any]] = {}
    for field, passed in checks.items():
        if not passed:
            differences[field] = {
                "compact": compact.get(field),
                "reference": reference.get(field),
            }

    return {
        "segment_id": compact["segment_id"],
        "shape": compact["shape"],
        "status": compact["status"],
        "marker": compact["marker"],
        "consistent": all(checks.values()),
        "checks": checks,
        "differences": differences,
    }


def build_invalid_segment_report(reductions: list[dict[str, Any]]) -> dict[str, Any]:
    all_masked: list[dict[str, Any]] = []
    empty_segments: list[dict[str, Any]] = []
    unavailable: list[dict[str, Any]] = []
    for reduction in reductions:
        if reduction["status"] == "all_masked":
            item = {
                "segment_id": reduction["segment_id"],
                "order": reduction["order"],
                "valid_count": 0,
                "masked_bit_count": reduction["length"],
                "marker": reduction["marker"],
                "reason": "all_valid_mask_bits_are_false",
            }
            all_masked.append(item)
            unavailable.append(
                {
                    "segment_id": item["segment_id"],
                    "status": "all_masked",
                    "marker": item["marker"],
                }
            )
        elif reduction["status"] == "empty_segment":
            item = {
                "segment_id": reduction["segment_id"],
                "order": reduction["order"],
                "valid_count": 0,
                "collection_size": 0,
                "marker": reduction["marker"],
                "reason": "no_elements_in_segment",
            }
            empty_segments.append(item)
            unavailable.append(
                {
                    "segment_id": item["segment_id"],
                    "status": "empty_segment",
                    "marker": item["marker"],
                }
            )
    return {
        "schema_version": "1.0",
        "all_masked_segments": all_masked,
        "empty_segments": empty_segments,
        "unavailable_segments": unavailable,
        "counts": {
            "all_masked": len(all_masked),
            "empty_segments": len(empty_segments),
            "unavailable": len(unavailable),
        },
    }


def _decimal_relative_error(approximation: float, reference: Decimal) -> Decimal:
    approximate_decimal = Decimal.from_float(float(approximation))
    if reference == 0:
        if approximate_decimal == 0:
            return Decimal(0)
        return abs(approximate_decimal)
    return abs(approximate_decimal - reference) / abs(reference)


def build_error_report(
    batch: DetectionBatch,
    reductions: list[dict[str, Any]],
    threshold: float,
) -> dict[str, Any]:
    """Compare compensated accumulation with a Decimal high-precision reference."""

    entries: list[dict[str, Any]] = []
    max_error = Decimal(0)
    max_segment_id: str | None = None
    max_metric: str | None = None
    exceeded_segment_ids: list[str] = []

    for segment, reduction in zip(batch.segments, reductions, strict=True):
        if reduction["status"] != "valid":
            entries.append(
                {
                    "segment_id": reduction["segment_id"],
                    "status": reduction["status"],
                    "marker": reduction["marker"],
                    "error_evaluated": False,
                    "sum_relative_error": None,
                    "sum_sq_relative_error": None,
                    "mean_relative_error": None,
                    "within_error_threshold": None,
                }
            )
            continue

        compact = segment.compact_values()
        reference_sum = Decimal(0)
        reference_sum_sq = Decimal(0)
        for value in compact:
            decimal_value = Decimal.from_float(float(value))
            reference_sum += decimal_value
            reference_sum_sq += decimal_value * decimal_value
        reference_mean = reference_sum / Decimal(int(compact.size))

        sum_error = _decimal_relative_error(reduction["sum"], reference_sum)
        sum_sq_error = _decimal_relative_error(reduction["sum_sq"], reference_sum_sq)
        mean_error = _decimal_relative_error(reduction["mean"], reference_mean)
        segment_max_error = max(sum_error, sum_sq_error, mean_error)
        if segment_max_error > max_error:
            max_error = segment_max_error
            max_segment_id = reduction["segment_id"]
            if segment_max_error == sum_error:
                max_metric = "sum"
            elif segment_max_error == sum_sq_error:
                max_metric = "sum_sq"
            else:
                max_metric = "mean"

        within_threshold = segment_max_error <= Decimal(str(threshold))
        if not within_threshold:
            exceeded_segment_ids.append(reduction["segment_id"])
        entries.append(
            {
                "segment_id": reduction["segment_id"],
                "status": reduction["status"],
                "marker": reduction["marker"],
                "error_evaluated": True,
                "valid_count": reduction["valid_count"],
                "compensated_sum": reduction["sum"],
                "reference_sum": float(reference_sum),
                "sum_relative_error": float(sum_error),
                "compensated_sum_sq": reduction["sum_sq"],
                "reference_sum_sq": float(reference_sum_sq),
                "sum_sq_relative_error": float(sum_sq_error),
                "compensated_mean": reduction["mean"],
                "reference_mean": float(reference_mean),
                "mean_relative_error": float(mean_error),
                "max_relative_error": float(segment_max_error),
                "within_error_threshold": bool(within_threshold),
            }
        )

    return {
        "schema_version": "1.0",
        "threshold": threshold,
        "reference_method": "Decimal.from_float exact-decimal accumulation",
        "accumulation_method": "Neumaier compensated summation of readings and squares",
        "max_relative_error": float(max_error),
        "max_relative_error_segment_id": max_segment_id,
        "max_relative_error_metric": max_metric,
        "exceeded_segment_ids": exceeded_segment_ids,
        "all_evaluated_segments_within_threshold": not exceeded_segment_ids,
        "segments": entries,
    }


__all__ = [
    "NeumaierAccumulator",
    "build_error_report",
    "build_invalid_segment_report",
    "compact_reduce",
    "compare_reductions",
    "reference_reduce",
]
