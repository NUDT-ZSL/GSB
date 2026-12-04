"""Stable per-group result comparison and truth verification."""

from __future__ import annotations

from typing import Dict

from .model import (
    GroupKey,
    GroupValue,
    group_key_bytes,
    group_key_text,
)


def compare_group_maps(
    left: Dict[GroupKey, GroupValue],
    right: Dict[GroupKey, GroupValue],
    left_name: str,
    right_name: str,
    group_key_mode: str,
) -> dict:
    count_mismatches = []
    sum_mismatches = []
    missing_on_left = []
    missing_on_right = []
    all_keys = sorted(
        set(left) | set(right),
        key=lambda key: group_key_bytes(key, group_key_mode),
    )
    for key in all_keys:
        text = group_key_text(key, group_key_mode)
        left_value = left.get(key)
        right_value = right.get(key)
        if left_value is None:
            missing_on_left.append(
                {
                    "group_key": text,
                    "present_on": right_name,
                    f"{left_name}_count": None,
                    f"{left_name}_amplitude_sum": None,
                    f"{right_name}_count": right_value.count,
                    f"{right_name}_amplitude_sum": right_value.amplitude_sum,
                }
            )
            continue
        if right_value is None:
            missing_on_right.append(
                {
                    "group_key": text,
                    "present_on": left_name,
                    f"{left_name}_count": left_value.count,
                    f"{left_name}_amplitude_sum": left_value.amplitude_sum,
                    f"{right_name}_count": None,
                    f"{right_name}_amplitude_sum": None,
                }
            )
            continue
        if left_value.count != right_value.count:
            count_mismatches.append(
                {
                    "group_key": text,
                    f"{left_name}_count": left_value.count,
                    f"{right_name}_count": right_value.count,
                }
            )
        if left_value.amplitude_sum != right_value.amplitude_sum:
            sum_mismatches.append(
                {
                    "group_key": text,
                    f"{left_name}_amplitude_sum": left_value.amplitude_sum,
                    f"{right_name}_amplitude_sum": right_value.amplitude_sum,
                }
            )

    has_differences = bool(
        count_mismatches
        or sum_mismatches
        or missing_on_left
        or missing_on_right
    )
    return {
        "left_name": left_name,
        "right_name": right_name,
        "left_group_count": len(left),
        "right_group_count": len(right),
        "count_mismatches": count_mismatches,
        "amplitude_sum_mismatches": sum_mismatches,
        f"missing_on_{left_name}": missing_on_left,
        f"missing_on_{right_name}": missing_on_right,
        "missing_groups": {
            f"missing_on_{left_name}": missing_on_left,
            f"missing_on_{right_name}": missing_on_right,
        },
        "difference_total": (
            len(count_mismatches)
            + len(sum_mismatches)
            + len(missing_on_left)
            + len(missing_on_right)
        ),
        "has_differences": has_differences,
        "is_consistent": not has_differences,
    }


def verify_truth(
    candidate: Dict[GroupKey, GroupValue],
    truth: Dict[GroupKey, GroupValue],
    candidate_name: str,
    group_key_mode: str,
) -> dict:
    comparison = compare_group_maps(
        candidate,
        truth,
        candidate_name,
        "truth",
        group_key_mode,
    )
    return {
        "candidate": candidate_name,
        "group_count": len(candidate),
        "truth_group_count": len(truth),
        "count_mismatches": comparison["count_mismatches"],
        "amplitude_sum_mismatches": comparison[
            "amplitude_sum_mismatches"
        ],
        "missing_groups": comparison["missing_groups"],
        "matches_truth": comparison["is_consistent"],
    }
