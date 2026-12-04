"""Stable integer-only grouping statistics used by the cost planner."""

from __future__ import annotations

from typing import Iterable

from .model import DetectionRecord, group_key_bytes, group_key_text, make_group_key


def compute_summary(
    records: Iterable[DetectionRecord],
    group_key_mode: str,
    head_group_fraction_percent: int,
) -> dict:
    counts: dict[tuple, int] = {}
    total_records = 0
    for record in records:
        key = make_group_key(record, group_key_mode)
        counts[key] = counts.get(key, 0) + 1
        total_records += 1

    cardinality = len(counts)
    if total_records == 0 or cardinality == 0:
        raise ValueError("summary requires at least one record")

    key_sizes = {
        key: len(group_key_bytes(key, group_key_mode)) for key in counts
    }
    ordered_keys = sorted(
        counts,
        key=lambda key: (
            -counts[key],
            group_key_bytes(key, group_key_mode),
            group_key_text(key, group_key_mode),
        ),
    )
    max_group_size = counts[ordered_keys[0]]
    head_group_count = max(
        1, (cardinality * head_group_fraction_percent + 99) // 100
    )
    head_records = sum(counts[key] for key in ordered_keys[:head_group_count])
    head_ratio_ppm = (head_records * 1_000_000) // total_records
    top_group_ratio_ppm = (max_group_size * 1_000_000) // total_records
    total_key_bytes = sum(key_sizes.values())
    mean_group_size = total_records // cardinality
    average_group_key_bytes = total_key_bytes // cardinality

    # Fixed insertion order is part of the public result contract.
    return {
        "record_count": total_records,
        "group_key_cardinality": cardinality,
        "mean_records_per_group": mean_group_size,
        "max_records_per_group": max_group_size,
        "head_group_fraction_percent": head_group_fraction_percent,
        "head_group_count": head_group_count,
        "head_group_records": head_records,
        "head_group_ratio_ppm": head_ratio_ppm,
        "top_group_ratio_ppm": top_group_ratio_ppm,
        "group_key_total_bytes": total_key_bytes,
        "mean_group_key_bytes": average_group_key_bytes,
        "average_group_size": mean_group_size,
    }


def scaled_summary(summary: dict, factor: int) -> dict:
    """Derive a valid doubled-record-count summary with unchanged groups."""

    result = dict(summary)
    result["record_count"] = summary["record_count"] * factor
    result["mean_records_per_group"] = (
        result["record_count"] // result["group_key_cardinality"]
    )
    result["average_group_size"] = result["mean_records_per_group"]
    result["max_records_per_group"] = summary["max_records_per_group"] * factor
    result["head_group_records"] = summary["head_group_records"] * factor
    # Group-key bytes and cardinality do not change when each group is repeated.
    result["top_group_ratio_ppm"] = (
        result["max_records_per_group"] * 1_000_000
    ) // result["record_count"]
    result["head_group_ratio_ppm"] = (
        result["head_group_records"] * 1_000_000
    ) // result["record_count"]
    return result


def skew_boosted_summary(summary: dict, boost_ppm: int = 250_000) -> dict:
    """Derive an integer summary with a stricter head-group concentration."""

    result = dict(summary)
    new_ratio_ppm = min(950_000, summary["head_group_ratio_ppm"] + boost_ppm)
    result["head_group_ratio_ppm"] = new_ratio_ppm
    result["head_group_records"] = (
        summary["record_count"] * new_ratio_ppm + 999_999
    ) // 1_000_000
    per_head_group = (
        result["head_group_records"] + result["head_group_count"] - 1
    ) // result["head_group_count"]
    result["max_records_per_group"] = max(
        summary["max_records_per_group"], per_head_group
    )
    result["mean_records_per_group"] = (
        result["record_count"] // result["group_key_cardinality"]
    )
    result["average_group_size"] = result["mean_records_per_group"]
    result["top_group_ratio_ppm"] = (
        result["max_records_per_group"] * 1_000_000
    ) // result["record_count"]
    return result
