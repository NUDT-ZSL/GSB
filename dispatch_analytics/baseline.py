from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

from .io_utils import parse_timestamp, read_csv, to_bool, to_float
from .normalization import normalize_center_code, split_aliases


def _resolve_center(raw: str, aliases: dict[str, str], centers: dict[str, dict[str, Any]]):
    canonical = aliases.get(normalize_center_code(raw))
    return centers.get(canonical) if canonical else None


def _dedup_dispatch(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[(row["waybill_no"], int(row["node_seq"]))].append(row)
    keep: list[dict[str, Any]] = []
    for key, bucket in buckets.items():
        bucket.sort(key=lambda row: (parse_timestamp(row["dispatch_time"]), row["dispatch_id"]))
        keep.append(bucket[0])
    return keep


def _dedup_paths(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    buckets: dict[tuple[str, int], list[dict[str, Any]]] = defaultdict(list)
    for row in rows:
        buckets[(row["waybill_no"], int(row["node_seq"]))].append(row)
    keep: list[dict[str, Any]] = []
    for key, bucket in buckets.items():
        bucket.sort(
            key=lambda row: (
                parse_timestamp(row["arrival_time"]),
                parse_timestamp(row["departure_time"]),
                row.get("source_system", ""),
            )
        )
        keep.append(bucket[0])
    return keep


def full_join_baseline(version_dir: Path, spec: dict[str, Any]) -> dict[tuple[str, str], dict[str, Any]]:
    """Straight-line Python baseline: scan -> deduplicate -> join -> group."""
    centers_raw = read_csv(version_dir / "centers.csv")
    routes_raw = read_csv(version_dir / "routes.csv")
    dispatch_raw = read_csv(version_dir / "dispatch_records.csv")
    paths_raw = read_csv(version_dir / "waybill_paths.csv")

    aliases: dict[str, str] = {}
    centers: dict[str, dict[str, Any]] = {}
    for row in centers_raw:
        canonical = normalize_center_code(row["center_code"])
        if not canonical:
            continue
        centers[canonical] = {
            "region": row["region"],
            "active": to_bool(row["active"]),
        }
        for alias in [row["center_code"], *split_aliases(row.get("aliases", ""))]:
            normalized = normalize_center_code(alias)
            if normalized:
                aliases[normalized] = canonical

    routes: dict[str, dict[str, Any]] = {
        row["route_id"]: {
            "planned_mileage": to_float(row["planned_mileage"]),
            "active": to_bool(row["active"]),
        }
        for row in routes_raw
    }

    dispatch_filter = spec["filters"]["dispatch"]
    excluded_statuses = {status.upper() for status in dispatch_filter["excluded_statuses"]}
    time_from = parse_timestamp(dispatch_filter["dispatch_time_from"])
    time_to = parse_timestamp(dispatch_filter["dispatch_time_to"])
    require_valid_path = bool(spec["filters"]["path"]["require_valid_node"])
    require_active_route = bool(spec["filters"]["route"]["require_active"])
    require_active_center = bool(spec["filters"]["center"]["require_active"])
    threshold = float(spec["retention_threshold_minutes"])

    dispatch_candidates: list[dict[str, Any]] = []
    for row in dispatch_raw:
        center = _resolve_center(row.get("center_code", ""), aliases, centers)
        if not center:
            continue
        enriched = dict(row)
        enriched["_canonical_center"] = normalize_center_code(row["center_code"])
        enriched["_region"] = center["region"]
        enriched["_active_center"] = center["active"]
        enriched["_moment"] = parse_timestamp(row["dispatch_time"])
        dispatch_candidates.append(enriched)

    path_candidates: list[dict[str, Any]] = []
    for row in paths_raw:
        center = _resolve_center(row.get("center_code", ""), aliases, centers)
        if not center:
            continue
        enriched = dict(row)
        enriched["_canonical_center"] = normalize_center_code(row["center_code"])
        enriched["_arrival"] = parse_timestamp(row["arrival_time"])
        enriched["_departure"] = parse_timestamp(row["departure_time"])
        path_candidates.append(enriched)

    dispatch_rows = _dedup_dispatch(dispatch_candidates)
    path_rows = _dedup_paths(path_candidates)
    dispatch_rows = [
        row
        for row in dispatch_rows
        if (not require_active_center or row["_active_center"])
        and time_from <= row["_moment"] <= time_to
        and str(row.get("delivery_status", "")).upper() not in excluded_statuses
    ]
    path_rows = [
        row
        for row in path_rows
        if not require_valid_path or to_bool(row.get("valid_node", ""))
    ]
    path_by_key = {
        (row["waybill_no"], int(row["node_seq"]), row["_canonical_center"]): row
        for row in path_rows
    }

    groups: dict[tuple[str, str], dict[str, Any]] = {}
    for dispatch in dispatch_rows:
        key = (
            dispatch["waybill_no"],
            int(dispatch["node_seq"]),
            dispatch["_canonical_center"],
        )
        path = path_by_key.get(key)
        if not path:
            continue
        route = routes.get(path.get("route_id", ""))
        if not route or (require_active_route and not route["active"]):
            continue
        retention = max(0.0, (path["_departure"] - path["_arrival"]).total_seconds() / 60)
        group = (dispatch["_region"], dispatch["_canonical_center"])
        state = groups.setdefault(
            group,
            {
                "region": group[0],
                "center_code": group[1],
                "dispatch_count": 0,
                "sum_actual_mileage": 0.0,
                "sum_planned_mileage": 0.0,
                "retained_count": 0,
                "sum_retention_minutes": 0.0,
            },
        )
        state["dispatch_count"] += 1
        state["sum_actual_mileage"] += to_float(dispatch["actual_mileage"])
        state["sum_planned_mileage"] += route["planned_mileage"]
        state["sum_retention_minutes"] += retention
        if retention > threshold:
            state["retained_count"] += 1

    metrics: dict[tuple[str, str], dict[str, Any]] = {}
    for group, state in groups.items():
        count = state["dispatch_count"]
        metrics[group] = {
            **state,
            "avg_actual_mileage": state["sum_actual_mileage"] / count if count else 0.0,
            "avg_mileage_deviation": (
                (state["sum_actual_mileage"] - state["sum_planned_mileage"]) / count
                if count
                else 0.0
            ),
            "retention_rate": state["retained_count"] / count if count else 0.0,
        }
    return metrics


def compare_group_metrics(
    incremental_state: dict[str, dict[str, Any]],
    baseline: dict[tuple[str, str], dict[str, Any]],
    tolerance: float = 1e-9,
) -> tuple[dict[str, Any], list[dict[str, Any]], list[dict[str, Any]]]:
    from .aggregate import metrics_by_group

    computed = metrics_by_group(incremental_state)
    all_groups = sorted(set(computed) | set(baseline))
    checks: list[dict[str, Any]] = []
    differences: list[dict[str, Any]] = []
    for group in all_groups:
        actual = computed.get(group)
        expected = baseline.get(group)
        actual_count = actual["dispatch_count"] if actual else 0
        expected_count = expected["dispatch_count"] if expected else 0
        actual_avg = actual["avg_actual_mileage"] if actual else 0.0
        expected_avg = expected["avg_actual_mileage"] if expected else 0.0
        actual_dev = actual["avg_mileage_deviation"] if actual else 0.0
        expected_dev = expected["avg_mileage_deviation"] if expected else 0.0
        actual_retention = actual["retention_rate"] if actual else 0.0
        expected_retention = expected["retention_rate"] if expected else 0.0
        count_diff = actual_count - expected_count
        avg_diff = actual_avg - expected_avg
        dev_diff = actual_dev - expected_dev
        retention_diff = actual_retention - expected_retention
        ok = (
            count_diff == 0
            and abs(avg_diff) <= tolerance
            and abs(dev_diff) <= tolerance
            and abs(retention_diff) <= tolerance
        )
        check = {
            "region": group[0],
            "center_code": group[1],
            "computed_dispatch_count": actual_count,
            "baseline_dispatch_count": expected_count,
            "count_difference": count_diff,
            "computed_avg_actual_mileage": actual_avg,
            "baseline_avg_actual_mileage": expected_avg,
            "avg_actual_mileage_difference": 0.0 if abs(avg_diff) <= tolerance else avg_diff,
            "computed_avg_mileage_deviation": actual_dev,
            "baseline_avg_mileage_deviation": expected_dev,
            "avg_mileage_deviation_difference": 0.0 if abs(dev_diff) <= tolerance else dev_diff,
            "computed_retention_rate": actual_retention,
            "baseline_retention_rate": expected_retention,
            "retention_rate_difference": 0.0 if abs(retention_diff) <= tolerance else retention_diff,
            "status": "consistent" if ok else "difference",
        }
        checks.append(check)
        if not ok:
            differences.append(check)

    report = {
        "baseline_method": "single-process full scan -> independent dedup -> direct join -> Python group aggregation",
        "does_not_use_incremental_state": True,
        "compared_group_count": len(all_groups),
        "tolerance": tolerance,
        "consistent": not differences,
        "difference_count": len(differences),
        "differences": differences,
        "checked_metrics": [
            "dispatch_count",
            "avg_actual_mileage",
            "avg_mileage_deviation",
            "retention_rate",
        ],
    }
    return report, checks, differences
