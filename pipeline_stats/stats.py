from __future__ import annotations

import math
from collections import Counter
from typing import Any, Iterable, Mapping, Sequence


def _value_sort_key(value: Any) -> tuple[int, int, Any]:
    # SQLite can return mixed storage classes. Null values are ordered last.
    if value is None:
        return (1, 0, "")
    if isinstance(value, bool):
        return (0, 0, int(value))
    if isinstance(value, (int, float)):
        return (0, 0, float(value))
    if isinstance(value, str):
        return (0, 1, value)
    if isinstance(value, bytes):
        return (0, 2, value)
    return (0, 3, repr(value))


def _hashable_value(value: Any) -> Any:
    if isinstance(value, bytearray):
        return bytes(value)
    if isinstance(value, list):
        return tuple(_hashable_value(item) for item in value)
    if isinstance(value, dict):
        return tuple(sorted((str(key), _hashable_value(item)) for key, item in value.items()))
    return value


def _is_number(value: Any) -> bool:
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def build_equi_depth_histogram(values: Iterable[Any], bucket_count: int) -> dict[str, Any]:
    """Build an equal-depth histogram whose cuts are sorted-rank quantiles.

    Every input value belongs to exactly one bucket by construction. Bucket
    bounds are inclusive at both ends; equal values can therefore legitimately
    appear at a boundary shared by adjacent buckets. Assignment is by sorted
    rank, which is the definition used by this histogram.
    """
    if isinstance(bucket_count, bool) or not isinstance(bucket_count, int):
        raise ValueError("bucket_count must be an integer")
    if bucket_count <= 0:
        raise ValueError("bucket_count must be greater than zero")

    sorted_values = sorted(list(values), key=_value_sort_key)
    sample_size = len(sorted_values)
    if sample_size == 0:
        return {
            "requested_buckets": bucket_count,
            "effective_buckets": 0,
            "sample_size": 0,
            "buckets": [],
            "boundaries": [],
            "quantile_values": [],
            "assignment_mode": "sorted_rank",
            "counts_sum": 0,
            "null_count": 0,
        }

    effective_buckets = min(bucket_count, sample_size)
    buckets: list[dict[str, Any]] = []
    for index in range(effective_buckets):
        start_rank = (index * sample_size) // effective_buckets
        end_rank = ((index + 1) * sample_size) // effective_buckets
        lower = sorted_values[start_rank]
        upper = sorted_values[end_rank - 1]
        buckets.append(
            {
                "index": index,
                "lower": lower,
                "upper": upper,
                "lower_inclusive": True,
                "upper_inclusive": True,
                "count": end_rank - start_rank,
                "fraction": (end_rank - start_rank) / sample_size,
                "start_rank": start_rank,
                "end_rank_exclusive": end_rank,
            }
        )

    boundaries: list[dict[str, Any]] = []
    for index in range(effective_buckets + 1):
        rank = min((index * sample_size) // effective_buckets, sample_size - 1)
        boundaries.append(
            {
                "quantile": index / effective_buckets,
                "rank": rank,
                "value": sorted_values[rank],
            }
        )

    quantile_values = []
    for step in range(11):
        probability = step / 10
        rank = int(round(probability * (sample_size - 1)))
        quantile_values.append(
            {
                "probability": probability,
                "rank": rank,
                "value": sorted_values[rank],
            }
        )

    return {
        "requested_buckets": bucket_count,
        "effective_buckets": effective_buckets,
        "sample_size": sample_size,
        "buckets": buckets,
        "boundaries": boundaries,
        "quantile_values": quantile_values,
        "assignment_mode": "sorted_rank",
        "counts_sum": sum(bucket["count"] for bucket in buckets),
        "null_count": sum(1 for value in sorted_values if value is None),
    }


def estimate_ndv(
    values: Sequence[Any],
    population_rows: int,
    *,
    low_cardinality_threshold: int = 32,
    confidence_level: float = 0.95,
) -> dict[str, Any]:
    """Estimate distinct values using one sampled row set.

    Low-cardinality samples report the exact sampled distinct count. A full
    sample is also exact. High-cardinality samples are scaled by population
    coverage and receive a confidence interval; extrapolated values are never
    below the observed distinct count or above the table row count.
    """
    if population_rows < 0:
        raise ValueError("population_rows must not be negative")
    if low_cardinality_threshold < 0:
        raise ValueError("low_cardinality_threshold must not be negative")
    if not 0 < confidence_level < 1:
        raise ValueError("confidence_level must be between zero and one")

    sample_rows = len(values)
    population_rows = max(population_rows, sample_rows)
    counts = Counter(_hashable_value(value) for value in values)
    sample_distinct = len(counts)

    if sample_rows == 0:
        return {
            "exact": True,
            "method": "empty_sample",
            "class": "exact",
            "sample_distinct": 0,
            "estimate": 0,
            "lower": 0,
            "upper": 0,
            "confidence_level": confidence_level,
            "sample_rows": 0,
            "population_rows": population_rows,
            "sample_coverage": 0.0,
            "uncertainty_interval": [0, 0],
        }

    coverage = sample_rows / population_rows if population_rows else 1.0
    full_sample = sample_rows >= population_rows
    low_cardinality = sample_distinct <= low_cardinality_threshold

    if full_sample or low_cardinality:
        method = "exact_full_scan" if full_sample else "exact_low_cardinality_sample"
        frequency_rows = (
            sorted(
                counts.items(),
                key=lambda item: (-item[1], _value_sort_key(item[0])),
            )
            if low_cardinality
            else []
        )
        return {
            "exact": True,
            "method": method,
            "class": "exact",
            "sample_distinct": sample_distinct,
            "estimate": sample_distinct,
            "lower": sample_distinct,
            "upper": sample_distinct,
            "confidence_level": confidence_level,
            "sample_rows": sample_rows,
            "population_rows": population_rows,
            "sample_coverage": coverage,
            "uncertainty_interval": [sample_distinct, sample_distinct],
            "value_frequencies": [
                {
                    "value": value,
                    "count": count,
                    "sample_fraction": round(count / sample_rows, 8),
                }
                for value, count in frequency_rows
            ],
            "notes": (
                "Exact over the sampled row set because the cardinality is low."
                if not full_sample
                else "Exact because every table row is in the sample."
            ),
        }

    raw_estimate = sample_distinct / coverage
    estimate = min(population_rows, max(sample_distinct, int(round(raw_estimate))))

    z_score = 1.959963984540054 if abs(confidence_level - 0.95) < 1e-12 else 1.959963984540054
    finite_population_factor = max(0.0, 1.0 - coverage)
    relative_margin = z_score * math.sqrt(finite_population_factor / sample_rows)
    relative_margin *= 1.0 + (1.0 / math.sqrt(sample_distinct))
    relative_margin = min(1.0, relative_margin)

    lower = max(sample_distinct, int(math.floor(estimate * (1.0 - relative_margin))))
    upper = min(population_rows, int(math.ceil(estimate * (1.0 + relative_margin))))
    lower = min(lower, estimate)
    upper = max(upper, estimate)

    return {
        "exact": False,
        "method": "sample_ratio_extrapolation",
        "class": "estimated",
        "sample_distinct": sample_distinct,
        "estimate": estimate,
        "raw_extrapolated_estimate": round(raw_estimate, 6),
        "lower": lower,
        "upper": upper,
        "confidence_level": confidence_level,
        "sample_rows": sample_rows,
        "population_rows": population_rows,
        "sample_coverage": coverage,
        "uncertainty_interval": [lower, upper],
    }


def _quantile_shift(old_histogram: Mapping[str, Any], new_histogram: Mapping[str, Any]) -> float:
    old_values = [
        item.get("value")
        for item in old_histogram.get("quantile_values", [])
    ]
    new_values = [
        item.get("value")
        for item in new_histogram.get("quantile_values", [])
    ]
    if not old_values or not new_values:
        return 1.0

    length = min(len(old_values), len(new_values))
    old_values = old_values[:length]
    new_values = new_values[:length]

    numeric_values = [
        value
        for value in old_values + new_values
        if _is_number(value)
    ]
    if len(numeric_values) == len(old_values) + len(new_values):
        scale = max(
            max(numeric_values) - min(numeric_values),
            max(abs(value) for value in numeric_values),
            1e-12,
        )
        shifts = [
            min(1.0, abs(float(old_value) - float(new_value)) / scale)
            for old_value, new_value in zip(old_values, new_values)
        ]
    else:
        shifts = [
            0.0 if old_value == new_value else 1.0
            for old_value, new_value in zip(old_values, new_values)
        ]

    return sum(shifts) / len(shifts)


def _ndv_change(old_ndv: Mapping[str, Any], new_ndv: Mapping[str, Any]) -> float:
    old_estimate = float(old_ndv.get("estimate", old_ndv.get("sample_distinct", 0)))
    new_estimate = float(new_ndv.get("estimate", new_ndv.get("sample_distinct", 0)))
    denominator = max(old_estimate, new_estimate, 1.0)
    return min(1.0, abs(new_estimate - old_estimate) / denominator)


def stale_degree(
    old_histograms: Mapping[str, Mapping[str, Any]],
    old_ndv: Mapping[str, Mapping[str, Any]],
    new_histograms: Mapping[str, Mapping[str, Any]],
    new_ndv: Mapping[str, Mapping[str, Any]],
    *,
    quantile_weight: float = 0.65,
    ndv_weight: float = 0.35,
) -> dict[str, Any]:
    """Measure summary drift from quantile movement and NDV change."""
    if quantile_weight < 0 or ndv_weight < 0:
        raise ValueError("stale-degree weights must not be negative")
    total_weight = quantile_weight + ndv_weight
    if total_weight <= 0:
        raise ValueError("at least one stale-degree weight must be positive")
    quantile_weight /= total_weight
    ndv_weight /= total_weight

    all_columns = sorted(set(old_histograms) | set(new_histograms) | set(old_ndv) | set(new_ndv))
    columns: dict[str, Any] = {}
    scores: list[float] = []

    for column in all_columns:
        old_histogram = old_histograms.get(column)
        new_histogram = new_histograms.get(column)
        if old_histogram is None or new_histogram is None:
            quantile_component = 1.0
        else:
            quantile_component = _quantile_shift(old_histogram, new_histogram)

        old_column_ndv = old_ndv.get(column)
        new_column_ndv = new_ndv.get(column)
        if old_column_ndv is None or new_column_ndv is None:
            ndv_component = 1.0
        else:
            ndv_component = _ndv_change(old_column_ndv, new_column_ndv)

        score = quantile_weight * quantile_component + ndv_weight * ndv_component
        scores.append(score)
        columns[column] = {
            "quantile_shift": round(quantile_component, 6),
            "ndv_change": round(ndv_component, 6),
            "column_stale_degree": round(score, 6),
        }

    degree = sum(scores) / len(scores) if scores else 1.0
    return {
        "degree": round(min(1.0, max(0.0, degree)), 6),
        "quantile_weight": round(quantile_weight, 6),
        "ndv_weight": round(ndv_weight, 6),
        "columns": columns,
        "compared_columns": all_columns,
    }
