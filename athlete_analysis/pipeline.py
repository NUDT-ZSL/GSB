from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import scipy
import sklearn

from . import __version__
from .attribution import (
    attribute_errors,
    detect_suspicious_quality_labels,
    error_frame_for_csv,
)
from .data import (
    DEFAULT_ACTION_COL,
    DEFAULT_GROUP_COL,
    DEFAULT_QUALITY_COL,
    feature_metadata_frame,
    fit_feature_state,
    infer_categorical_features,
    infer_numeric_features,
    quality_order_from_labels,
    read_table,
    resolve_column,
    transform_features,
)
from .modeling import (
    baseline_comparison,
    compute_importances,
    train_models,
)
from .selection import select_features
from .splitting import grouped_stratified_holdout
from .utils import (
    deep_merge,
    ensure_dir,
    load_json,
    sha256_file,
    stable_hash,
    write_json,
)


DEFAULT_CONFIG: dict[str, Any] = {
    "test_size": 0.25,
    "variance_threshold": 1e-10,
    "mi_top_k": 24,
    "stability_repeats": 20,
    "stability_subsample": 0.8,
    "stability_threshold": 0.6,
    "stability_top_fraction": 0.65,
    "correlation_threshold": 0.9,
    "min_selected_features": 5,
    "rare_min_count": 5,
    "rare_min_frequency": 0.02,
    "max_category_levels": 12,
    "max_cross_pairs": 2,
    "max_cross_cardinality": 24,
    "winsor_lower_quantile": 0.005,
    "winsor_upper_quantile": 0.995,
    "permutation_repeats": 5,
    "importance_top_k": 10,
    "importance_rank_gap_threshold": 5,
    "attribution_key_features": 10,
    "attribution_deviations": 4,
    "attribution_z_threshold": 1.0,
    "suspicious": {
        "min_same_group_peers": 3,
        "min_grade_gap": 2,
        "peer_better_fraction_threshold": 0.85,
        "min_robust_z": 1.5,
        "mad_scale": 1.4826,
        "mad_floor": 0.5,
    },
    "random_forest": {
        "n_estimators": 300,
        "max_depth": 10,
        "min_samples_leaf": 1,
        "min_samples_split": 2,
    },
    "gradient_boosting": {
        "n_estimators": 180,
        "learning_rate": 0.05,
        "max_depth": 3,
        "min_samples_leaf": 2,
        "subsample": 0.9,
    },
    "logistic_regression": {
        "max_iter": 3000,
        "class_weight": "balanced",
    },
    "quality_random_forest": {
        "n_estimators": 300,
        "max_depth": 8,
        "min_samples_leaf": 2,
        "min_samples_split": 4,
    },
    "quality_logistic_regression": {
        "max_iter": 3000,
        "class_weight": "balanced",
    },
}


def _split_csv_option(value: str | None) -> list[str] | None:
    if value is None:
        return None
    items = [item.strip() for item in value.split(",") if item.strip()]
    return items or None


def _clean_required_labels(
    frame: pd.DataFrame,
    group_column: str,
    action_column: str,
    quality_column: str,
) -> tuple[pd.DataFrame, dict[str, int]]:
    before = len(frame)
    work = frame.copy()
    group_ok = work[group_column].notna() & (
        work[group_column].astype(str).str.strip() != ""
    )
    action_ok = work[action_column].notna() & (
        work[action_column].astype(str).str.strip() != ""
    )
    quality_ok = work[quality_column].notna() & (
        work[quality_column].astype(str).str.strip() != ""
    )
    valid = group_ok & action_ok & quality_ok
    dropped = {
        "missing_or_empty_group": int((~group_ok).sum()),
        "missing_or_empty_action": int((~action_ok).sum()),
        "missing_or_empty_quality": int((~quality_ok).sum()),
        "total_dropped": int((~valid).sum()),
        "n_before": int(before),
        "n_after": int(valid.sum()),
    }
    work = work.loc[valid].copy()
    if work.empty:
        raise ValueError("清洗缺失标签后没有记录")
    work[group_column] = work[group_column].astype(str)
    work[action_column] = work[action_column].astype(str)
    work[quality_column] = work[quality_column].astype(str)
    return work.reset_index(drop=True), dropped


def _csv_metrics(metrics: dict[str, Any], task: str) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for model_name, model_metrics in metrics[task].items():
        for label, values in model_metrics["per_class"].items():
            rows.append(
                {
                    "task": task,
                    "model": model_name,
                    "class": label,
                    **values,
                    "macro_f1": model_metrics["macro_f1"],
                    "weighted_f1": model_metrics["weighted_f1"],
                    "accuracy": model_metrics["accuracy"],
                    "balanced_accuracy": model_metrics["balanced_accuracy"],
                    "n_samples": model_metrics["n_samples"],
                }
            )
    return pd.DataFrame(rows)


def _quality_per_action_csv(per_action: dict[str, Any]) -> pd.DataFrame:
    rows: list[dict[str, Any]] = []
    for model_name, payload in per_action.items():
        for row in payload["rows"]:
            rows.append(
                {
                    "model": model_name,
                    "true_action": row["action"],
                    "n_samples": row["n_samples"],
                    "macro_f1": row["macro_f1"],
                    "weighted_f1": row["weighted_f1"],
                    "accuracy": row["accuracy"],
                    "per_class_recall": json.dumps(
                        row["per_class_recall"], ensure_ascii=False, sort_keys=True
                    ),
                }
            )
    return pd.DataFrame(rows)


def _build_redundancy_audit(
    state: Any,
    x_train: pd.DataFrame,
    selection_table: pd.DataFrame,
    correlation_threshold: float,
) -> dict[str, Any]:
    status_lookup = selection_table.set_index("feature").to_dict("index")
    pairs: list[dict[str, Any]] = []
    for spec in state.derived_specs:
        features = [
            spec["left"],
            spec["right"],
            spec["symmetry_name"],
            spec["imbalance_name"],
        ]
        features = [feature for feature in features if feature in x_train.columns]
        if len(features) < 2:
            continue
        correlation = x_train[features].corr(method="spearman").abs()
        correlations: list[dict[str, Any]] = []
        for left_index, left in enumerate(features):
            for right in features[left_index + 1 :]:
                value = correlation.at[left, right]
                if np.isfinite(value):
                    correlations.append(
                        {
                            "left": left,
                            "right": right,
                            "abs_spearman": float(value),
                        }
                    )
        correlations.sort(key=lambda item: (-item["abs_spearman"], item["left"]))
        derived_rows = []
        for derived in (spec["symmetry_name"], spec["imbalance_name"]):
            if derived not in status_lookup:
                continue
            max_original = max(
                [
                    item["abs_spearman"]
                    for item in correlations
                    if derived in {item["left"], item["right"]}
                    and (
                        item["left"] in {spec["left"], spec["right"]}
                        or item["right"] in {spec["left"], spec["right"]}
                    )
                ],
                default=0.0,
            )
            derived_rows.append(
                {
                    "feature": derived,
                    "status": status_lookup[derived].get("status"),
                    "stage": status_lookup[derived].get("stage"),
                    "reason_code": status_lookup[derived].get("reason_code"),
                    "correlated_with": status_lookup[derived].get("correlated_with"),
                    "max_abs_spearman_with_parents": max_original,
                }
            )
        pairs.append(
            {
                "left_feature": spec["left"],
                "right_feature": spec["right"],
                "symmetry_feature": spec["symmetry_name"],
                "imbalance_feature": spec["imbalance_name"],
                "derived_decisions": derived_rows,
                "top_correlations": correlations[:8],
            }
        )
    return {
        "policy": (
            "左右原始特征、对称度与带符号不平衡度同时进入候选集；先用方差和互信息筛除"
            "低信息量特征，再在稳定集合中按 |Spearman r| 阈值构造相关性簇，"
            "每簇只保留一个代表，因而不会把同一左右肢信息重复计权。"
        ),
        "correlation_threshold": float(correlation_threshold),
        "pairs": pairs,
    }


def _flatten_run_summary(
    metrics: dict[str, Any],
    selection_summary: dict[str, Any],
    attribution_summary: dict[str, Any],
    suspicious: pd.DataFrame,
    split_details: dict[str, Any],
    baseline: dict[str, Any],
) -> dict[str, Any]:
    action_summary = {
        name: {
            "macro_f1": payload["macro_f1"],
            "weighted_f1": payload["weighted_f1"],
            "accuracy": payload["accuracy"],
            "balanced_accuracy": payload["balanced_accuracy"],
            "per_class_recall": {
                label: item["recall"]
                for label, item in payload["per_class"].items()
            },
        }
        for name, payload in metrics["action"].items()
    }
    quality_summary = {
        name: {
            "macro_f1": payload["macro_f1"],
            "weighted_f1": payload["weighted_f1"],
            "accuracy": payload["accuracy"],
            "balanced_accuracy": payload["balanced_accuracy"],
            "per_class_recall": {
                label: item["recall"]
                for label, item in payload["per_class"].items()
            },
        }
        for name, payload in metrics["quality"].items()
    }
    return {
        "split": split_details,
        "feature_selection": {
            "selected_features": selection_summary["selected_features"],
            "selected_count": selection_summary["selected_count"],
            "candidate_count": selection_summary["candidate_count"],
            "rejection_counts": selection_summary["rejection_counts"],
        },
        "action_metrics": action_summary,
        "quality_metrics": quality_summary,
        "quality_per_action_summary": metrics["quality_per_action"],
        "baseline_comparison": baseline,
        "attribution": attribution_summary,
        "suspicious_label_count": int(suspicious["suspected_label_issue"].sum())
        if "suspected_label_issue" in suspicious
        else 0,
    }


def run_pipeline(
    data_path: str | Path,
    output_dir: str | Path,
    seed: int,
    config: dict[str, Any],
    action_col: str | None = None,
    quality_col: str | None = None,
    group_col: str | None = None,
    numeric_features: list[str] | None = None,
    categorical_features: list[str] | None = None,
    quality_order: str | None = None,
    primary_action_model: str = "random_forest",
    separator: str | None = None,
) -> dict[str, Any]:
    data_path = Path(data_path)
    output_dir = ensure_dir(output_dir)
    if not data_path.exists():
        raise FileNotFoundError(f"输入样本不存在: {data_path}")

    frame = read_table(data_path, separator=separator)
    original_action_col = resolve_column(
        frame,
        action_col,
        [
            DEFAULT_ACTION_COL,
            "action",
            "activity",
            "action_name",
            "action_type",
            "动作类别",
            "动作",
        ],
    )
    original_quality_col = resolve_column(
        frame,
        quality_col,
        [
            DEFAULT_QUALITY_COL,
            "quality",
            "rating",
            "quality_grade",
            "quality_level",
            "质量等级",
            "质量",
            "评分",
        ],
    )
    original_group_col = resolve_column(
        frame,
        group_col,
        [
            DEFAULT_GROUP_COL,
            "athlete",
            "subject",
            "subject_id",
            "athlete_key",
            "运动员",
            "运动员编号",
        ],
    )
    if not original_action_col or not original_quality_col or not original_group_col:
        raise ValueError(
            "无法识别动作标签、质量标签或运动员分组列；请用 "
            "--action-col/--quality-col/--group-col 指定"
        )

    rename_map: dict[str, str] = {}
    for source, canonical in (
        (original_action_col, "action_label"),
        (original_quality_col, "quality_label"),
        (original_group_col, "athlete_id"),
    ):
        if source != canonical:
            if canonical in frame.columns and source != canonical:
                raise ValueError(
                    f"数据同时含 {source!r} 与 {canonical!r}，列名冲突；请先清理"
                )
            rename_map[source] = canonical
    work = frame.rename(columns=rename_map)
    action_column = "action_label"
    quality_column = "quality_label"
    group_column = "athlete_id"
    work, dropped = _clean_required_labels(
        work, group_column, action_column, quality_column
    )
    if "record_id" not in work:
        work["record_id"] = [f"row_{index + 1:06d}" for index in range(len(work))]
    else:
        work["record_id"] = work["record_id"].astype(str)
        duplicated = work["record_id"].duplicated(keep=False)
        if duplicated.any():
            counts: dict[str, int] = {}
            adjusted: list[str] = []
            for record_id in work["record_id"]:
                counts[record_id] = counts.get(record_id, 0) + 1
                suffix = counts[record_id]
                adjusted.append(record_id if suffix == 1 else f"{record_id}__dup{suffix}")
            work["record_id"] = adjusted

    sidecar_path = data_path.with_suffix(data_path.suffix + ".meta.json")
    generated_meta = load_json(sidecar_path) if sidecar_path.exists() else {}

    order, quality_ordinal, quality_order_source = quality_order_from_labels(
        work[quality_column].tolist(), quality_order
    )
    quality_classes = [label for label in order if label in set(work[quality_column])]
    action_classes = sorted(work[action_column].unique().tolist())
    if len(action_classes) < 2:
        raise ValueError("动作类别少于 2 类，无法训练分类模型")
    if len(quality_classes) < 2:
        raise ValueError("质量等级少于 2 类，无法训练质量模型")
    if work[group_column].nunique() < 2:
        raise ValueError("运动员少于 2 名，无法做分组留出")

    excluded = {
        "record_id",
        group_column,
        action_column,
        quality_column,
        "injected_anomaly",
        "anomaly_type",
        "original_quality_label",
        "quality_ordinal",
        "split",
        "session_id",
    }
    categories = infer_categorical_features(
        work,
        excluded=excluded,
        requested=categorical_features,
    )
    numeric = infer_numeric_features(
        work,
        excluded=excluded | set(categories),
        requested=numeric_features,
    )
    if not numeric:
        raise ValueError("没有识别到数值传感器特征")

    train_idx, test_idx, split_details = grouped_stratified_holdout(
        work,
        group_column=group_column,
        action_column=action_column,
        quality_column=quality_column,
        test_size=float(config["test_size"]),
        seed=seed,
    )
    train_frame = work.iloc[train_idx].copy().reset_index(drop=True)
    test_frame = work.iloc[test_idx].copy().reset_index(drop=True)
    split_assignment = work[
        ["record_id", group_column, action_column, quality_column]
    ].copy()
    split_assignment["split"] = "train"
    split_assignment.loc[test_idx, "split"] = "test"

    state = fit_feature_state(
        train_frame,
        numeric_features=numeric,
        categorical_features=categories,
        config=config,
    )
    x_train_all, train_row_audit = transform_features(train_frame, state)
    x_test_all, test_row_audit = transform_features(test_frame, state)
    if list(x_train_all.columns) != list(x_test_all.columns):
        raise RuntimeError("训练与验证特征列不一致")

    y_action_train = train_frame[action_column].astype(str).to_numpy()
    y_quality_train = train_frame[quality_column].astype(str).to_numpy()
    y_action_test = test_frame[action_column].astype(str).to_numpy()
    y_quality_test = test_frame[quality_column].astype(str).to_numpy()
    missing_train_actions = sorted(set(action_classes) - set(y_action_train))
    if missing_train_actions:
        raise ValueError(f"训练集缺少动作类别: {missing_train_actions}")

    selected, selection_table, selection_summary = select_features(
        x_train_all,
        y_action_train,
        y_quality_train,
        seed=seed,
        config=config,
    )
    x_train = x_train_all.loc[:, selected]
    x_test = x_test_all.loc[:, selected]
    metadata = feature_metadata_frame(state, list(x_train_all.columns))
    dictionary = selection_table.merge(metadata, on="feature", how="left")
    dictionary["selected"] = dictionary["feature"].isin(selected).astype(int)
    dictionary = dictionary.sort_values(
        ["selected", "status", "stage", "feature"],
        ascending=[False, True, True, True],
        kind="mergesort",
    ).reset_index(drop=True)
    selection_summary["parameters"]["correlation_threshold"] = float(
        config.get("correlation_threshold", 0.9)
    )
    redundancy_audit = _build_redundancy_audit(
        state,
        x_train_all,
        selection_table,
        correlation_threshold=float(config.get("correlation_threshold", 0.9)),
    )
    selection_summary["left_right_redundancy_audit"] = redundancy_audit

    bundle, metrics, predictions, _ = train_models(
        x_train=x_train,
        y_action_train=y_action_train,
        y_quality_train=y_quality_train,
        x_test=x_test,
        y_action_test=y_action_test,
        y_quality_test=y_quality_test,
        train_frame=train_frame,
        test_frame=test_frame,
        group_column=group_column,
        action_classes=action_classes,
        quality_classes=quality_classes,
        config=config,
        seed=seed,
        primary_action_model=primary_action_model,
    )
    comparison = baseline_comparison(metrics, bundle.primary_action_model)
    importance_table, importance_comparison = compute_importances(
        bundle,
        x_test=x_test,
        y_action_test=y_action_test,
        y_quality_test=y_quality_test,
        seed=seed,
        config=config,
    )

    suspicious = detect_suspicious_quality_labels(
        work,
        group_column=group_column,
        action_column=action_column,
        quality_column=quality_column,
        quality_ordinal=quality_ordinal,
        config=config.get("suspicious", {}),
    )
    if "injected_anomaly" in work:
        audit_lookup = dict(zip(work["record_id"], work["injected_anomaly"]))
        suspicious["generator_anomaly_audit"] = suspicious["record_id"].map(
            audit_lookup
        )
    detail_frame, attribution_summary = attribute_errors(
        full_frame=work,
        predictions=predictions,
        test_frame=test_frame,
        x_train=x_train,
        x_test=x_test,
        feature_metadata=metadata,
        importance_table=importance_table,
        suspicious_labels=suspicious,
        action_classes=action_classes,
        quality_classes=quality_classes,
        group_column=group_column,
        primary_action_model=bundle.primary_action_model,
        config=config,
    )

    data_summary = {
        "input_file": str(data_path),
        "input_sha256": sha256_file(data_path),
        "n_records": int(len(work)),
        "n_athletes": int(work[group_column].nunique()),
        "action_classes": action_classes,
        "action_counts": work[action_column].value_counts().sort_index().to_dict(),
        "quality_classes_best_to_worst": quality_classes,
        "quality_order_source": quality_order_source,
        "quality_ordinal_mapping": quality_ordinal,
        "quality_counts": work[quality_column].value_counts().reindex(
            quality_classes
        ).fillna(0).astype(int).to_dict(),
        "numeric_features": numeric,
        "categorical_features": categories,
        "label_cleaning": dropped,
        "feature_engineering": state.audit,
        "row_quality_audit": {
            "train": {
                column: int(train_row_audit[column].sum())
                for column in train_row_audit.columns
            },
            "test": {
                column: int(test_row_audit[column].sum())
                for column in test_row_audit.columns
            },
        },
        "generated_sample_metadata": generated_meta,
    }

    write_json(output_dir / "dataset_summary.json", data_summary)
    write_json(output_dir / "split_manifest.json", split_details)
    write_json(output_dir / "feature_selection.json", selection_summary)
    dictionary.to_csv(output_dir / "feature_selection.csv", index=False)
    dictionary.loc[dictionary["selected"] == 1].to_csv(
        output_dir / "selected_features.csv", index=False
    )
    write_json(output_dir / "left_right_redundancy_audit.json", redundancy_audit)
    split_assignment.to_csv(output_dir / "split_assignment.csv", index=False)
    write_json(output_dir / "action_metrics.json", metrics["action"])
    write_json(output_dir / "quality_metrics.json", {
        "pooled": metrics["quality"],
        "per_action": metrics["quality_per_action"],
    })
    _csv_metrics(metrics, "action").to_csv(
        output_dir / "action_metrics.csv", index=False
    )
    _csv_metrics(metrics, "quality").to_csv(
        output_dir / "quality_metrics.csv", index=False
    )
    _quality_per_action_csv(metrics["quality_per_action"]).to_csv(
        output_dir / "quality_per_action.csv", index=False
    )
    write_json(
        output_dir / "model_metrics.json",
        {
            "split": split_details,
            "action": metrics["action"],
            "quality": metrics["quality"],
            "quality_per_action": metrics["quality_per_action"],
        },
    )
    write_json(output_dir / "baseline_comparison.json", comparison)
    importance_table.to_csv(
        output_dir / "feature_importance_all.csv",
        index=False,
        float_format="%.8f",
    )
    importance_table.loc[importance_table["task"] == "action"].to_csv(
        output_dir / "feature_importance_action.csv",
        index=False,
        float_format="%.8f",
    )
    importance_table.loc[importance_table["task"] == "quality"].to_csv(
        output_dir / "feature_importance_quality.csv",
        index=False,
        float_format="%.8f",
    )
    write_json(output_dir / "importance_comparison.json", importance_comparison)
    predictions.to_csv(
        output_dir / "validation_predictions.csv",
        index=False,
        float_format="%.8f",
    )
    error_frame_for_csv(detail_frame).to_csv(
        output_dir / "error_attribution.csv", index=False
    )
    write_json(output_dir / "error_attribution.json", attribution_summary)
    suspicious.to_csv(output_dir / "suspicious_labels.csv", index=False)
    suspicious.loc[
        suspicious["suspected_label_issue"] == 1
    ].to_csv(output_dir / "suspicious_label_candidates.csv", index=False)

    run_summary = _flatten_run_summary(
        metrics,
        selection_summary,
        attribution_summary,
        suspicious,
        split_details,
        comparison,
    )
    write_json(output_dir / "analysis_results.json", run_summary)

    selected_hash = stable_hash(selected)
    selected_set_hash = stable_hash(sorted(selected))
    metrics_hash = stable_hash(
        {"action": metrics["action"], "quality": metrics["quality"]}
    )
    split_hash = stable_hash(
        split_assignment[["record_id", "split"]].sort_values("record_id").to_dict(
            "records"
        )
    )
    reproducibility = {
        "tool_version": __version__,
        "seed": int(seed),
        "test_size": float(config["test_size"]),
        "input_file": str(data_path),
        "input_sha256": data_summary["input_sha256"],
        "feature_profile": generated_meta.get("feature_profile", "not_provided"),
        "selected_features": selected,
        "selected_features_sha256": selected_hash,
        "selected_feature_set_sha256": selected_set_hash,
        "split_assignment_sha256": split_hash,
        "metrics_sha256": metrics_hash,
        "primary_action_model": bundle.primary_action_model,
        "primary_quality_model": bundle.primary_quality_model,
        "package_versions": {
            "python": sys.version.split()[0],
            "numpy": np.__version__,
            "scipy": scipy.__version__,
            "scikit_learn": sklearn.__version__,
            "pandas": pd.__version__,
        },
    }
    write_json(output_dir / "reproducibility.json", reproducibility)
    manifest = {
        "tool": "athlete_analysis",
        "tool_version": __version__,
        "command_parameters": {
            "data": str(data_path),
            "output_dir": str(output_dir),
            "seed": int(seed),
            "action_col": action_column,
            "quality_col": quality_column,
            "group_col": group_column,
            "numeric_features": numeric,
            "categorical_features": categories,
            "quality_order": quality_classes,
            "primary_action_model": bundle.primary_action_model,
            "separator": separator,
        },
        "effective_config": config,
        "generated_sample_metadata": generated_meta,
        "reproducibility": reproducibility,
    }
    write_json(output_dir / "run_manifest.json", manifest)

    result = {
        "output_dir": str(output_dir),
        "selected_features": selected,
        "action_metrics": {
            name: metrics["action"][name]["macro_f1"]
            for name in metrics["action"]
        },
        "quality_metrics": {
            name: metrics["quality"][name]["macro_f1"]
            for name in metrics["quality"]
        },
        "n_errors": int(len(detail_frame)),
        "n_suspicious_labels": int(
            suspicious["suspected_label_issue"].sum()
        ),
        "reproducibility": reproducibility,
    }
    return result


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=(
            "运动传感器记录的固定种子分析流水线：特征编码/筛选、分组切分、"
            "动作与质量分类、双重要性、错分归因及逻辑回归基线。"
        )
    )
    parser.add_argument(
        "--data",
        "--input",
        "--sample",
        dest="data",
        required=True,
        help="训练记录 CSV/TSV/Parquet 路径",
    )
    parser.add_argument(
        "--output-dir",
        "--out",
        dest="output_dir",
        default="outputs/analysis",
        help="结构化结果输出目录",
    )
    parser.add_argument("--seed", type=int, default=42)
    parser.add_argument("--test-size", type=float, default=None)
    parser.add_argument("--config", default=None, help="JSON 配置")
    parser.add_argument("--action-col", default=None)
    parser.add_argument("--quality-col", default=None)
    parser.add_argument("--group-col", default=None)
    parser.add_argument(
        "--numeric-features",
        default=None,
        help="逗号分隔的数值传感器列；缺省自动识别",
    )
    parser.add_argument(
        "--categorical-features",
        default=None,
        help="逗号分隔的文本类别列；缺省自动识别",
    )
    parser.add_argument(
        "--quality-order",
        default=None,
        help="质量等级从好到差的逗号分隔顺序，例如 A,B,C,D",
    )
    parser.add_argument(
        "--primary-action-model",
        choices=["random_forest", "gradient_boosting"],
        default="random_forest",
    )
    parser.add_argument("--separator", default=None)
    parser.add_argument("--variance-threshold", type=float, default=None)
    parser.add_argument("--mi-top-k", type=int, default=None)
    parser.add_argument("--stability-repeats", type=int, default=None)
    parser.add_argument("--stability-threshold", type=float, default=None)
    parser.add_argument("--correlation-threshold", type=float, default=None)
    parser.add_argument("--rare-min-count", type=int, default=None)
    parser.add_argument("--rare-min-frequency", type=float, default=None)
    parser.add_argument("--max-cross-pairs", type=int, default=None)
    parser.add_argument("--max-cross-cardinality", type=int, default=None)
    parser.add_argument("--permutation-repeats", type=int, default=None)
    parser.add_argument("--importance-top-k", type=int, default=None)
    return parser


def main(argv: list[str] | None = None) -> None:
    args = build_parser().parse_args(argv)
    config = deep_merge(DEFAULT_CONFIG, load_json(args.config))
    if args.test_size is not None:
        config["test_size"] = args.test_size
    for argument, key in (
        ("variance_threshold", "variance_threshold"),
        ("mi_top_k", "mi_top_k"),
        ("stability_repeats", "stability_repeats"),
        ("stability_threshold", "stability_threshold"),
        ("correlation_threshold", "correlation_threshold"),
        ("rare_min_count", "rare_min_count"),
        ("rare_min_frequency", "rare_min_frequency"),
        ("max_cross_pairs", "max_cross_pairs"),
        ("max_cross_cardinality", "max_cross_cardinality"),
        ("permutation_repeats", "permutation_repeats"),
        ("importance_top_k", "importance_top_k"),
    ):
        value = getattr(args, argument)
        if value is not None:
            config[key] = value
    try:
        result = run_pipeline(
            data_path=args.data,
            output_dir=args.output_dir,
            seed=args.seed,
            config=config,
            action_col=args.action_col,
            quality_col=args.quality_col,
            group_col=args.group_col,
            numeric_features=_split_csv_option(args.numeric_features),
            categorical_features=_split_csv_option(args.categorical_features),
            quality_order=args.quality_order,
            primary_action_model=args.primary_action_model,
            separator=args.separator,
        )
    except (ValueError, FileNotFoundError, RuntimeError) as error:
        print(f"错误: {error}", file=sys.stderr)
        raise SystemExit(2) from error
    print(f"输出目录: {result['output_dir']}")
    print(f"入选特征数: {len(result['selected_features'])}")
    print(
        "动作宏F1: "
        + ", ".join(
            f"{name}={value:.4f}"
            for name, value in result["action_metrics"].items()
        )
    )
    print(
        "质量宏F1: "
        + ", ".join(
            f"{name}={value:.4f}"
            for name, value in result["quality_metrics"].items()
        )
    )
    print(
        f"错分记录: {result['n_errors']}，可疑质量标注: "
        f"{result['n_suspicious_labels']}"
    )
    print(
        "复现哈希: metrics="
        f"{result['reproducibility']['metrics_sha256'][:16]} "
        f"features={result['reproducibility']['selected_features_sha256'][:16]}"
    )


if __name__ == "__main__":
    main()
