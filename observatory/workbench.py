"""End-to-end training, queue dispatch, and incremental review workflows."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import Settings
from .data import (
    ANNOTATION_COLUMNS,
    METADATA_FIELDS,
    NUMERIC_FEATURES,
    REQUIRED_COLUMNS,
    derive_disagreement,
    load_observations,
    load_reviews,
    normalize_label,
)
from .encoding import Encoder
from .errors import BusinessError
from .modeling import EnsembleModel, SplitResult, evaluate_classifier, station_stratified_holdout
from .queue import queue_summary, score_review_queue, write_queue_reports
from .reports import write_csv, write_json
from .screening import ScreeningResult, screen_features
from .state import file_digest, load_state, save_state


@dataclass(frozen=True)
class WorkspacePaths:
    root: Path
    data: Path
    state: Path
    reports: Path


def resolve_workspace(root: str | Path) -> WorkspacePaths:
    root_path = Path(root).resolve()
    return WorkspacePaths(
        root=root_path,
        data=root_path / "data",
        state=root_path / "state",
        reports=root_path / "reports",
    )


def ensure_directories(paths: WorkspacePaths) -> None:
    for directory in (paths.data, paths.state, paths.reports):
        directory.mkdir(parents=True, exist_ok=True)


def _build_bundle(
    frame: pd.DataFrame,
    data_path: Path,
    settings: Settings,
    data_validation: dict[str, Any],
) -> dict[str, Any]:
    encoder = Encoder.fit(frame, settings)
    matrix = encoder.transform(frame)
    screening = screen_features(
        matrix,
        frame["current_label"],
        encoder.feature_kinds,
        encoder.mapping,
        settings,
    )
    if not screening.selected_features:
        raise BusinessError(
            "MODEL_002",
            "特征筛选后没有可用特征",
            {"initial_feature_count": len(matrix.columns)},
        )
    split = station_stratified_holdout(frame, settings)
    train_labels = frame.loc[split.train_indices, "current_label"]
    if len(set(train_labels.map(normalize_label).tolist())) < 2:
        raise BusinessError(
            "MODEL_001",
            "训练集至少需要两个类别",
            {"class_count": len(set(train_labels.map(normalize_label).tolist()))},
        )
    model = EnsembleModel.fit_new(
        matrix.loc[split.train_indices],
        train_labels,
        screening.selected_features,
        settings,
    )
    evaluation = evaluate_classifier(model, matrix, frame["current_label"], split, settings)
    scored, queue = score_review_queue(
        frame,
        matrix,
        model,
        split.train_indices,
        settings,
    )
    return {
        "frame": frame,
        "encoder": encoder,
        "matrix": matrix,
        "screening": screening,
        "selected_features": screening.selected_features,
        "split": split,
        "model": model,
        "evaluation": evaluation,
        "scored": scored,
        "queue": queue,
        "settings": settings,
        "data_path": data_path,
        "data_hash": file_digest(data_path),
        "data_validation": data_validation,
    }


def _write_selection_artifacts(
    bundle: dict[str, Any],
    reports_dir: Path,
    prefix: str,
) -> dict[str, str]:
    screening: ScreeningResult = bundle["screening"]
    matrix: pd.DataFrame = bundle["matrix"]
    selected = screening.selected_features
    rows = []
    for feature in selected:
        rows.append(
            {
                "feature": feature,
                "kind": bundle["encoder"].feature_kinds.get(feature, "unknown"),
                "mutual_info": screening.mutual_info.get(feature),
                "stability": screening.stability.get(feature),
                "selected": 1,
            }
        )
    selected_frame = pd.DataFrame(rows)
    if selected_frame.empty:
        selected_frame = pd.DataFrame(
            columns=["feature", "kind", "mutual_info", "stability", "selected"]
        )
    selected_path = write_csv(reports_dir / f"selected_features_{prefix}.csv", selected_frame)
    cross_frame = pd.DataFrame(screening.selected_cross_combinations)
    if cross_frame.empty:
        cross_frame = pd.DataFrame(columns=["encoded_feature", "kind", "source_fields"])
    cross_path = write_csv(
        reports_dir / f"selected_cross_combinations_{prefix}.csv",
        cross_frame,
    )
    eliminated_frame = pd.DataFrame(screening.eliminated)
    if eliminated_frame.empty:
        eliminated_frame = pd.DataFrame(
            columns=["feature", "kind", "reason", "variance", "mutual_info", "stability"]
        )
    eliminated_path = write_csv(
        reports_dir / f"eliminated_features_{prefix}.csv",
        eliminated_frame,
    )
    selection_json = write_json(
        reports_dir / f"feature_selection_{prefix}.json",
        screening.as_dict(),
    )
    return {
        "selected_features_csv": str(selected_path),
        "selected_cross_csv": str(cross_path),
        "eliminated_features_csv": str(eliminated_path),
        "feature_selection_json": str(selection_json),
    }


def _write_metric_artifacts(
    evaluation: dict[str, Any],
    reports_dir: Path,
    prefix: str,
) -> dict[str, str]:
    per_class_path = write_csv(
        reports_dir / f"per_class_metrics_{prefix}.csv",
        pd.DataFrame(evaluation["per_class"]),
    )
    confusion = evaluation["confusion_matrix"]
    confusion_frame = pd.DataFrame(
        confusion["matrix"],
        index=confusion["labels"],
        columns=confusion["labels"],
    )
    observable = confusion_frame.reset_index().rename(columns={"index": "actual_label"})
    confusion_path = write_csv(
        reports_dir / f"confusion_matrix_{prefix}.csv",
        observable,
    )
    return {
        "per_class_metrics_csv": str(per_class_path),
        "confusion_matrix_csv": str(confusion_path),
    }


def train_workbench(
    data_path: str | Path,
    settings: Settings,
    paths: WorkspacePaths,
    config_path: str | Path | None = None,
) -> dict[str, Any]:
    ensure_directories(paths)
    data_source = Path(data_path)
    frame, data_validation = load_observations(data_source)
    bundle = _build_bundle(frame, data_source, settings, data_validation)
    artifacts = _write_selection_artifacts(bundle, paths.reports, "full")
    artifacts.update(_write_metric_artifacts(bundle["evaluation"], paths.reports, "full"))
    state_metadata = save_state(paths.state, paths.reports, bundle)
    training_report = {
        "schema_version": 1,
        "status": "completed" if not data_validation["bad_record_count"] else "completed_with_bad_records",
        "config_path": str(config_path) if config_path else None,
        "settings": settings.to_dict(),
        "data": {
            "path": str(data_source),
            "sha256": bundle["data_hash"],
            **data_validation,
        },
        "encoding": {
            "encoded_feature_count": len(bundle["matrix"].columns),
            "mapping_rows": len(bundle["encoder"].mapping),
            "numeric_bins": settings.numeric_bins,
            "categorical_fields": list(bundle["encoder"].categorical_fields),
            "disagreement_features": [
                feature
                for feature, kind in bundle["encoder"].feature_kinds.items()
                if kind == "disagreement"
            ],
        },
        "screening": bundle["screening"].as_dict(),
        "split": bundle["split"].as_dict(),
        "evaluation": bundle["evaluation"],
        "queue": queue_summary(bundle["queue"], bundle["scored"]),
        "artifacts": artifacts,
        "state": state_metadata,
    }
    report_path = write_json(paths.reports / "training_report.json", training_report)
    return {
        "status": training_report["status"],
        "report": str(report_path),
        "macro_f1": bundle["evaluation"]["macro_f1"],
        "evaluated_classes": bundle["evaluation"]["evaluated_classes"],
        "sparse_classes": [
            entry["class"]
            for entry in bundle["evaluation"]["per_class"]
            if entry["evaluation_status"] == "excluded_sparse"
        ],
        "selected_feature_count": len(bundle["selected_features"]),
        "selected_cross_feature_count": len(bundle["screening"].selected_cross_features),
        "queue_rows": len(bundle["queue"]),
        "top_observation_ids": bundle["queue"]["observation_id"].head(10).tolist(),
        "state": str(paths.state / "state.json"),
    }


def _save_reviewed_data(frame: pd.DataFrame, data_path: Path) -> None:
    optional_columns = []
    for column in (
        "ground_truth",
        "disagreement_flag",
        "disagreement_record",
        "reviewed",
        "expert_label",
        "expert_reviewer",
        "expert_notes",
    ):
        if column in frame.columns and column not in optional_columns:
            optional_columns.append(column)
    columns = list(dict.fromkeys([*REQUIRED_COLUMNS, *optional_columns]))
    write_csv(data_path, frame[columns])


def _apply_reviews(
    frame: pd.DataFrame,
    reviews: pd.DataFrame,
) -> tuple[pd.DataFrame, list[dict[str, Any]], list[str], list[str]]:
    output = frame.copy()
    bad_records: list[dict[str, Any]] = []
    applied_ids: list[str] = []
    corrected_numeric_fields: list[str] = []
    id_to_index = {
        str(observation_id): index
        for index, observation_id in output["observation_id"].items()
    }
    if "expert_reviewer" not in output.columns:
        output["expert_reviewer"] = ""
    if "expert_notes" not in output.columns:
        output["expert_notes"] = ""
    output["expert_reviewer"] = output["expert_reviewer"].fillna("").astype(str)
    output["expert_notes"] = output["expert_notes"].fillna("").astype(str)
    for review_position, review in reviews.iterrows():
        observation_id = str(review["observation_id"])
        if observation_id not in id_to_index:
            bad_records.append(
                {
                    "row_number": int(review_position) + 2,
                    "observation_id": observation_id,
                    "problems": [
                        {
                            "code": "REV_201",
                            "field": "observation_id",
                            "message": "复核观测不在当前准入数据中",
                        }
                    ],
                }
            )
            continue
        index = id_to_index[observation_id]
        output.at[index, "reviewed"] = 1
        output.at[index, "expert_label"] = normalize_label(review["expert_label"])
        output.at[index, "expert_reviewer"] = str(review.get("reviewer", "expert"))
        output.at[index, "expert_notes"] = str(review.get("notes", ""))
        corrections = review.get("corrections", {})
        if isinstance(corrections, dict):
            for field, value in corrections.items():
                output.at[index, field] = value
                if field in NUMERIC_FEATURES:
                    corrected_numeric_fields.append(field)
        applied_ids.append(observation_id)
    if not applied_ids:
        raise BusinessError(
            "REV_005",
            "复核记录未匹配任何当前观测",
            {"review_rows": len(reviews), "bad_record_count": len(bad_records)},
            bad_records=bad_records,
        )
    output["reviewed"] = output["reviewed"].astype(int)
    output = derive_disagreement(output, list(ANNOTATION_COLUMNS))
    return output, bad_records, applied_ids, sorted(set(corrected_numeric_fields))


def _comparison_payload(
    incremental_bundle: dict[str, Any],
    full_bundle: dict[str, Any],
    reports_dir: Path,
) -> tuple[dict[str, Any], str]:
    incremental_selected = set(incremental_bundle["selected_features"])
    full_selected = set(full_bundle["selected_features"])
    common = sorted(incremental_selected & full_selected)
    only_incremental = sorted(incremental_selected - full_selected)
    only_full = sorted(full_selected - incremental_selected)
    union = incremental_selected | full_selected
    feature_comparison = {
        "incremental_count": len(incremental_selected),
        "full_retrain_count": len(full_selected),
        "common_count": len(common),
        "jaccard": float(len(common) / len(union)) if union else 1.0,
        "identical": incremental_selected == full_selected,
        "common_features": common,
        "only_incremental": only_incremental,
        "only_full_retrain": only_full,
        "incremental_cross_features": list(incremental_bundle["screening"].selected_cross_features),
        "full_retrain_cross_features": list(full_bundle["screening"].selected_cross_features),
    }

    incremental_scores = incremental_bundle["scored"][
        ["observation_id", "global_rank", "priority_score", "disagreement_flag"]
    ].rename(
        columns={
            "global_rank": "incremental_rank",
            "priority_score": "incremental_score",
            "disagreement_flag": "disagreement_flag",
        }
    )
    full_scores = full_bundle["scored"][
        ["observation_id", "global_rank", "priority_score"]
    ].rename(
        columns={
            "global_rank": "full_retrain_rank",
            "priority_score": "full_retrain_score",
        }
    )
    merged = incremental_scores.merge(full_scores, on="observation_id", how="inner")
    merged["rank_delta_full_minus_incremental"] = (
        merged["full_retrain_rank"] - merged["incremental_rank"]
    )
    merged = merged.sort_values(
        ["incremental_rank", "observation_id"],
        kind="mergesort",
    ).reset_index(drop=True)
    comparison_path = write_csv(reports_dir / "queue_comparison.csv", merged)

    if len(merged) >= 2:
        rank_correlation = float(
            np.corrcoef(
                merged["incremental_rank"].to_numpy(dtype=float),
                merged["full_retrain_rank"].to_numpy(dtype=float),
            )[0, 1]
        )
    else:
        rank_correlation = None
    top_k = min(
        incremental_bundle["settings"].queue_size,
        len(incremental_bundle["queue"]),
        len(full_bundle["queue"]),
    )
    incremental_top = incremental_bundle["queue"]["observation_id"].head(top_k).tolist()
    full_top = full_bundle["queue"]["observation_id"].head(top_k).tolist()
    queue_comparison = {
        "compared_unreviewed_rows": int(len(merged)),
        "rank_correlation": rank_correlation,
        "mean_absolute_rank_delta": (
            float(merged["rank_delta_full_minus_incremental"].abs().mean()) if len(merged) else None
        ),
        "max_absolute_rank_delta": (
            int(merged["rank_delta_full_minus_incremental"].abs().max()) if len(merged) else None
        ),
        "top_k": int(top_k),
        "top_k_overlap_count": len(set(incremental_top) & set(full_top)),
        "top_k_exact_order_match": bool(incremental_top == full_top),
        "incremental_top_ids": incremental_top,
        "full_retrain_top_ids": full_top,
        "conflict_first_incremental": bool(
            incremental_bundle["scored"].head(top_k)["disagreement_flag"].all()
        ),
        "conflict_first_full_retrain": bool(
            full_bundle["scored"].head(top_k)["disagreement_flag"].all()
        ),
        "comparison_csv": str(comparison_path),
    }
    metrics_comparison = {
        "incremental_macro_f1": incremental_bundle["evaluation"]["macro_f1"],
        "full_retrain_macro_f1": full_bundle["evaluation"]["macro_f1"],
        "macro_f1_delta_full_minus_incremental": float(
            full_bundle["evaluation"]["macro_f1"] - incremental_bundle["evaluation"]["macro_f1"]
        ),
    }
    return {
        "features": feature_comparison,
        "queue": queue_comparison,
        "metrics": metrics_comparison,
    }, str(comparison_path)


def review_workbench(
    review_path: str | Path,
    data_path: str | Path,
    settings: Settings,
    paths: WorkspacePaths,
) -> dict[str, Any]:
    ensure_directories(paths)
    old_bundle = load_state(paths.state)
    saved_settings: Settings = old_bundle["settings"]
    if int(settings.seed) != int(saved_settings.seed):
        raise BusinessError(
            "STATE_004",
            "复核配置种子与已持久化状态不一致",
            {"state_seed": saved_settings.seed, "requested_seed": settings.seed},
        )
    effective_settings = saved_settings
    data_source = Path(data_path)
    frame, data_validation = load_observations(data_source)
    reviews, review_validation = load_reviews(review_path)
    frame, review_bad_records, applied_ids, corrected_numeric_fields = _apply_reviews(frame, reviews)
    affected_ids = list(applied_ids)
    affected_mask = frame["observation_id"].isin(applied_ids)
    affected_indices = frame.index[affected_mask].tolist()
    _save_reviewed_data(frame, data_source)
    new_data_hash = file_digest(data_source)

    encoder: Encoder = old_bundle["encoder"]
    refresh = encoder.refresh_quantile_boundaries(frame)
    boundary_schema_changed = set(encoder.feature_names) != set(old_bundle["matrix"].columns)
    if corrected_numeric_fields or refresh["changed_boundary_count"] or boundary_schema_changed:
        recompute_indices = frame.index.tolist()
        recompute_scope = "all_rows_global_quantile_boundary_change"
    else:
        recompute_indices = affected_indices
        recompute_scope = "affected_rows_only"
    updated_matrix = old_bundle["matrix"].copy()
    if boundary_schema_changed:
        updated_matrix = encoder.transform(frame)
    else:
        chunk = encoder.transform(frame.loc[recompute_indices])
        chunk = chunk.reindex(columns=updated_matrix.columns, fill_value=0.0)
        updated_matrix.loc[recompute_indices, chunk.columns] = chunk
        updated_matrix = updated_matrix.reindex(columns=encoder.feature_names, fill_value=0.0)

    incremental_screening = screen_features(
        updated_matrix,
        frame["current_label"],
        encoder.feature_kinds,
        encoder.mapping,
        effective_settings,
    )
    if not incremental_screening.selected_features:
        raise BusinessError("MODEL_002", "增量重算后没有可用特征")
    split = station_stratified_holdout(frame, effective_settings)
    train_labels = frame.loc[split.train_indices, "current_label"]
    old_selected = list(old_bundle["model"].selected_features)
    selected_changed = old_selected != incremental_screening.selected_features
    new_classes = {
        normalize_label(value)
        for value in frame["current_label"].tolist()
        if not old_bundle["model"].has_class(normalize_label(value))
    }
    if not selected_changed and not new_classes:
        model = old_bundle["model"].warm_update(
            updated_matrix.loc[split.train_indices],
            train_labels,
            effective_settings,
        )
        training_mode = "warm_start_added_trees"
    else:
        model = EnsembleModel.fit_new(
            updated_matrix.loc[split.train_indices],
            train_labels,
            incremental_screening.selected_features,
            effective_settings,
        )
        training_mode = "fresh_selected_feature_refit"
    evaluation = evaluate_classifier(
        model,
        updated_matrix,
        frame["current_label"],
        split,
        effective_settings,
    )
    scored, queue = score_review_queue(
        frame,
        updated_matrix,
        model,
        split.train_indices,
        effective_settings,
    )

    incremental_bundle = {
        "frame": frame,
        "encoder": encoder,
        "matrix": updated_matrix,
        "screening": incremental_screening,
        "selected_features": incremental_screening.selected_features,
        "split": split,
        "model": model,
        "evaluation": evaluation,
        "scored": scored,
        "queue": queue,
        "settings": effective_settings,
        "data_path": data_source,
        "data_hash": new_data_hash,
        "data_validation": data_validation,
    }
    state_metadata = save_state(paths.state, paths.reports, incremental_bundle)
    incremental_artifacts = _write_selection_artifacts(
        incremental_bundle,
        paths.reports,
        "incremental",
    )
    incremental_artifacts.update(
        _write_metric_artifacts(evaluation, paths.reports, "incremental")
    )
    incremental_queue_paths = write_queue_reports(
        queue,
        scored,
        paths.reports,
        prefix="queue_incremental",
    )

    full_bundle = _build_bundle(frame, data_source, effective_settings, data_validation)
    full_artifacts = _write_selection_artifacts(full_bundle, paths.reports, "full_retrain")
    full_artifacts.update(
        _write_metric_artifacts(
            full_bundle["evaluation"],
            paths.reports,
            "full_retrain",
        )
    )
    full_queue_paths = write_queue_reports(
        full_bundle["queue"],
        full_bundle["scored"],
        paths.reports,
        prefix="queue_full_retrain",
    )
    comparison, comparison_path = _comparison_payload(
        incremental_bundle,
        full_bundle,
        paths.reports,
    )

    report = {
        "schema_version": 1,
        "status": (
            "completed"
            if not review_bad_records and not review_validation
            else "completed_with_bad_records"
        ),
        "review_file": str(review_path),
        "review_rows": int(len(reviews)),
        "applied_review_rows": len(applied_ids),
        "applied_observation_ids": applied_ids,
        "review_warnings": review_validation + review_bad_records,
        "data": {
            "path": str(data_source),
            "sha256": new_data_hash,
            "valid_rows": len(frame),
            **data_validation,
        },
        "affected_recompute": {
            "affected_observation_count": len(affected_ids),
            "affected_observation_ids": affected_ids,
            "affected_indices": affected_indices,
            "recomputed_row_count": len(recompute_indices),
            "scope": recompute_scope,
            "corrected_numeric_fields": corrected_numeric_fields,
            "quantile_boundary_refresh": refresh,
            "recomputed_columns": [
                feature
                for feature, kind in encoder.feature_kinds.items()
                if kind in {
                    "numeric_quantile",
                    "numeric_interval",
                    "cross_numeric_category",
                    "cross_category_category",
                    "disagreement",
                }
            ],
            "note": (
                "标签复核不移动分位边界，仅重算受影响观测；若复核修正了数值，"
                "因分位边界为全局统计量，为保证统一矩阵一致会扩大为全行重编码。"
            ),
        },
        "incremental_update": {
            "training_mode": training_mode,
            "selected_feature_count": len(incremental_screening.selected_features),
            "selected_cross_feature_count": len(incremental_screening.selected_cross_features),
            "random_forest_trees": int(len(model.rf.estimators_)),
            "gradient_boosting_stages": int(len(model.gb.estimators_)),
            "selected_features": incremental_screening.selected_features,
        },
        "incremental_evaluation": evaluation,
        "incremental_queue": queue_summary(queue, scored),
        "full_retrain": {
            "selected_feature_count": len(full_bundle["selected_features"]),
            "selected_cross_feature_count": len(full_bundle["screening"].selected_cross_features),
            "evaluation": full_bundle["evaluation"],
            "queue": queue_summary(full_bundle["queue"], full_bundle["scored"]),
        },
        "comparison": comparison,
        "artifacts": {
            **incremental_artifacts,
            "incremental_queue_csv": incremental_queue_paths["queue_csv"],
            "incremental_scores_csv": incremental_queue_paths["all_scores_csv"],
            **full_artifacts,
            "full_retrain_queue_csv": full_queue_paths["queue_csv"],
            "full_retrain_scores_csv": full_queue_paths["all_scores_csv"],
            "queue_comparison_csv": comparison_path,
        },
        "state": state_metadata,
    }
    report_path = write_json(paths.reports / "incremental_report.json", report)
    return {
        "status": report["status"],
        "report": str(report_path),
        "applied_review_rows": len(applied_ids),
        "affected_observation_count": len(affected_ids),
        "training_mode": training_mode,
        "incremental_selected_features": len(incremental_screening.selected_features),
        "full_retrain_selected_features": len(full_bundle["selected_features"]),
        "feature_lists_identical": comparison["features"]["identical"],
        "queue_rank_correlation": comparison["queue"]["rank_correlation"],
        "top_k_overlap_count": comparison["queue"]["top_k_overlap_count"],
        "top_k_exact_order_match": comparison["queue"]["top_k_exact_order_match"],
        "incremental_top_ids": comparison["queue"]["incremental_top_ids"],
        "full_retrain_top_ids": comparison["queue"]["full_retrain_top_ids"],
        "state": str(paths.state / "state.json"),
    }

