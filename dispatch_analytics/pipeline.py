from __future__ import annotations

import fnmatch
from pathlib import Path
from typing import Any

from .aggregate import aggregate_chunks, metrics_by_group, metrics_from_state
from .baseline import compare_group_metrics, full_join_baseline
from .dedup import deduplicate_records
from .io_utils import (
    atomic_write_json,
    file_fingerprints,
    parse_timestamp,
    read_csv,
    read_json,
    sha256_file,
    to_bool,
    to_float,
    write_csv,
)
from .normalization import (
    build_center_registry,
    build_mapping_output,
    enrich_records,
)
from .scoring import cross_batch_stability_report, score_delayed_waybills
from .stats_join import estimate_candidates, execute_join_order, reconcile_estimates, table_statistics


def _record_ref_dispatch(row: dict[str, Any]) -> str:
    return str(row.get("dispatch_id", ""))


def _record_ref_path(row: dict[str, Any]) -> str:
    return f"{row.get('waybill_no', '')}#{int(row.get('node_seq', 0)):03d}"


def _normalization_record(row: dict[str, Any], source_table: str, reference: str) -> dict[str, Any]:
    return {
        "source_table": source_table,
        "record_ref": reference,
        "raw_code": row.get("_center_raw", ""),
        "normalized_code": row.get("_center_normalized", ""),
        "canonical_code": row.get("center_code", ""),
    }


def load_version(version_dir: Path, spec: dict[str, Any]) -> dict[str, Any]:
    centers_raw = read_csv(version_dir / "centers.csv")
    routes_raw = read_csv(version_dir / "routes.csv")
    dispatch_raw = read_csv(version_dir / "dispatch_records.csv")
    paths_raw = read_csv(version_dir / "waybill_paths.csv")
    registry = build_center_registry(centers_raw)

    dispatch_resolved, dispatch_map, dispatch_unmappable = enrich_records(
        dispatch_raw,
        registry,
        "dispatch_records",
        _record_ref_dispatch,
    )
    path_resolved, path_map, path_unmappable = enrich_records(
        paths_raw,
        registry,
        "waybill_paths",
        _record_ref_path,
    )
    observed_map = dispatch_map + path_map
    normalized_records = [
        _normalization_record(row, "dispatch_records", _record_ref_dispatch(row))
        for row in dispatch_resolved
        if row.get("_center_was_normalized")
    ] + [
        _normalization_record(row, "waybill_paths", _record_ref_path(row))
        for row in path_resolved
        if row.get("_center_was_normalized")
    ]

    kept_dispatch, kept_path, conflicts, dedup_summary = deduplicate_records(
        dispatch_resolved,
        path_resolved,
        timestamp_alignment_tolerance_minutes=int(
            spec.get("timestamp_alignment_tolerance_minutes", 180)
        ),
    )
    dispatch_filter = spec["filters"]["dispatch"]
    dispatch_from = parse_timestamp(dispatch_filter["dispatch_time_from"])
    dispatch_to = parse_timestamp(dispatch_filter["dispatch_time_to"])
    excluded_statuses = {status.upper() for status in dispatch_filter["excluded_statuses"]}

    dispatch_filtered_pre_dedup = [
        row
        for row in dispatch_resolved
        if dispatch_from <= parse_timestamp(row["dispatch_time"]) <= dispatch_to
        and str(row.get("delivery_status", "")).upper() not in excluded_statuses
    ]
    dispatch_filtered = [
        row
        for row in kept_dispatch
        if dispatch_from <= row["_dispatch_time"] <= dispatch_to
        and str(row.get("delivery_status", "")).upper() not in excluded_statuses
    ]
    require_valid_path = bool(spec["filters"]["path"]["require_valid_node"])
    path_filtered_pre_dedup = [
        row
        for row in path_resolved
        if not require_valid_path or to_bool(row.get("valid_node", ""))
    ]
    path_filtered = [
        row
        for row in kept_path
        if not require_valid_path or to_bool(row.get("valid_node", ""))
    ]

    centers = [
        {
            "center_code": row["center_code"],
            "center_region": row["region"],
            "center_name": row["center_name"],
            "center_active": row["active"],
        }
        for row in centers_raw
        if registry["centers_by_code"]
    ]
    if bool(spec["filters"]["center"]["require_active"]):
        centers = [
            row
            for row in centers
            if registry["centers_by_code"][row["center_code"]]["active"]
        ]
    routes = [
        {
            "route_id": row["route_id"],
            "origin_center_code": row["origin_center_code"],
            "dest_center_code": row["dest_center_code"],
            "planned_mileage": to_float(row["planned_mileage"]),
            "route_active": to_bool(row["active"]),
        }
        for row in routes_raw
        if not bool(spec["filters"]["route"]["require_active"])
        or to_bool(row["active"])
    ]

    dispatch_table: list[dict[str, Any]] = []
    for row in dispatch_filtered:
        dispatch_table.append(
            {
                "join_key": f"{row['_node_key']}|{row['center_code']}",
                "waybill_node_key": row["_node_key"],
                "waybill_no": row["waybill_no"],
                "node_seq": int(row["node_seq"]),
                "dispatch_id": row["dispatch_id"],
                "center_code": row["center_code"],
                "dispatch_route_id": row["route_id"],
                "dispatch_time": row["dispatch_time"],
                "_dispatch_time": row["_dispatch_time"],
                "actual_mileage": row["_actual_mileage"],
                "delivery_status": row.get("delivery_status", ""),
            }
        )
    path_table: list[dict[str, Any]] = []
    for row in path_filtered:
        path_table.append(
            {
                "join_key": f"{row['_node_key']}|{row['center_code']}",
                "waybill_node_key": row["_node_key"],
                "waybill_no": row["waybill_no"],
                "node_seq": int(row["node_seq"]),
                "path_center_code": row["center_code"],
                "route_id": row["route_id"],
                "arrival_time": row["arrival_time"],
                "departure_time": row["departure_time"],
                "node_status": row.get("node_status", ""),
                "_retention_minutes": row["_retention_minutes"],
            }
        )
    tables = {"C": centers, "D": dispatch_table, "W": path_table, "R": routes}

    path_by_node_key: dict[str, dict[str, Any]] = {}
    for path in path_filtered:
        path_by_node_key.setdefault(path["_node_key"], path)
    missing_path_nodes: list[dict[str, Any]] = []
    center_mismatches: list[dict[str, Any]] = []
    for dispatch in dispatch_filtered:
        path = path_by_node_key.get(dispatch["_node_key"])
        if not path:
            missing_path_nodes.append(
                {
                    "waybill_no": dispatch["waybill_no"],
                    "node_seq": dispatch["node_seq"],
                    "center_code": dispatch["center_code"],
                    "dispatch_id": dispatch["dispatch_id"],
                    "reason": "missing_or_invalid_path_node",
                }
            )
        elif path["center_code"] != dispatch["center_code"]:
            center_mismatches.append(
                {
                    "waybill_no": dispatch["waybill_no"],
                    "node_seq": dispatch["node_seq"],
                    "dispatch_id": dispatch["dispatch_id"],
                    "dispatch_center": dispatch["center_code"],
                    "path_center": path["center_code"],
                    "reason": "dispatch_path_center_mismatch",
                }
            )

    filtered_counts = {
        "C": len(centers),
        "D": len(dispatch_filtered_pre_dedup),
        "W": len(path_filtered_pre_dedup),
        "R": len(routes),
    }
    selection_basis = {
        "C": "center active = true",
        "D": "dispatch_time within query interval and delivery_status not excluded",
        "W": "valid_node = true (center code must also be resolvable)",
        "R": "route active = true",
    }
    join_key_ndv = {
        "C": {"center_code": len({row["center_code"] for row in centers})},
        "D": {
            "join_key": len({row["join_key"] for row in dispatch_table}),
            "center_code": len({row["center_code"] for row in dispatch_table}),
            "dispatch_route_id": len({row["dispatch_route_id"] for row in dispatch_table}),
        },
        "W": {
            "join_key": len({row["join_key"] for row in path_table}),
            "route_id": len({row["route_id"] for row in path_table}),
        },
        "R": {"route_id": len({row["route_id"] for row in routes})},
    }
    raw_tables = {"C": centers_raw, "D": dispatch_raw, "W": paths_raw, "R": routes_raw}
    statistics = table_statistics(raw_tables, filtered_counts, selection_basis, join_key_ndv)

    return {
        "version_dir": version_dir,
        "raw_tables": raw_tables,
        "registry": registry,
        "observed_map_rows": observed_map,
        "normalized_records": normalized_records,
        "unmappable_rows": dispatch_unmappable + path_unmappable,
        "kept_dispatch": kept_dispatch,
        "kept_path": kept_path,
        "conflicts": conflicts,
        "dedup_summary": dedup_summary,
        "missing_path_nodes": missing_path_nodes,
        "center_mismatches": center_mismatches,
        "tables": tables,
        "statistics": statistics,
    }


def _route_matches_scope(route_id: str, scopes: list[str]) -> bool:
    return any(fnmatch.fnmatchcase(route_id, scope) for scope in scopes)


def derive_affected_groups(
    version_data: dict[str, Any],
    manifest: dict[str, Any],
) -> dict[tuple[str, str], dict[str, Any]]:
    time_from = parse_timestamp(manifest["logical_time_start"])
    time_to = parse_timestamp(manifest["logical_time_end"])
    scopes = manifest.get("route_scope", ["*"])
    registry = version_data["registry"]
    affected: dict[tuple[str, str], dict[str, Any]] = {}

    for row in version_data["kept_dispatch"]:
        if not (time_from <= row["_dispatch_time"] <= time_to):
            continue
        if not _route_matches_scope(row.get("route_id", ""), scopes):
            continue
        center = row["center_code"]
        region = registry["centers_by_code"][center]["region"]
        key = (region, center)
        item = affected.setdefault(
            key,
            {
                "region": region,
                "center_code": center,
                "batch_id": manifest["batch_id"],
                "reason": "logical_time_window_and_route_scope",
                "dispatch_rows_in_scope": 0,
                "path_rows_in_scope": 0,
            },
        )
        item["dispatch_rows_in_scope"] += 1

    for row in version_data["kept_path"]:
        if not (time_from <= row["_departure_time"] <= time_to):
            continue
        if not _route_matches_scope(row.get("route_id", ""), scopes):
            continue
        center = row["center_code"]
        region = registry["centers_by_code"][center]["region"]
        key = (region, center)
        item = affected.setdefault(
            key,
            {
                "region": region,
                "center_code": center,
                "batch_id": manifest["batch_id"],
                "reason": "logical_time_window_and_route_scope",
                "dispatch_rows_in_scope": 0,
                "path_rows_in_scope": 0,
            },
        )
        item["path_rows_in_scope"] += 1
    return affected


def _previous_metrics(previous_state: dict[str, dict[str, Any]]) -> dict[tuple[str, str], dict[str, Any]]:
    return metrics_by_group(previous_state)


def _metric_delta(current: float, previous: float | None) -> float | None:
    return None if previous is None else current - previous


def _incremental_comparison(
    previous_state: dict[str, dict[str, Any]],
    current_state: dict[str, dict[str, Any]],
    affected: dict[tuple[str, str], dict[str, Any]],
) -> list[dict[str, Any]]:
    prior = _previous_metrics(previous_state)
    current = metrics_by_group(current_state)
    rows: list[dict[str, Any]] = []
    for group in sorted(set(affected) | (set(affected) & set(current)), key=lambda item: (item[0], item[1])):
        before = prior.get(group)
        after = current.get(group)
        if before and after:
            status = "UPDATED"
        elif after:
            status = "NEW_GROUP"
        elif before:
            status = "REMOVED_GROUP"
        else:
            status = "NO_FACT_AFTER_RECOMPUTE"
        rows.append(
            {
                "region": group[0],
                "center_code": group[1],
                "status": status,
                "prior_count": before["dispatch_count"] if before else 0,
                "new_count": after["dispatch_count"] if after else 0,
                "count_delta": (after["dispatch_count"] if after else 0)
                - (before["dispatch_count"] if before else 0),
                "prior_avg_actual_mileage": before["avg_actual_mileage"] if before else None,
                "new_avg_actual_mileage": after["avg_actual_mileage"] if after else None,
                "avg_actual_mileage_delta": _metric_delta(
                    after["avg_actual_mileage"] if after else 0.0,
                    before["avg_actual_mileage"] if before else None,
                ),
                "prior_avg_mileage_deviation": before["avg_mileage_deviation"] if before else None,
                "new_avg_mileage_deviation": after["avg_mileage_deviation"] if after else None,
                "avg_mileage_deviation_delta": _metric_delta(
                    after["avg_mileage_deviation"] if after else 0.0,
                    before["avg_mileage_deviation"] if before else None,
                ),
                "prior_retention_rate": before["retention_rate"] if before else None,
                "new_retention_rate": after["retention_rate"] if after else None,
                "retention_rate_delta": _metric_delta(
                    after["retention_rate"] if after else 0.0,
                    before["retention_rate"] if before else None,
                ),
            }
        )
    return rows


def _exception_register(
    version_data: dict[str, Any],
    normalization_ambiguous: dict[str, list[str]],
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for item in version_data["unmappable_rows"]:
        rows.append(
            {
                "issue_type": "unnormalizable_center_code",
                "source_table": item["source_table"],
                "record_ref": item["record_ref"],
                "reason": item["reason"],
                "details": item["raw_code"],
            }
        )
    for item in version_data["missing_path_nodes"]:
        rows.append(
            {
                "issue_type": "missing_path_node",
                "source_table": "dispatch_records",
                "record_ref": item["dispatch_id"],
                "reason": item["reason"],
                "details": f"{item['waybill_no']}#{int(item['node_seq']):03d}/{item['center_code']}",
            }
        )
    for item in version_data["center_mismatches"]:
        rows.append(
            {
                "issue_type": "center_mismatch",
                "source_table": "dispatch_records+waybill_paths",
                "record_ref": item["dispatch_id"],
                "reason": item["reason"],
                "details": f"{item['dispatch_center']}!={item['path_center']}",
            }
        )
    for item in version_data["conflicts"]:
        rows.append(
            {
                "issue_type": item["conflict_type"],
                "source_table": item["source_table"],
                "record_ref": item["waybill_node_key"],
                "reason": item["reason"],
                "details": item["resolution"],
            }
        )
    for normalized, canonical_codes in normalization_ambiguous.items():
        rows.append(
            {
                "issue_type": "ambiguous_center_alias",
                "source_table": "centers",
                "record_ref": normalized,
                "reason": "one_alias_maps_to_multiple_canonical_codes",
                "details": "|".join(canonical_codes),
            }
        )
    return rows


def _write_version_reports(
    output_dir: Path,
    version_data: dict[str, Any],
    manifest: dict[str, Any],
    spec: dict[str, Any],
    join_decision: dict[str, Any],
    reconciliation: list[dict[str, Any]],
    joined_rows: list[dict[str, Any]],
    state: dict[str, dict[str, Any]],
    affected: dict[tuple[str, str], dict[str, Any]],
    incremental_rows: list[dict[str, Any]],
    delayed_scores: list[dict[str, Any]],
    score_contract: dict[str, Any],
    score_stability: dict[str, Any],
    consistency_report: dict[str, Any],
    consistency_checks: list[dict[str, Any]],
    baseline: dict[tuple[str, str], dict[str, Any]],
    snapshot_action: str,
    snapshot_reason: str,
) -> dict[str, Any]:
    output_dir.mkdir(parents=True, exist_ok=True)
    mapping = build_mapping_output(version_data["registry"], version_data["observed_map_rows"])
    write_csv(
        output_dir / "center_normalization_map.csv",
        mapping,
        [
            "raw_code",
            "normalized_code",
            "canonical_code",
            "center_name",
            "region",
            "mapping_status",
            "observation_count",
        ],
    )
    write_csv(
        output_dir / "normalized_records.csv",
        version_data["normalized_records"],
        ["source_table", "record_ref", "raw_code", "normalized_code", "canonical_code"],
    )
    write_csv(
        output_dir / "unnormalizable_records.csv",
        version_data["unmappable_rows"],
        ["source_table", "record_ref", "raw_code", "normalized_code", "reason"],
    )
    write_csv(
        output_dir / "missing_path_nodes.csv",
        version_data["missing_path_nodes"],
        ["waybill_no", "node_seq", "center_code", "dispatch_id", "reason"],
    )
    write_csv(
        output_dir / "conflict_records.csv",
        version_data["conflicts"],
        [
            "conflict_type",
            "source_table",
            "waybill_node_key",
            "kept_ref",
            "rejected_ref",
            "reason",
            "kept_values",
            "rejected_values",
            "resolution",
        ],
    )
    exception_register = _exception_register(version_data, version_data["registry"]["ambiguous"])
    write_csv(
        output_dir / "exception_register.csv",
        exception_register,
        ["issue_type", "source_table", "record_ref", "reason", "details"],
    )
    atomic_write_json(output_dir / "table_column_stats.json", version_data["statistics"])
    atomic_write_json(output_dir / "join_decision.json", join_decision)
    write_csv(
        output_dir / "join_reconciliation.csv",
        reconciliation,
        [
            "step",
            "added_table",
            "predicate",
            "estimated_rows",
            "actual_rows",
            "difference",
            "absolute_difference",
            "relative_error",
            "tolerance",
            "within_tolerance",
            "basis",
        ],
    )
    candidate_rows: list[dict[str, Any]] = []
    for candidate in join_decision["candidates"]:
        for node in candidate["nodes"]:
            candidate_rows.append(
                {
                    "candidate_order": candidate["order_label"],
                    "candidate_status": candidate["status"],
                    "candidate_total_cost": candidate["total_cost"],
                    "candidate_eliminated_reason": candidate["eliminated_reason"],
                    "step": node["step"],
                    "added_table": node["added_table"],
                    "estimated_rows": node["estimated_rows"],
                    "estimated_selectivity": node["estimated_selectivity"],
                    "basis": node["basis"],
                }
            )
    write_csv(
        output_dir / "join_candidates.csv",
        candidate_rows,
        [
            "candidate_order",
            "candidate_status",
            "candidate_total_cost",
            "candidate_eliminated_reason",
            "step",
            "added_table",
            "estimated_rows",
            "estimated_selectivity",
            "basis",
        ],
    )
    metrics = metrics_from_state(state)
    write_csv(
        output_dir / "dispatch_group_metrics.csv",
        metrics,
        [
            "region",
            "center_code",
            "dispatch_count",
            "avg_actual_mileage",
            "avg_planned_mileage",
            "avg_mileage_deviation",
            "retained_count",
            "retention_rate",
            "total_actual_mileage",
            "total_planned_mileage",
            "total_retention_minutes",
        ],
    )
    atomic_write_json(
        output_dir / "aggregate_state.json",
        {
            "dataset_version": manifest["dataset_version"],
            "state_contract": {
                "key": "region + separator + center_code",
                "merge": "replace affected group; preserve unaffected group",
                "fields": [
                    "count",
                    "sum_actual_mileage",
                    "sum_planned_mileage",
                    "retained_count",
                    "sum_retention_minutes",
                ],
            },
            "groups": state,
        },
    )
    affected_rows = sorted(affected.values(), key=lambda row: (row["region"], row["center_code"]))
    write_csv(
        output_dir / "affected_groups.csv",
        affected_rows,
        [
            "region",
            "center_code",
            "batch_id",
            "reason",
            "dispatch_rows_in_scope",
            "path_rows_in_scope",
        ],
    )
    write_csv(
        output_dir / "incremental_comparison.csv",
        incremental_rows,
        [
            "region",
            "center_code",
            "status",
            "prior_count",
            "new_count",
            "count_delta",
            "prior_avg_actual_mileage",
            "new_avg_actual_mileage",
            "avg_actual_mileage_delta",
            "prior_avg_mileage_deviation",
            "new_avg_mileage_deviation",
            "avg_mileage_deviation_delta",
            "prior_retention_rate",
            "new_retention_rate",
            "retention_rate_delta",
        ],
    )
    write_csv(
        output_dir / "delayed_waybill_scores.csv",
        delayed_scores,
        [
            "rank",
            "waybill_no",
            "score",
            "mileage_component",
            "retention_component",
            "actual_mileage_total",
            "planned_mileage_total",
            "mileage_deviation",
            "retention_minutes_total",
            "delayed_node_count",
            "node_count",
            "delay_reasons",
            "first_dispatch_time",
            "node_keys",
            "score_basis",
        ],
    )
    atomic_write_json(
        output_dir / "delayed_score_report.json",
        {
            "sort_contract": score_contract,
            "cross_batch_stability": score_stability,
            "ranked_waybills": delayed_scores,
        },
    )
    atomic_write_json(output_dir / "consistency_report.json", consistency_report)
    write_csv(
        output_dir / "group_consistency_checks.csv",
        consistency_checks,
        [
            "region",
            "center_code",
            "computed_dispatch_count",
            "baseline_dispatch_count",
            "count_difference",
            "computed_avg_actual_mileage",
            "baseline_avg_actual_mileage",
            "avg_actual_mileage_difference",
            "computed_avg_mileage_deviation",
            "baseline_avg_mileage_deviation",
            "avg_mileage_deviation_difference",
            "computed_retention_rate",
            "baseline_retention_rate",
            "retention_rate_difference",
            "status",
        ],
    )
    write_csv(
        output_dir / "difference_details.csv",
        consistency_report["differences"],
        [
            "region",
            "center_code",
            "computed_dispatch_count",
            "baseline_dispatch_count",
            "count_difference",
            "computed_avg_actual_mileage",
            "baseline_avg_actual_mileage",
            "avg_actual_mileage_difference",
            "computed_avg_mileage_deviation",
            "baseline_avg_mileage_deviation",
            "avg_mileage_deviation_difference",
            "computed_retention_rate",
            "baseline_retention_rate",
            "retention_rate_difference",
            "status",
        ],
    )
    baseline_rows = [
        {
            "region": group[0],
            "center_code": group[1],
            **baseline[group],
        }
        for group in sorted(baseline)
    ]
    write_csv(
        output_dir / "full_baseline_metrics.csv",
        baseline_rows,
        [
            "region",
            "center_code",
            "dispatch_count",
            "avg_actual_mileage",
            "avg_mileage_deviation",
            "retention_rate",
        ],
    )

    summary = {
        "dataset_version": manifest["dataset_version"],
        "batch_id": manifest["batch_id"],
        "snapshot_action": snapshot_action,
        "snapshot_reason": snapshot_reason,
        "normalization": {
            "rule": version_data["registry"]["rule"],
            "normalized_record_count": len(version_data["normalized_records"]),
            "unmappable_record_count": len(version_data["unmappable_rows"]),
            "ambiguous_alias_count": len(version_data["registry"]["ambiguous"]),
        },
        "dedup": version_data["dedup_summary"],
        "join": {
            "selected_order": join_decision["selected_order"],
            "selected_order_label": join_decision["selected_order_label"],
            "selected_cost": join_decision["selected_cost"],
            "actual_final_rows": len(joined_rows),
            "reconciliation_checks": len(reconciliation),
            "reconciliation_outside_tolerance": sum(
                not row["within_tolerance"] for row in reconciliation
            ),
        },
        "affected_group_count": len(affected),
        "group_count": len(state),
        "delayed_waybill_count": len(delayed_scores),
        "consistency": {
            "consistent": consistency_report["consistent"],
            "checked_group_count": consistency_report["compared_group_count"],
            "difference_count": consistency_report["difference_count"],
        },
    }
    atomic_write_json(output_dir / "run_summary.json", summary)
    return summary


def _snapshot_payload(
    version_data: dict[str, Any],
    manifest: dict[str, Any],
    spec: dict[str, Any],
    version_dir: Path,
    query_spec_path: Path,
    selected_join: dict[str, Any],
    reconciliation: list[dict[str, Any]],
    affected: dict[tuple[str, str], dict[str, Any]],
    state: dict[str, dict[str, Any]],
    delayed_scores: list[dict[str, Any]],
    score_contract: dict[str, Any],
    snapshot_action: str,
    snapshot_reason: str,
    previous: dict[str, Any] | None,
) -> dict[str, Any]:
    files = [
        version_dir / "centers.csv",
        version_dir / "routes.csv",
        version_dir / "dispatch_records.csv",
        version_dir / "waybill_paths.csv",
        version_dir / "batch_manifest.json",
        query_spec_path,
    ]
    mapping = build_mapping_output(version_data["registry"], version_data["observed_map_rows"])
    processed = list((previous or {}).get("processed_batches", []))
    if manifest["batch_id"] not in {item["batch_id"] for item in processed}:
        processed.append(
            {
                "batch_id": manifest["batch_id"],
                "dataset_version": manifest["dataset_version"],
                "mode": manifest["mode"],
                "logical_time_start": manifest["logical_time_start"],
                "logical_time_end": manifest["logical_time_end"],
                "route_scope": manifest["route_scope"],
            }
        )
    return {
        "schema_version": 1,
        "dataset_version": manifest["dataset_version"],
        "manifest": manifest,
        "query_spec_version": spec["spec_version"],
        "query_spec_sha256": sha256_file(query_spec_path),
        "input_fingerprints": file_fingerprints(files),
        "snapshot_action": snapshot_action,
        "snapshot_reason": snapshot_reason,
        "normalization": {
            "rule": version_data["registry"]["rule"],
            "mapping": mapping,
            "unmappable_records": version_data["unmappable_rows"],
            "normalized_record_count": len(version_data["normalized_records"]),
            "missing_path_node_count": len(version_data["missing_path_nodes"]),
            "center_mismatch_count": len(version_data["center_mismatches"]),
        },
        "selected_join": {
            "order": selected_join["selected_order"],
            "order_label": selected_join["selected_order_label"],
            "tree": selected_join["selected_tree"],
            "cost": selected_join["selected_cost"],
            "cost_model": selected_join["cost_model"],
        },
        "estimate_actual_reconciliation": reconciliation,
        "affected_groups": sorted(
            affected.values(), key=lambda row: (row["region"], row["center_code"])
        ),
        "group_state": state,
        "delayed_waybills": delayed_scores,
        "score_sort_contract": score_contract,
        "processed_batches": processed,
        "snapshot_sequence": int((previous or {}).get("snapshot_sequence", 0)) + 1,
        "resume_contract": {
            "reuse_when": "dataset_version and input fingerprints match",
            "incremental_when": "manifest.mode=append and base_version=snapshot.dataset_version",
            "replace_when": "initial/full mode, base mismatch, query version change, or fingerprint change",
            "write_mode": "atomic whole-file replacement",
        },
    }


def run_pipeline(
    data_root: Path = Path("data"),
    report_root: Path = Path("reports"),
    snapshot_path: Path = Path("artifacts/snapshot.json"),
    versions: list[str] | None = None,
    reset: bool = False,
) -> dict[str, Any]:
    versions = versions or ["v1", "v2"]
    query_spec_path = data_root / "query_spec.json"
    spec = read_json(query_spec_path)
    artifact_dir = snapshot_path.parent
    previous = None if reset else (read_json(snapshot_path) if snapshot_path.exists() else None)
    results: dict[str, Any] = {}

    for version in versions:
        version_dir = data_root / version
        manifest = read_json(version_dir / "batch_manifest.json")
        version_data = load_version(version_dir, spec)
        files = [
            version_dir / "centers.csv",
            version_dir / "routes.csv",
            version_dir / "dispatch_records.csv",
            version_dir / "waybill_paths.csv",
            version_dir / "batch_manifest.json",
            query_spec_path,
        ]
        fingerprints = file_fingerprints(files)
        same_version = (
            previous is not None
            and previous.get("dataset_version") == manifest["dataset_version"]
            and previous.get("input_fingerprints") == fingerprints
            and previous.get("query_spec_sha256") == sha256_file(query_spec_path)
        )
        compatible_append = (
            previous is not None
            and manifest.get("mode") == "append"
            and manifest.get("base_version") == previous.get("dataset_version")
            and previous.get("query_spec_sha256") == sha256_file(query_spec_path)
        )
        if reset and previous is None:
            snapshot_action = "FULL_REPLACE"
            snapshot_reason = "reset requested"
        elif same_version:
            snapshot_action = "CACHED_STATE_REUSED"
            snapshot_reason = "dataset version and input fingerprints match persisted snapshot"
        elif compatible_append:
            snapshot_action = "INCREMENTAL_APPEND"
            snapshot_reason = (
                f"batch declares base_version={manifest['base_version']}"
            )
        elif previous is None:
            snapshot_action = "FULL_REPLACE"
            snapshot_reason = "no persisted snapshot; initial full computation"
        else:
            snapshot_action = "FULL_REPLACE"
            snapshot_reason = (
                "version/base/query/fingerprint changed incompatibly; replace snapshot state"
            )

        join_decision = estimate_candidates(
            version_data["tables"],
            int(spec["join"]["max_intermediate_rows"]),
        )
        selected_order = tuple(join_decision["selected_order"])
        joined_rows, actual_stages = execute_join_order(version_data["tables"], selected_order)
        reconciliation = reconcile_estimates(
            join_decision,
            actual_stages,
            float(spec["join"]["estimate_relative_tolerance"]),
        )

        previous_state: dict[str, dict[str, Any]] = (
            previous.get("group_state", {}) if previous is not None else {}
        )
        threshold = float(spec["retention_threshold_minutes"])
        chunk_size = int(spec["join"]["aggregation_chunk_size"])
        derived_affected = derive_affected_groups(version_data, manifest)
        if snapshot_action == "INCREMENTAL_APPEND":
            affected = derived_affected
            state = aggregate_chunks(
                joined_rows,
                threshold,
                chunk_size,
                previous_state=previous_state,
                allowed_groups=set(affected),
            )
        elif snapshot_action == "CACHED_STATE_REUSED":
            affected = {}
            state = {
                key: dict(value) for key, value in previous_state.items()
            }
        else:
            state = aggregate_chunks(
                joined_rows,
                threshold,
                chunk_size,
                previous_state=None,
                allowed_groups=None,
            )
            affected = {
                (row["region"], row["center_code"]): {
                    "region": row["region"],
                    "center_code": row["center_code"],
                    "batch_id": manifest["batch_id"],
                    "reason": "full_recompute_after_snapshot_replacement",
                    "dispatch_rows_in_scope": 0,
                    "path_rows_in_scope": 0,
                }
                for row in metrics_from_state(state)
            }

        incremental_rows = _incremental_comparison(previous_state, state, affected)
        delayed_scores, score_contract = score_delayed_waybills(
            joined_rows,
            threshold,
            int(spec["scoring"]["mileage_deviation_weight"]),
            int(spec["scoring"]["retention_minutes_weight"]),
            spec["scoring"]["delayed_statuses"],
        )
        score_stability = cross_batch_stability_report(
            (previous or {}).get("delayed_waybills", []),
            delayed_scores,
            (previous or {}).get("dataset_version"),
            snapshot_action in {"INCREMENTAL_APPEND", "CACHED_STATE_REUSED"},
        )
        baseline = full_join_baseline(version_dir, spec)
        consistency_report, consistency_checks, _ = compare_group_metrics(state, baseline)

        output_dir = report_root / version
        summary = _write_version_reports(
            output_dir=output_dir,
            version_data=version_data,
            manifest=manifest,
            spec=spec,
            join_decision=join_decision,
            reconciliation=reconciliation,
            joined_rows=joined_rows,
            state=state,
            affected=affected,
            incremental_rows=incremental_rows,
            delayed_scores=delayed_scores,
            score_contract=score_contract,
            score_stability=score_stability,
            consistency_report=consistency_report,
            consistency_checks=consistency_checks,
            baseline=baseline,
            snapshot_action=snapshot_action,
            snapshot_reason=snapshot_reason,
        )

        mapping = build_mapping_output(version_data["registry"], version_data["observed_map_rows"])
        write_csv(
            artifact_dir / "center_normalization_map.csv",
            mapping,
            [
                "raw_code",
                "normalized_code",
                "canonical_code",
                "center_name",
                "region",
                "mapping_status",
                "observation_count",
            ],
        )
        atomic_write_json(artifact_dir / "join_decision.json", join_decision)
        write_csv(
            artifact_dir / "join_reconciliation.csv",
            reconciliation,
            [
                "step",
                "added_table",
                "predicate",
                "estimated_rows",
                "actual_rows",
                "difference",
                "absolute_difference",
                "relative_error",
                "tolerance",
                "within_tolerance",
                "basis",
            ],
        )
        write_csv(
            artifact_dir / "affected_groups.csv",
            sorted(affected.values(), key=lambda row: (row["region"], row["center_code"])),
            [
                "region",
                "center_code",
                "batch_id",
                "reason",
                "dispatch_rows_in_scope",
                "path_rows_in_scope",
            ],
        )
        atomic_write_json(
            artifact_dir / "aggregate_state.json",
            {"dataset_version": manifest["dataset_version"], "groups": state},
        )

        snapshot = _snapshot_payload(
            version_data=version_data,
            manifest=manifest,
            spec=spec,
            version_dir=version_dir,
            query_spec_path=query_spec_path,
            selected_join=join_decision,
            reconciliation=reconciliation,
            affected=affected,
            state=state,
            delayed_scores=delayed_scores,
            score_contract=score_contract,
            snapshot_action=snapshot_action,
            snapshot_reason=snapshot_reason,
            previous=previous,
        )
        atomic_write_json(snapshot_path, snapshot)
        previous = snapshot
        results[version] = summary

    final_snapshot = read_json(snapshot_path)
    acceptance_checks = {
        "all_group_metrics_match_full_baseline": all(
            result["consistency"]["consistent"]
            and result["consistency"]["difference_count"] == 0
            for result in results.values()
        ),
        "normalization_mapping_persisted": bool(
            final_snapshot.get("normalization", {}).get("mapping")
        ),
        "selected_join_persisted": bool(final_snapshot.get("selected_join", {}).get("order")),
        "estimate_actual_reconciliation_persisted": (
            "estimate_actual_reconciliation" in final_snapshot
        ),
        "affected_groups_persisted": "affected_groups" in final_snapshot,
        "aggregate_state_persisted": bool(final_snapshot.get("group_state")),
    }
    atomic_write_json(
        report_root / "latest_summary.json",
        {
            "versions": versions,
            "results": results,
            "snapshot_path": str(snapshot_path),
            "acceptance": {
                "passed": all(acceptance_checks.values()),
                "checks": acceptance_checks,
            },
        },
    )
    return results
