from __future__ import annotations

from typing import Any, Iterable

import numpy as np

GROUP_SEPARATOR = "\u241f"


def group_key(region: str, center_code: str) -> str:
    return f"{region}{GROUP_SEPARATOR}{center_code}"


def _empty_state(region: str, center_code: str) -> dict[str, Any]:
    return {
        "region": region,
        "center_code": center_code,
        "count": 0,
        "sum_actual_mileage": 0.0,
        "sum_planned_mileage": 0.0,
        "retained_count": 0,
        "sum_retention_minutes": 0.0,
    }


def aggregate_chunks(
    joined_rows: Iterable[dict[str, Any]],
    threshold_minutes: float,
    chunk_size: int = 4096,
    previous_state: dict[str, dict[str, Any]] | None = None,
    allowed_groups: set[tuple[str, str]] | None = None,
) -> dict[str, dict[str, Any]]:
    rows = list(joined_rows)
    if allowed_groups is None:
        output_state: dict[str, dict[str, Any]] = {}
    else:
        output_state = {
            key: dict(value)
            for key, value in (previous_state or {}).items()
            if (value["region"], value["center_code"]) not in allowed_groups
        }
    partial: dict[str, dict[str, Any]] = {}

    for start in range(0, len(rows), chunk_size):
        chunk = rows[start : start + chunk_size]
        if not chunk:
            continue
        regions = np.asarray([row["center_region"] for row in chunk], dtype=object)
        centers = np.asarray([row["center_code"] for row in chunk], dtype=object)
        actual = np.asarray([row["actual_mileage"] for row in chunk], dtype=np.float64)
        planned = np.asarray([row["planned_mileage"] for row in chunk], dtype=np.float64)
        retention = np.asarray([row["_retention_minutes"] for row in chunk], dtype=np.float64)
        retained = retention > threshold_minutes

        if allowed_groups is not None:
            keep = np.asarray(
                [
                    (str(region), str(center)) in allowed_groups
                    for region, center in zip(regions.tolist(), centers.tolist())
                ],
                dtype=bool,
            )
            if not np.any(keep):
                continue
            regions = regions[keep]
            centers = centers[keep]
            actual = actual[keep]
            planned = planned[keep]
            retention = retention[keep]
            retained = retained[keep]

        keys = np.empty(len(chunk) if allowed_groups is None else len(regions), dtype=[("region", "U64"), ("center", "U32")])
        keys["region"] = regions.astype(str)
        keys["center"] = centers.astype(str)
        unique_keys, inverse = np.unique(keys, return_inverse=True)
        group_count = len(unique_keys)
        counts = np.bincount(inverse, minlength=group_count)
        actual_sum = np.bincount(inverse, weights=actual, minlength=group_count)
        planned_sum = np.bincount(inverse, weights=planned, minlength=group_count)
        retention_sum = np.bincount(inverse, weights=retention, minlength=group_count)
        retained_sum = np.bincount(
            inverse, weights=retained.astype(np.int64), minlength=group_count
        )

        for index, unique in enumerate(unique_keys):
            region = str(unique["region"])
            center = str(unique["center"])
            key = group_key(region, center)
            state = partial.setdefault(key, _empty_state(region, center))
            state["count"] += int(counts[index])
            state["sum_actual_mileage"] += float(actual_sum[index])
            state["sum_planned_mileage"] += float(planned_sum[index])
            state["retained_count"] += int(retained_sum[index])
            state["sum_retention_minutes"] += float(retention_sum[index])

    output_state.update(partial)
    return output_state


def metrics_from_state(state: dict[str, dict[str, Any]]) -> list[dict[str, Any]]:
    metrics: list[dict[str, Any]] = []
    for key in sorted(state, key=lambda item: (state[item]["region"], state[item]["center_code"])):
        value = state[key]
        count = int(value["count"])
        if count:
            avg_actual = value["sum_actual_mileage"] / count
            avg_planned = value["sum_planned_mileage"] / count
            mileage_deviation = (value["sum_actual_mileage"] - value["sum_planned_mileage"]) / count
            retention_rate = value["retained_count"] / count
        else:
            avg_actual = 0.0
            avg_planned = 0.0
            mileage_deviation = 0.0
            retention_rate = 0.0
        metrics.append(
            {
                "region": value["region"],
                "center_code": value["center_code"],
                "dispatch_count": count,
                "avg_actual_mileage": avg_actual,
                "avg_planned_mileage": avg_planned,
                "avg_mileage_deviation": mileage_deviation,
                "retained_count": int(value["retained_count"]),
                "retention_rate": retention_rate,
                "total_actual_mileage": value["sum_actual_mileage"],
                "total_planned_mileage": value["sum_planned_mileage"],
                "total_retention_minutes": value["sum_retention_minutes"],
            }
        )
    return metrics


def metrics_by_group(state: dict[str, dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return {
        (row["region"], row["center_code"]): row
        for row in metrics_from_state(state)
    }
