"""End-to-end pipeline, deterministic result layout and run comparison."""

from __future__ import annotations

import hashlib
import re
import shutil
import tempfile
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path
from typing import Any, Sequence

import numpy as np

from .analysis import (
    adjusted_rand_index,
    build_component_rankings,
    coefficient_confidences,
    cross_compare,
    group_morphology_summary,
)
from .clustering import ClusterSolution, ClusteringConfig, cluster_coefficients
from .errors import InvalidRankSequenceError, PotteryError
from .io_utils import (
    atomic_replace_directory,
    canonical_json,
    ensure_dir,
    read_csv_rows,
    read_json,
    sha256_file,
    write_csv,
    write_json,
    write_matrix_csv,
)
from .joint_matrix import JointMatrix, JointMatrixConfig, build_joint_matrix
from .nmf import NMFConfig, NMFResult, solve_rank_sequence
from .preprocessing import PreprocessConfig, PreprocessedData, preprocess_measurements


@dataclass(frozen=True)
class PipelineConfig:
    rank_sequence: tuple[int, ...] = (2, 3, 4, 5, 6)
    selected_rank: int | None = None
    k_min: int = 2
    k_max: int = 6
    selected_k: int | None = None
    min_cluster_fraction: float = 0.05
    confidence_threshold: float = 0.50
    component_top_n: int = 6
    group_top_n: int = 3
    nmf: NMFConfig = field(default_factory=NMFConfig)
    joint: JointMatrixConfig = field(default_factory=JointMatrixConfig)
    preprocessing: PreprocessConfig = field(default_factory=PreprocessConfig)
    run_id: str | None = None
    compare_to: str | None = None
    auto_compare_previous: bool = True


@dataclass
class _RunState:
    run_id: str
    rank_sequence: list[int]
    selected_rank: int
    selected_k: int
    rank_curve: dict[str, dict[str, Any]]
    candidate_k_curve: dict[str, dict[str, Any]]
    cluster_membership: dict[str, str]
    metrics: dict[str, Any]
    component_rankings: dict[str, Any]
    review_ids: list[str]
    input_fingerprint: str


def _load_known_groups(
    input_dir: Path,
    artifact_ids: Sequence[str],
) -> tuple[list[str] | None, dict[str, Any]]:
    labels_path = input_dir / "labels.csv"
    if not labels_path.exists():
        return None, {"status": "labels_file_not_found", "path": str(labels_path)}
    fieldnames, rows = read_csv_rows(labels_path)
    if "artifact_id" not in fieldnames or "true_group" not in fieldnames:
        return None, {
            "status": "labels_file_missing_columns",
            "required": ["artifact_id", "true_group"],
            "found": fieldnames,
        }
    by_id = {
        str(row.get("artifact_id", "")).strip(): str(row.get("true_group", "")).strip()
        for row in rows
    }
    missing = [artifact_id for artifact_id in artifact_ids if artifact_id not in by_id]
    if missing:
        return None, {
            "status": "labels_file_incomplete",
            "missing_artifact_ids": missing[:30],
            "missing_count": len(missing),
        }
    groups = [by_id[artifact_id] for artifact_id in artifact_ids]
    return groups, {
        "status": "loaded",
        "artifact_count": len(groups),
        "group_values": sorted(set(groups)),
        "path": str(labels_path),
    }


def _input_fingerprint(input_dir: Path) -> tuple[str, dict[str, Any]]:
    files = ["measurements.csv", "cooccurrence.csv", "labels.csv"]
    entries: dict[str, Any] = {}
    for name in files:
        path = input_dir / name
        if path.exists():
            entries[name] = {
                "sha256": sha256_file(path),
                "size_bytes": path.stat().st_size,
            }
        else:
            entries[name] = {"sha256": None, "size_bytes": None}
    digest = hashlib.sha256(canonical_json(entries).encode("utf-8")).hexdigest()
    return digest, entries


def _validate_rank_selection(
    results: Sequence[NMFResult],
    requested_rank: int | None,
) -> tuple[NMFResult, dict[str, Any]]:
    ordered = sorted(results, key=lambda result: result.rank)
    if requested_rank is not None:
        result = next(
            (item for item in ordered if item.rank == requested_rank), None
        )
        if result is None:
            raise InvalidRankSequenceError(
                "selected_rank is not present in the requested rank sequence",
                details={
                    "selected_rank": requested_rank,
                    "rank_sequence": [item.rank for item in ordered],
                },
            )
        return result, {
            "method": "explicit_selection",
            "selected_rank": result.rank,
            "rule": "selected_rank was supplied by the operator",
            "rank_curve": [
                {
                    "rank": item.rank,
                    "relative_reconstruction_error": item.relative_error,
                }
                for item in ordered
            ],
        }
    if len(ordered) == 1:
        only = ordered[0]
        return only, {
            "method": "single_rank_sequence",
            "selected_rank": only.rank,
            "rule": "the requested sequence contains only one rank",
        }

    ranks = np.asarray([item.rank for item in ordered], dtype=float)
    errors = np.asarray([item.relative_error for item in ordered], dtype=float)
    curve_errors = (
        np.log(errors)
        if np.all(errors > 0.0) and np.all(np.isfinite(errors))
        else errors
    )
    x = (ranks - ranks[0]) / max(ranks[-1] - ranks[0], 1.0)
    y = (curve_errors - curve_errors.min()) / max(
        curve_errors.max() - curve_errors.min(), 1.0e-15
    )
    chord = y[0] + (y[-1] - y[0]) * x
    distances = chord - y
    knee_index = int(np.argmax(distances))
    if 0 < knee_index < len(ordered) - 1 and distances[knee_index] >= 0.01:
        selected = ordered[knee_index]
        method = "normalized_log_error_rank_knee"
        rule = (
            "maximum vertical distance below the chord connecting the first and "
            "last rank points on the normalized log relative-error curve; "
            "minimum distance threshold 0.01"
        )
    else:
        minimum = float(errors.min())
        tolerance = minimum * 0.02
        eligible = [
            item for item in ordered if item.relative_error <= minimum + tolerance
        ]
        selected = min(eligible, key=lambda item: item.rank)
        method = "lowest_error_plateau"
        rule = (
            "knee was inconclusive; choose the smallest rank within 2% of the "
            "minimum relative reconstruction error"
        )
    return selected, {
        "method": method,
        "selected_rank": selected.rank,
        "selected_relative_reconstruction_error": selected.relative_error,
        "knee_distance": float(distances[knee_index]),
        "rule": rule,
        "rank_curve": [
            {
                "rank": item.rank,
                "relative_reconstruction_error": item.relative_error,
            }
            for item in ordered
        ],
    }


def _config_payload(config: PipelineConfig) -> dict[str, Any]:
    return {
        "rank_sequence": list(config.rank_sequence),
        "selected_rank": config.selected_rank,
        "k_min": config.k_min,
        "k_max": config.k_max,
        "selected_k": config.selected_k,
        "min_cluster_fraction": config.min_cluster_fraction,
        "confidence_threshold": config.confidence_threshold,
        "component_top_n": config.component_top_n,
        "group_top_n": config.group_top_n,
        "nmf": asdict(config.nmf),
        "joint": asdict(config.joint),
        "preprocessing": {
            "features": list(config.preprocessing.features),
            "physical_ranges": {
                key: list(value)
                for key, value in config.preprocessing.physical_ranges.items()
            },
            "relative_deviation_threshold": config.preprocessing.relative_deviation_threshold,
            "robust_z_threshold": config.preprocessing.robust_z_threshold,
            "mad_normalization": config.preprocessing.mad_normalization,
            "minimum_group_size_for_mad": config.preprocessing.minimum_group_size_for_mad,
        },
    }


def _write_preprocessing(
    directory: Path,
    preprocessed: PreprocessedData,
    joint: JointMatrix,
    artifact_ids: Sequence[str],
) -> None:
    ensure_dir(directory)
    quality_fields = [
        "artifact_id",
        "layer",
        "manual_type",
        "feature",
        "status",
        "raw_value",
        "used_value",
        "is_missing",
        "is_imputed",
        "is_suspected_anomaly",
        "anomaly_reasons",
        "physical_min",
        "physical_max",
        "relative_deviation_threshold",
        "robust_z_threshold",
        "group_median",
        "imputation_basis",
        "imputation_sample_count",
        "imputation_median",
        "matrix_adjustment",
    ]
    write_csv(directory / "preprocessing_quality.csv", quality_fields, preprocessed.quality_rows)
    write_csv(
        directory / "artifact_quality.csv",
        [
            "artifact_id",
            "layer",
            "manual_type",
            "missing_feature_count",
            "imputed_feature_count",
            "suspected_anomaly_count",
            "missing_features",
            "imputed_features",
            "anomaly_features",
            "anomaly_reasons",
            "quality_status",
        ],
        preprocessed.artifact_quality_rows,
    )
    write_matrix_csv(
        directory / "feature_matrix.csv",
        preprocessed.aligned_matrix,
        artifact_ids,
        list(preprocessed.quality_thresholds["physical_ranges_mm"].keys()),
        "artifact_id",
    )
    write_matrix_csv(
        directory / "cooccurrence_aligned.csv",
        preprocessed.cooccurrence_matrix,
        artifact_ids,
        preprocessed.cooccurrence_columns,
        "artifact_id",
    )
    write_matrix_csv(
        directory / "joint_matrix.csv",
        joint.matrix,
        artifact_ids,
        joint.column_names,
        "artifact_id",
    )
    write_csv(
        directory / "joint_column_weights.csv",
        [
            "column",
            "source",
            "feature",
            "raw_column_scale",
            "block_weight",
            "feature_weight",
            "effective_weight",
        ],
        joint.column_metadata,
    )
    write_json(directory / "quality_thresholds.json", preprocessed.quality_thresholds)
    write_json(
        directory / "cooccurrence_alignment.json",
        preprocessed.cooccurrence_alignment,
    )


def _component_ids(rank: int) -> list[str]:
    return [f"CMP{index + 1:02d}" for index in range(rank)]


def _write_one_rank(
    directory: Path,
    result: NMFResult,
    artifact_ids: Sequence[str],
    joint_column_names: Sequence[str],
) -> None:
    ensure_dir(directory)
    write_csv(
        directory / "iterations.csv",
        [
            "iteration",
            "reconstruction_error",
            "relative_reconstruction_error",
            "denominator_clips",
            "protection_triggered",
        ],
        result.iterations,
    )
    component_ids = _component_ids(result.rank)
    write_matrix_csv(
        directory / "basis_matrix.csv",
        result.basis_full,
        component_ids,
        joint_column_names,
        "component_id",
    )
    write_matrix_csv(
        directory / "basis_effective_matrix.csv",
        result.basis,
        component_ids,
        result.retained_feature_names,
        "component_id",
    )
    write_matrix_csv(
        directory / "coefficient_matrix.csv",
        result.coefficients,
        artifact_ids,
        component_ids,
        "artifact_id",
    )
    write_matrix_csv(
        directory / "initial_coefficient_matrix.csv",
        result.initial_coefficients,
        artifact_ids,
        component_ids,
        "artifact_id",
    )
    write_matrix_csv(
        directory / "initial_basis_effective_matrix.csv",
        result.initial_basis,
        component_ids,
        result.retained_feature_names,
        "component_id",
    )
    write_json(
        directory / "rank_metadata.json",
        {
            "rank": result.rank,
            "status": result.status,
            "converged": result.converged,
            "iterations_run": len(result.iterations) - 1,
            "input_shape": list(result.input_shape),
            "effective_input_shape": list(result.effective_input_shape),
            "input_frobenius_norm": result.input_frobenius_norm,
            "final_reconstruction_error": result.reconstruction_error,
            "final_relative_reconstruction_error": result.relative_error,
            "retained_column_indices": result.retained_column_indices,
            "retained_feature_names": result.retained_feature_names,
            "dropped_all_zero_column_indices": result.dropped_column_indices,
            "dropped_all_zero_column_names": result.dropped_feature_names,
            "denominator_clip_total": result.denominator_clip_total,
            "protection_events": result.protection_events,
            "algorithm": result.config,
            "initial_factor_files": [
                "initial_coefficient_matrix.csv",
                "initial_basis_effective_matrix.csv",
            ],
        },
    )


def _write_component_outputs(
    run_dir: Path,
    basis: np.ndarray,
    feature_names: Sequence[str],
    rankings: dict[str, Any],
    top_n: int,
) -> None:
    component_dir = ensure_dir(run_dir / "components")
    loading_rows: list[dict[str, Any]] = []
    matrix = np.asarray(basis, dtype=float)
    for component_index, component in enumerate(rankings["components"]):
        row = matrix[component_index]
        absolute = np.abs(row)
        total = float(np.sum(absolute))
        shares = absolute / total if total > 0 else np.zeros_like(absolute)
        order = sorted(
            range(len(feature_names)),
            key=lambda index: (-float(absolute[index]), index),
        )
        for rank_index, feature_index in enumerate(order, start=1):
            feature_name = str(feature_names[feature_index])
            loading_rows.append(
                {
                    "component_id": component["component"],
                    "rank": rank_index,
                    "feature": feature_name,
                    "source": (
                        "morphology"
                        if feature_name.startswith("shape_")
                        else "cooccurrence"
                        if feature_name.startswith("strata_")
                        else "unknown"
                    ),
                    "loading": float(row[feature_index]),
                    "absolute_loading": float(absolute[feature_index]),
                    "absolute_share": float(shares[feature_index]),
                    "reported_in_top_n": rank_index <= top_n,
                }
            )
    write_csv(
        component_dir / "component_feature_loadings.csv",
        [
            "component_id",
            "rank",
            "feature",
            "source",
            "loading",
            "absolute_loading",
            "absolute_share",
            "reported_in_top_n",
        ],
        loading_rows,
    )
    write_csv(
        component_dir / "component_concentration.csv",
        [
            "component_id",
            "loading_sum_absolute",
            "herfindahl_hirschman_index",
            "normalized_hhi",
            "entropy",
            "normalized_entropy",
            "effective_feature_count",
            "top1_absolute_share",
            "top3_absolute_share",
            "label",
            "top_morphology_feature",
            "top_morphology_loading",
        ],
        [
            {
                "component_id": component["component"],
                **component["concentration"],
                "top_morphology_feature": (
                    component["top_morphology_features"][0]["feature"]
                    if component["top_morphology_features"]
                    else ""
                ),
                "top_morphology_loading": (
                    component["top_morphology_features"][0]["loading"]
                    if component["top_morphology_features"]
                    else ""
                ),
            }
            for component in rankings["components"]
        ],
    )
    write_json(component_dir / "component_feature_rankings.json", rankings)
    shutil.copyfile(
        component_dir / "component_feature_loadings.csv",
        run_dir / "component_feature_loadings.csv",
    )


def _write_nmf_outputs(
    run_dir: Path,
    results: Sequence[NMFResult],
    selected: NMFResult,
    artifact_ids: Sequence[str],
    joint: JointMatrix,
    selection: dict[str, Any],
) -> None:
    nmf_dir = ensure_dir(run_dir / "nmf")
    rank_curve_rows: list[dict[str, Any]] = []
    all_protection_events: list[dict[str, Any]] = []
    for result in results:
        rank_dir = nmf_dir / f"rank_{result.rank:03d}"
        _write_one_rank(rank_dir, result, artifact_ids, joint.column_names)
        events = [{**event, "artifact": "nmf"} for event in result.protection_events]
        all_protection_events.extend(events)
        rank_curve_rows.append(
            {
                "rank": result.rank,
                "sample_count": result.input_shape[0],
                "feature_count": result.input_shape[1],
                "effective_feature_count": result.effective_input_shape[1],
                "dropped_all_zero_column_count": len(result.dropped_column_indices),
                "iterations_run": len(result.iterations) - 1,
                "converged": result.converged,
                "status": result.status,
                "final_reconstruction_error": result.reconstruction_error,
                "final_relative_reconstruction_error": result.relative_error,
                "denominator_clip_total": result.denominator_clip_total,
                "protection_event_count": len(result.protection_events),
            }
        )
    rank_curve_rows.sort(key=lambda row: int(row["rank"]))
    write_csv(
        nmf_dir / "rank_curve.csv",
        [
            "rank",
            "sample_count",
            "feature_count",
            "effective_feature_count",
            "dropped_all_zero_column_count",
            "iterations_run",
            "converged",
            "status",
            "final_reconstruction_error",
            "final_relative_reconstruction_error",
            "denominator_clip_total",
            "protection_event_count",
        ],
        rank_curve_rows,
    )
    write_csv(
        nmf_dir / "stability_events.csv",
        [
            "rank",
            "iteration",
            "factor",
            "reason",
            "action",
            "rolled_back_to_iteration",
            "artifact",
        ],
        all_protection_events,
    )
    write_json(nmf_dir / "rank_selection.json", selection)

    selected_dir = ensure_dir(run_dir / "selected")
    shutil.copyfile(
        nmf_dir / f"rank_{selected.rank:03d}" / "basis_matrix.csv",
        selected_dir / "basis_matrix.csv",
    )
    shutil.copyfile(
        nmf_dir / f"rank_{selected.rank:03d}" / "coefficient_matrix.csv",
        selected_dir / "coefficient_matrix.csv",
    )
    shutil.copyfile(
        nmf_dir / f"rank_{selected.rank:03d}" / "iterations.csv",
        selected_dir / "iterations.csv",
    )
    shutil.copyfile(
        nmf_dir / f"rank_{selected.rank:03d}" / "initial_coefficient_matrix.csv",
        selected_dir / "initial_coefficient_matrix.csv",
    )
    shutil.copyfile(
        nmf_dir / f"rank_{selected.rank:03d}" / "initial_basis_effective_matrix.csv",
        selected_dir / "initial_basis_effective_matrix.csv",
    )
    shutil.copyfile(
        nmf_dir / f"rank_{selected.rank:03d}" / "rank_metadata.json",
        selected_dir / "rank_metadata.json",
    )
    shutil.copyfile(
        run_dir / "nmf" / "rank_curve.csv",
        run_dir / "rank_curve.csv",
    )
    shutil.copyfile(selected_dir / "basis_matrix.csv", run_dir / "basis_matrix.csv")
    shutil.copyfile(
        selected_dir / "coefficient_matrix.csv",
        run_dir / "coefficient_matrix.csv",
    )


def _write_confusion(
    path: Path,
    table: dict[str, Any],
    row_name: str,
) -> None:
    rows = table["row_labels"]
    columns = table["column_labels"]
    output_rows = []
    counts = np.asarray(table["counts"], dtype=int)
    for row_index, row_label in enumerate(rows):
        output_rows.append(
            {
                row_name: row_label,
                **{
                    column: int(counts[row_index, column_index])
                    for column_index, column in enumerate(columns)
                },
                "row_total": int(np.sum(counts[row_index])),
            }
        )
    write_csv(path, [row_name, *columns, "row_total"], output_rows)


def _write_clustering(
    run_dir: Path,
    solution: ClusterSolution,
    groups: list[dict[str, Any]],
    discrimination: list[dict[str, Any]],
    artifact_ids: Sequence[str],
    manual_types: Sequence[str],
    layers: Sequence[str],
    coefficients: np.ndarray,
    known_groups: Sequence[str] | None,
    morphology_features: Sequence[str],
) -> list[str]:
    cluster_dir = ensure_dir(run_dir / "clustering")
    selected_k = solution.k
    minimum_cluster_size = int(
        solution.config.get("minimum_cluster_size_for_auto_selection", 2)
    )
    write_csv(
        cluster_dir / "candidate_k_curve.csv",
        [
            "k",
            "inertia",
            "silhouette",
            "n_singletons",
            "cluster_sizes",
            "minimum_cluster_size",
            "eligible_for_auto_selection",
            "selected",
        ],
        [
            {
                "k": candidate.k,
                "inertia": candidate.inertia,
                "silhouette": candidate.silhouette,
                "n_singletons": candidate.n_singletons,
                "cluster_sizes": candidate.cluster_sizes,
                "minimum_cluster_size": minimum_cluster_size,
                "eligible_for_auto_selection": (
                    candidate.k == 1
                    or (
                        candidate.n_singletons == 0
                        and min(candidate.cluster_sizes) >= minimum_cluster_size
                    )
                ),
                "selected": candidate.k == selected_k,
            }
            for candidate in solution.candidates
        ],
    )
    write_json(cluster_dir / "cluster_selection.json", solution.selected_reason)
    cluster_ids = [str(cluster_id) for cluster_id in solution.cluster_ids]
    clusters = [cluster_ids[int(label)] for label in solution.labels]
    confidence, dominant = coefficient_confidences(coefficients)
    group_rows: list[dict[str, Any]] = []
    for group in groups:
        group_rows.append(
            {
                "cluster_id": group["cluster_id"],
                "artifact_count": group["artifact_count"],
                "artifact_ids": group["artifact_ids"],
                "top_distinguishing_features": group["top_distinguishing_features"],
                **{
                    f"mean_{feature}": group["feature_means"][feature]
                    for feature in morphology_features
                },
            }
        )
    write_csv(
        cluster_dir / "group_means.csv",
        [
            "cluster_id",
            "artifact_count",
            "artifact_ids",
            "top_distinguishing_features",
            *[f"mean_{feature}" for feature in morphology_features],
        ],
        group_rows,
    )
    membership_rows: list[dict[str, Any]] = []
    known_by_id = (
        {
            artifact_id: known_groups[index]
            for index, artifact_id in enumerate(artifact_ids)
        }
        if known_groups is not None
        else {}
    )
    for index, artifact_id in enumerate(artifact_ids):
        membership_rows.append(
            {
                "artifact_id": artifact_id,
                "cluster_id": clusters[index],
                "manual_type": manual_types[index],
                "layer": layers[index],
                "known_group": known_by_id.get(artifact_id, ""),
                "coefficient_confidence": float(confidence[index]),
                "dominant_component": f"CMP{int(dominant[index]) + 1:02d}",
            }
        )
    write_csv(
        cluster_dir / "group_members.csv",
        [
            "artifact_id",
            "cluster_id",
            "manual_type",
            "layer",
            "known_group",
            "coefficient_confidence",
            "dominant_component",
        ],
        membership_rows,
    )
    write_csv(
        cluster_dir / "feature_discrimination.csv",
        [
            "rank",
            "feature",
            "f_statistic",
            "p_value",
            "eta_squared",
            "global_mean",
            "global_std",
        ],
        discrimination,
    )
    write_json(
        cluster_dir / "group_summary.json",
        {
            "selected_k": selected_k,
            "selection_reason": solution.selected_reason,
            "groups": groups,
            "discriminating_features": discrimination,
        },
    )
    shutil.copyfile(
        cluster_dir / "group_members.csv",
        run_dir / "cluster_assignments.csv",
    )
    return clusters


def _write_comparison(
    run_dir: Path,
    comparison,
    known_label_status: dict[str, Any],
) -> None:
    comparison_dir = ensure_dir(run_dir / "comparison")
    _write_confusion(
        comparison_dir / "confusion_cluster_manual.csv",
        comparison.confusion_cluster_manual,
        "cluster_id",
    )
    _write_confusion(
        comparison_dir / "confusion_cluster_layer.csv",
        comparison.confusion_cluster_layer,
        "cluster_id",
    )
    _write_confusion(
        comparison_dir / "confusion_manual_layer.csv",
        comparison.confusion_manual_layer,
        "manual_type",
    )
    if comparison.confusion_cluster_known_group is not None:
        _write_confusion(
            comparison_dir / "confusion_cluster_known_group.csv",
            comparison.confusion_cluster_known_group,
            "cluster_id",
        )
    metrics_payload = {
        "metrics": comparison.metrics,
        "review_summary": comparison.review_summary,
        "known_label_status": known_label_status,
        "cluster_to_manual_type": comparison.cluster_to_manual_type,
        "cluster_to_layer": comparison.cluster_to_layer,
    }
    write_json(comparison_dir / "consistency_metrics.json", metrics_payload)
    review_rows = [
        {
            **row,
            "conflict_sources": row["conflict_sources"],
        }
        for row in comparison.review_rows
    ]
    write_csv(
        comparison_dir / "review_list.csv",
        [
            "artifact_id",
            "cluster_id",
            "cluster_majority_manual_type",
            "manual_type",
            "cluster_majority_layer",
            "layer",
            "coefficient_confidence",
            "confidence_threshold",
            "dominant_component",
            "conflict_sources",
            "manual_type_mismatch",
            "layer_mismatch",
            "low_coefficient_confidence",
            "known_group",
        ],
        review_rows,
    )
    write_json(comparison_dir / "review_summary.json", comparison.review_summary)
    shutil.copyfile(comparison_dir / "review_list.csv", run_dir / "review_list.csv")


def _markdown_report(
    run_id: str,
    rank_results: Sequence[NMFResult],
    selected: NMFResult,
    rank_selection: dict[str, Any],
    solution: ClusterSolution,
    component_rankings: dict[str, Any],
    metrics: dict[str, Any],
    review_summary: dict[str, Any],
    preprocessed: PreprocessedData,
) -> str:
    lines = [
        f"# 陶器 NMF 分析报告 `{run_id}`",
        "",
        "## 数据质量",
        f"- 器物数：{len(preprocessed.artifact_ids)}",
        f"- 插补单元数：{int(np.sum(preprocessed.imputed_mask))}",
        f"- 疑似异常读数数：{int(np.sum(preprocessed.anomaly_mask))}",
        "- 缺失按同层同器类的中位数插补；异常读数保留原值并逐项记录。",
        "",
        "## 秩与 NMF",
        "| 秩 | 迭代轮次 | 最终相对误差 | 状态 | 保护事件 |",
        "|---:|---:|---:|---|---:|",
    ]
    for result in sorted(rank_results, key=lambda item: item.rank):
        lines.append(
            f"| {result.rank} | {len(result.iterations) - 1} | "
            f"{result.relative_error:.8g} | {result.status} | "
            f"{len(result.protection_events)} |"
        )
    lines.extend(
        [
            "",
            f"选定秩：{selected.rank}（{rank_selection.get('method')}）。",
            "",
            "## 分组",
            f"选定簇数：{solution.k}",
            f"判断依据：{solution.selected_reason.get('selection_rule')}",
            "",
            "基分量主要载荷：",
        ]
    )
    for component in component_rankings["components"]:
        top = ", ".join(
            f"{item['feature']}={item['loading']:.6g}"
            for item in component["top_features"][:3]
        )
        concentration = component["concentration"]
        lines.append(
            f"- {component['component']}: {top}；"
            f"{concentration['label']}，归一化 HHI={concentration['normalized_hhi']:.4f}"
        )
    lines.extend(
        [
            "",
            "## 一致性",
            f"- 分组-人工类型 ARI："
            f"{metrics['cluster_vs_manual_type']['adjusted_rand_index']:.6g}",
            f"- 分组-层位 ARI："
            f"{metrics['cluster_vs_layer']['adjusted_rand_index']:.6g}",
        ]
    )
    if "cluster_vs_known_group" in metrics:
        lines.append(
            f"- 分组-生成器真实类型 ARI："
            f"{metrics['cluster_vs_known_group']['adjusted_rand_index']:.6g}"
        )
    lines.extend(
        [
            "",
            "## 人工复核",
            f"- 复核清单数量：{review_summary['review_count']}",
            f"- 规则：{review_summary['review_rule']}",
            f"- 器物：{', '.join(review_summary['review_artifact_ids']) or '无'}",
            "",
        ]
    )
    return "\n".join(lines)


def _snapshot_state(run_dir: Path) -> _RunState | None:
    manifest_path = run_dir / "run_manifest.json"
    if not manifest_path.exists():
        return None
    manifest = read_json(manifest_path)
    rank_curve: dict[str, dict[str, Any]] = {}
    curve_path = run_dir / "nmf" / "rank_curve.csv"
    if curve_path.exists():
        _, rows = read_csv_rows(curve_path)
        for row in rows:
            rank_curve[str(row["rank"])] = row
    candidate_curve: dict[str, dict[str, Any]] = {}
    candidate_path = run_dir / "clustering" / "candidate_k_curve.csv"
    if candidate_path.exists():
        _, rows = read_csv_rows(candidate_path)
        for row in rows:
            candidate_curve[str(row["k"])] = row
    membership: dict[str, str] = {}
    members_path = run_dir / "clustering" / "group_members.csv"
    if members_path.exists():
        _, rows = read_csv_rows(members_path)
        for row in rows:
            membership[str(row["artifact_id"])] = str(row["cluster_id"])
    metrics: dict[str, Any] = {}
    metrics_path = run_dir / "comparison" / "consistency_metrics.json"
    if metrics_path.exists():
        payload = read_json(metrics_path)
        metrics = payload.get("metrics", {})
    component_rankings: dict[str, Any] = {}
    component_path = run_dir / "component_feature_rankings.json"
    if component_path.exists():
        component_rankings = read_json(component_path)
    review_ids: list[str] = []
    review_path = run_dir / "comparison" / "review_list.csv"
    if review_path.exists():
        _, rows = read_csv_rows(review_path)
        review_ids = [str(row["artifact_id"]) for row in rows]
    return _RunState(
        run_id=str(manifest.get("run_id", run_dir.name)),
        rank_sequence=[int(value) for value in manifest.get("rank_sequence", [])],
        selected_rank=int(manifest.get("selected_rank", 0)),
        selected_k=int(manifest.get("selected_k", 0)),
        rank_curve=rank_curve,
        candidate_k_curve=candidate_curve,
        cluster_membership=membership,
        metrics=metrics,
        component_rankings=component_rankings,
        review_ids=review_ids,
        input_fingerprint=str(manifest.get("input_fingerprint", "")),
    )


def compare_run_states(
    baseline: _RunState,
    current: _RunState,
) -> dict[str, Any]:
    rank_common = sorted(
        set(baseline.rank_curve) & set(current.rank_curve),
        key=lambda value: int(value),
    )
    error_deltas: dict[str, dict[str, Any]] = {}
    for rank in rank_common:
        try:
            before = float(baseline.rank_curve[rank]["final_relative_reconstruction_error"])
            after = float(current.rank_curve[rank]["final_relative_reconstruction_error"])
        except (KeyError, TypeError, ValueError):
            continue
        error_deltas[rank] = {
            "baseline": before,
            "current": after,
            "delta": after - before,
        }

    artifact_ids = sorted(
        set(baseline.cluster_membership) | set(current.cluster_membership)
    )
    before_labels = [
        baseline.cluster_membership.get(artifact_id, "__missing__")
        for artifact_id in artifact_ids
    ]
    after_labels = [
        current.cluster_membership.get(artifact_id, "__missing__")
        for artifact_id in artifact_ids
    ]
    changed = [
        artifact_id
        for artifact_id, before, after in zip(artifact_ids, before_labels, after_labels)
        if before != after
    ]
    ari_between_runs = (
        adjusted_rand_index(before_labels, after_labels)
        if artifact_ids
        else 1.0
    )

    before_comp = {
        component["component"]: [
            item["feature"] for item in component["top_morphology_features"]
        ]
        for component in baseline.component_rankings.get("components", [])
    }
    after_comp = {
        component["component"]: [
            item["feature"] for item in component["top_morphology_features"]
        ]
        for component in current.component_rankings.get("components", [])
    }
    component_changes = {
        component: {"baseline": before_comp.get(component), "current": after_comp.get(component)}
        for component in sorted(set(before_comp) | set(after_comp))
        if before_comp.get(component) != after_comp.get(component)
    }
    before_reviews = set(baseline.review_ids)
    after_reviews = set(current.review_ids)
    return {
        "baseline_run_id": baseline.run_id,
        "current_run_id": current.run_id,
        "input_fingerprint_changed": (
            baseline.input_fingerprint != current.input_fingerprint
        ),
        "rank_sequence": {
            "baseline": baseline.rank_sequence,
            "current": current.rank_sequence,
            "changed": baseline.rank_sequence != current.rank_sequence,
        },
        "selected_rank": {
            "baseline": baseline.selected_rank,
            "current": current.selected_rank,
            "changed": baseline.selected_rank != current.selected_rank,
        },
        "rank_error_deltas": error_deltas,
        "selected_k": {
            "baseline": baseline.selected_k,
            "current": current.selected_k,
            "changed": baseline.selected_k != current.selected_k,
        },
        "cluster_assignment": {
            "changed_artifact_count": len(changed),
            "changed_artifact_ids": changed,
            "adjusted_rand_index_between_runs": ari_between_runs,
        },
        "consistency_metric_changes": {
            "cluster_vs_manual_type_ari_baseline": (
                baseline.metrics.get("cluster_vs_manual_type", {}).get("adjusted_rand_index")
            ),
            "cluster_vs_manual_type_ari_current": (
                current.metrics.get("cluster_vs_manual_type", {}).get("adjusted_rand_index")
            ),
            "cluster_vs_known_group_ari_baseline": (
                baseline.metrics.get("cluster_vs_known_group", {}).get("adjusted_rand_index")
            ),
            "cluster_vs_known_group_ari_current": (
                current.metrics.get("cluster_vs_known_group", {}).get("adjusted_rand_index")
            ),
        },
        "top_component_feature_changes": component_changes,
        "review_list": {
            "added_artifact_ids": sorted(after_reviews - before_reviews),
            "removed_artifact_ids": sorted(before_reviews - after_reviews),
            "unchanged_artifact_ids": sorted(before_reviews & after_reviews),
        },
    }


def compare_runs(results_dir: str | Path, run_a: str, run_b: str) -> dict[str, Any]:
    root = Path(results_dir)
    baseline = _snapshot_state(root / "runs" / run_a)
    current = _snapshot_state(root / "runs" / run_b)
    if baseline is None:
        raise PotteryError(
            f"run not found: {run_a}",
            code="RUN_NOT_FOUND",
            details={"run_id": run_a},
        )
    if current is None:
        raise PotteryError(
            f"run not found: {run_b}",
            code="RUN_NOT_FOUND",
            details={"run_id": run_b},
        )
    comparison = compare_run_states(baseline, current)
    comparison_dir = ensure_dir(root / "comparisons")
    write_json(
        comparison_dir / f"{run_a}__vs__{run_b}.json",
        comparison,
    )
    return comparison


def run_pipeline(
    input_dir: str | Path,
    results_dir: str | Path,
    config: PipelineConfig | None = None,
) -> dict[str, Any]:
    """Run the complete analysis and persist a deterministic run directory."""

    cfg = config or PipelineConfig()
    source_dir = Path(input_dir)
    root = ensure_dir(results_dir)
    measurements_path = source_dir / "measurements.csv"
    cooccurrence_path = source_dir / "cooccurrence.csv"
    if not measurements_path.exists():
        raise PotteryError(
            f"measurements.csv not found in {source_dir}",
            code="INPUT_FILE_NOT_FOUND",
            details={"path": str(measurements_path)},
        )
    if not cooccurrence_path.exists():
        raise PotteryError(
            f"cooccurrence.csv not found in {source_dir}",
            code="INPUT_FILE_NOT_FOUND",
            details={"path": str(cooccurrence_path)},
        )
    input_fingerprint, input_files = _input_fingerprint(source_dir)
    config_payload = _config_payload(cfg)
    config_hash = hashlib.sha256(
        canonical_json(config_payload).encode("utf-8")
    ).hexdigest()
    run_id = (
        str(cfg.run_id)
        if cfg.run_id is not None
        else f"run-{input_fingerprint[:10]}-{config_hash[:6]}"
    )
    if not re.fullmatch(r"[A-Za-z0-9._-]+", run_id):
        raise PotteryError(
            "run_id must contain only letters, digits, dots, underscores or hyphens",
            code="INVALID_RUN_ID",
            details={"run_id": run_id},
        )
    runs_dir = ensure_dir(root / "runs")
    final_dir = runs_dir / run_id
    staging_path = Path(
        tempfile.mkdtemp(prefix=f".staging-{run_id}-", dir=str(runs_dir))
    )

    try:
        preprocessed = preprocess_measurements(
            measurements_path,
            cooccurrence_path,
            config=cfg.preprocessing,
        )
        known_groups, known_label_status = _load_known_groups(
            source_dir, preprocessed.artifact_ids
        )
        joint = build_joint_matrix(
            preprocessed.aligned_matrix,
            preprocessed.cooccurrence_matrix,
            cfg.preprocessing.features,
            preprocessed.cooccurrence_columns,
            config=cfg.joint,
        )
        rank_results = solve_rank_sequence(
            joint.matrix,
            cfg.rank_sequence,
            config=cfg.nmf,
            feature_names=joint.column_names,
        )
        selected_rank, rank_selection = _validate_rank_selection(
            rank_results, cfg.selected_rank
        )
        clustering_config = ClusteringConfig(
            k_min=cfg.k_min,
            k_max=cfg.k_max,
            selected_k=cfg.selected_k,
            random_state=cfg.nmf.random_state,
            min_cluster_fraction=cfg.min_cluster_fraction,
        )
        solution = cluster_coefficients(
            selected_rank.coefficients,
            preprocessed.artifact_ids,
            config=clustering_config,
        )
        cluster_ids = [str(value) for value in solution.cluster_ids]
        clusters = [cluster_ids[int(label)] for label in solution.labels]
        component_rankings = build_component_rankings(
            selected_rank.basis_full,
            joint.column_names,
            top_n=cfg.component_top_n,
        )
        groups, discrimination = group_morphology_summary(
            preprocessed.artifact_ids,
            cluster_ids,
            clusters,
            preprocessed.aligned_matrix,
            list(cfg.preprocessing.features),
            per_group_top_n=cfg.group_top_n,
        )
        comparison = cross_compare(
            preprocessed.artifact_ids,
            clusters,
            cluster_ids,
            preprocessed.manual_types,
            preprocessed.layers,
            selected_rank.coefficients,
            confidence_threshold=cfg.confidence_threshold,
            known_groups=known_groups,
        )
        confidence, dominant = coefficient_confidences(selected_rank.coefficients)

        _write_preprocessing(
            staging_path / "input",
            preprocessed,
            joint,
            preprocessed.artifact_ids,
        )
        _write_nmf_outputs(
            staging_path,
            rank_results,
            selected_rank,
            preprocessed.artifact_ids,
            joint,
            rank_selection,
        )
        _write_clustering(
            staging_path,
            solution,
            groups,
            discrimination,
            preprocessed.artifact_ids,
            preprocessed.manual_types,
            preprocessed.layers,
            selected_rank.coefficients,
            known_groups,
            cfg.preprocessing.features,
        )
        _write_comparison(
            staging_path,
            comparison,
            known_label_status,
        )
        write_json(
            staging_path / "component_feature_rankings.json",
            component_rankings,
        )
        _write_component_outputs(
            staging_path,
            selected_rank.basis_full,
            joint.column_names,
            component_rankings,
            cfg.component_top_n,
        )
        write_json(staging_path / "selected" / "rank_selection.json", rank_selection)
        write_json(
            staging_path / "clustering" / "cluster_selection.json",
            solution.selected_reason,
        )
        write_json(
            staging_path / "input" / "known_label_status.json",
            known_label_status,
        )

        summary_payload = {
            "run_id": run_id,
            "input_fingerprint": input_fingerprint,
            "input_files": input_files,
            "artifact_count": len(preprocessed.artifact_ids),
            "morphology_feature_count": len(cfg.preprocessing.features),
            "cooccurrence_column_count": len(preprocessed.cooccurrence_columns),
            "joint_feature_count": joint.matrix.shape[1],
            "rank_sequence": [result.rank for result in rank_results],
            "selected_rank": selected_rank.rank,
            "selected_rank_method": rank_selection["method"],
            "selected_k": solution.k,
            "selected_k_method": solution.selected_reason["method"],
            "selected_silhouette": solution.silhouette,
            "preprocessing": {
                "missing_cells": int(np.sum(preprocessed.missing_mask)),
                "imputed_cells": int(np.sum(preprocessed.imputed_mask)),
                "suspected_anomaly_cells": int(np.sum(preprocessed.anomaly_mask)),
                "artifacts_with_anomalies": int(
                    sum(
                        1
                        for row in preprocessed.artifact_quality_rows
                        if row["suspected_anomaly_count"] > 0
                    )
                ),
            },
            "nmf": {
                "status": selected_rank.status,
                "converged": selected_rank.converged,
                "final_reconstruction_error": selected_rank.reconstruction_error,
                "final_relative_reconstruction_error": selected_rank.relative_error,
                "iterations_run": len(selected_rank.iterations) - 1,
                "protection_event_count": sum(
                    len(result.protection_events) for result in rank_results
                ),
                "dropped_all_zero_columns": [
                    result.dropped_feature_names for result in rank_results
                ],
            },
            "clustering": {
                "inertia": solution.inertia,
                "silhouette": solution.silhouette,
                "candidate_k": [candidate.k for candidate in solution.candidates],
                "cluster_sizes": [
                    int(np.sum(solution.labels == cluster_index))
                    for cluster_index in range(solution.k)
                ],
            },
            "consistency": comparison.metrics,
            "review": comparison.review_summary,
            "component_rankings": component_rankings,
            "coefficient_confidence_threshold": cfg.confidence_threshold,
            "low_confidence_artifact_count": int(
                np.sum(confidence < cfg.confidence_threshold)
            ),
            "dominant_component_counts": {
                f"CMP{index + 1:02d}": int(np.sum(dominant == index))
                for index in range(selected_rank.rank)
            },
        }
        write_json(staging_path / "reports" / "summary.json", summary_payload)
        report_text = _markdown_report(
            run_id,
            rank_results,
            selected_rank,
            rank_selection,
            solution,
            component_rankings,
            comparison.metrics,
            comparison.review_summary,
            preprocessed,
        )
        ensure_dir(staging_path / "reports")
        (staging_path / "reports" / "report.md").write_text(
            report_text, encoding="utf-8"
        )
        write_json(
            staging_path / "run_manifest.json",
            {
                "run_id": run_id,
                "input_fingerprint": input_fingerprint,
                "input_files": input_files,
                "input_directory": str(source_dir),
                "rank_sequence": [result.rank for result in rank_results],
                "selected_rank": selected_rank.rank,
                "selected_k": solution.k,
                "config": config_payload,
                "config_sha256": config_hash,
                "outputs": {
                    "basis_matrix": "basis_matrix.csv",
                    "coefficient_matrix": "coefficient_matrix.csv",
                    "cluster_assignments": "cluster_assignments.csv",
                    "review_list": "review_list.csv",
                    "rank_curve": "rank_curve.csv",
                    "component_rankings": "component_feature_rankings.json",
                    "component_feature_loadings": "component_feature_loadings.csv",
                    "report": "reports/report.md",
                },
            },
        )

        baseline_path: Path | None = None
        if cfg.compare_to:
            candidate = runs_dir / cfg.compare_to
            if not candidate.exists():
                raise PotteryError(
                    f"comparison baseline run not found: {cfg.compare_to}",
                    code="BASELINE_RUN_NOT_FOUND",
                    details={"run_id": cfg.compare_to},
                )
            baseline_path = candidate
        elif cfg.auto_compare_previous and (root / "latest_run.json").exists():
            latest = read_json(root / "latest_run.json")
            baseline_path = runs_dir / str(latest.get("run_id", ""))
        if baseline_path is not None and baseline_path.exists():
            baseline_state = _snapshot_state(baseline_path)
            current_state = _snapshot_state(staging_path)
            if baseline_state is not None and current_state is not None:
                write_json(
                    staging_path / "comparison_to_previous.json",
                    compare_run_states(baseline_state, current_state),
                )

        atomic_replace_directory(staging_path, final_dir)
        write_json(
            root / "latest_run.json",
            {
                "run_id": run_id,
                "path": f"runs/{run_id}",
                "input_fingerprint": input_fingerprint,
                "selected_rank": selected_rank.rank,
                "selected_k": solution.k,
                "review_count": comparison.review_summary["review_count"],
            },
        )
        return {
            "status": "ok",
            "run_id": run_id,
            "run_dir": str(final_dir),
            "selected_rank": selected_rank.rank,
            "selected_k": solution.k,
            "rank_sequence": [result.rank for result in rank_results],
            "review_count": comparison.review_summary["review_count"],
            "summary": str(final_dir / "reports" / "summary.json"),
        }
    except Exception:
        if staging_path.exists():
            shutil.rmtree(staging_path, ignore_errors=True)
        raise
