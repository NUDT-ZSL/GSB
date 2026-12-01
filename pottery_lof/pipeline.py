"""One-configuration screening run: end-to-end deterministic pipeline."""

from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .baseline import build_baselines
from .classify import classify_candidates
from .config import (
    config_fingerprint,
    file_sha256,
    grouping_description,
    params_without_runtime_path,
    snapshot_id,
)
from .dataio import load_table
from .encoding import build_bundle, nonfinite_rows
from .errors import Code
from .lof import compute_group_lof
from .persistence import BatchStore, annotate_review_state, render_feature_matrix_csv, utc_now_iso
from .util import json_safe


@dataclass
class PipelineOutput:
    result: dict[str, Any]
    paths: dict[str, str] | None
    store: BatchStore


def _filter_table_rows(table, bad_positions: set[int]):
    from dataclasses import replace

    kept = [row for i, row in enumerate(table.rows) if i not in bad_positions]
    return replace(table, rows=kept)


def run_pipeline(
    features_path: str | Path,
    params: dict[str, Any],
    *,
    params_path: str | Path | None = None,
    batch_name: str | None = None,
    records_dir: str | Path | None = None,
    persist: bool = True,
) -> PipelineOutput:
    """Run the full kernel for one parameter configuration.

    The computation is deterministic: no randomness is used inside the
    screening kernel; identical feature bytes + identical merged params
    yield identical scores, ordering and candidate sets.
    """
    features_path = Path(features_path)
    clean_params = params_without_runtime_path(params)
    snap_id = snapshot_id(clean_params)
    fp = config_fingerprint(clean_params)
    batch_name = batch_name or features_path.stem
    records_dir = Path(records_dir or clean_params.get("paths", {}).get("records_dir", "records"))
    store = BatchStore(records_dir)

    feature_sha = file_sha256(features_path)
    params_sha = file_sha256(params_path) if params_path is not None and Path(params_path).exists() else None
    table_data_rows = _count_data_rows(features_path)

    table = load_table(features_path, clean_params)
    skipped = list(table.skipped)
    warnings = list(table.warnings)

    # Group-scoped bundle used for LOF.  Defensive finite check: any row
    # whose encoded matrix is non-finite is quarantined as a shard skip.
    bundle = build_bundle(table, clean_params, numeric_scope="group")
    bad_positions = set(nonfinite_rows(bundle))
    if bad_positions:
        for pos in sorted(bad_positions):
            skipped.append(
                {
                    "raw_id": bundle.row_ids[pos],
                    "line": bundle.row_lines[pos],
                    "code": Code.MATRIX_NONFINITE,
                    "reason": "编码/标准化后的特征矩阵出现非有限值，跳过该陶片",
                    "field": None,
                    "raw_value": None,
                }
            )
        table = _filter_table_rows(table, bad_positions)
        bundle = build_bundle(table, clean_params, numeric_scope="group")

    bundle_global = build_bundle(table, clean_params, numeric_scope="global")
    bad_global = set(nonfinite_rows(bundle_global))
    if bad_global:  # pragma: no cover - guarded by the group check above
        for pos in sorted(bad_global):
            skipped.append(
                {
                    "raw_id": bundle_global.row_ids[pos],
                    "line": bundle_global.row_lines[pos],
                    "code": Code.MATRIX_NONFINITE,
                    "reason": "全局标准化矩阵出现非有限值，跳过该陶片",
                }
            )
        table = _filter_table_rows(table, bad_global)
        bundle = build_bundle(table, clean_params, numeric_scope="group")
        bundle_global = build_bundle(table, clean_params, numeric_scope="global")

    # Group shards by the resolved grouping key (order of first appearance).
    group_order: list[str] = []
    group_positions: dict[str, list[int]] = {}
    for pos, key in enumerate(bundle.group_keys):
        if key not in group_positions:
            group_positions[key] = []
            group_order.append(key)
        group_positions[key].append(pos)

    group_results = []
    compute_anomalies: list[dict[str, Any]] = []
    for key in group_order:
        group_result = compute_group_lof(key, group_positions[key], bundle, clean_params)
        group_results.append(group_result)
        compute_anomalies.extend(group_result.anomalies)
    skipped.extend(compute_anomalies)

    group_baselines, candidates = build_baselines(group_results, clean_params)

    # Global mixed distance matrix for the attribution classification.
    from .distances import mixed_distance_matrix

    dist_global = mixed_distance_matrix(
        bundle_global.matrix,
        [col["kind"] for col in bundle_global.columns],
        categorical_weight=float(clean_params["distance"].get("categorical_weight", 1.0)),
        numeric_weight=float(clean_params["distance"].get("numeric_weight", 1.0)),
        metric=str(clean_params["distance"].get("metric", "mixed_weighted")),
    )
    classify_candidates(candidates, bundle_global, dist_global, clean_params)

    evidence: list[dict[str, Any]] = []
    for group_result in group_results:
        evidence.extend(group_result.evidence)
    evidence.sort(key=lambda ev: (ev["line"], ev["shard_id"]))

    sparse_groups = [g["group"] for g in group_baselines if g["sparse"]]

    result: dict[str, Any] = {
        "schema": "pottery-lof/result/v1",
        "batch_name": batch_name,
        "generated_at": utc_now_iso(),
        "feature_file": {
            "path": str(features_path),
            "sha256": feature_sha,
            "data_rows": table_data_rows,
        },
        "params_file": {"path": str(params_path) if params_path is not None else None, "sha256": params_sha},
        "snapshot_id": snap_id,
        "config_fingerprint": fp,
        "config_name": clean_params.get("config_name"),
        "grouping_description": grouping_description(clean_params),
        "params": clean_params,
        "matrix_columns": [
            {"name": c["name"], "kind": c["kind"], "matrix_index": idx}
            for idx, c in enumerate(bundle.columns)
        ],
        "transforms": bundle.transform_records,
        "counts": {
            "table_data_rows": table_data_rows,
            "accepted": len(bundle.row_ids),
            "processed": len(evidence),
            "computed_lof": len(evidence),
            "skipped": len(skipped),
            "input_skipped": len(table.skipped),
            "compute_isolated": len(compute_anomalies),
            "warnings": len(warnings),
            "groups": len(group_baselines),
            "sparse_groups": sparse_groups,
            "candidates": len(candidates),
            "mixed_candidates": sum(
                1 for c in candidates if (c.get("classification") or {}).get("verdict") == "different_type_mixed"
            ),
            "rare_candidates": sum(
                1 for c in candidates if (c.get("classification") or {}).get("verdict") == "same_group_rare"
            ),
        },
        "group_baselines": group_baselines,
        "candidates": candidates,
        "evidence": evidence,
        "skipped": skipped,
        "warnings": warnings,
        "review": None,
        "artifacts": {},
    }

    # Merge persisted human review annotations and flag config drift.
    annotations_doc = store.load_annotations(batch_name)
    review_state = annotate_review_state(result, annotations_doc, fp)
    result["review"] = {
        "annotations": review_state["annotations"],
        "stale_annotations": review_state["stale_annotations"],
        "current_config_fingerprint": fp,
        "current_snapshot_id": snap_id,
    }

    paths = None
    if persist:
        matrix_csv = render_feature_matrix_csv(bundle)
        snapshot_doc = {
            "snapshot_id": snap_id,
            "config_fingerprint": fp,
            "created_at": result["generated_at"],
            "feature_file": result["feature_file"],
            "params_file": result["params_file"],
            "params": clean_params,
            "grouping_description": result["grouping_description"],
        }
        result["snapshot"] = snapshot_doc
        paths = store.save_run(result, feature_matrix_csv=matrix_csv)
        result["artifacts"] = paths
        # Re-save result once so the artifact paths are embedded.
        from .util import dump_json

        dump_json(paths["result_json"], result)

    return PipelineOutput(result=json_safe(result), paths=paths, store=store)


def _count_data_rows(features_path: str | Path) -> int:
    import csv

    with Path(features_path).open("r", encoding="utf-8-sig", newline="") as fh:
        return max(0, sum(1 for _ in csv.DictReader(fh)))
