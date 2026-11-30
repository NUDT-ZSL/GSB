from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
from scipy.stats import spearmanr
from sklearn.base import clone
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.inspection import permutation_importance
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (
    accuracy_score,
    balanced_accuracy_score,
    classification_report,
    confusion_matrix,
    f1_score,
)
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .splitting import grouped_kfold_indices


@dataclass
class ModelBundle:
    action_models: dict[str, Any]
    quality_models: dict[str, Any]
    action_oof: dict[str, np.ndarray]
    action_predictions: dict[str, np.ndarray]
    quality_predictions: dict[str, np.ndarray]
    action_classes: list[str]
    quality_classes: list[str]
    quality_feature_names: list[str]
    primary_action_model: str
    primary_quality_model: str


def _tree_config(config: dict[str, Any], key: str, seed: int) -> dict[str, Any]:
    values = dict(config.get(key, {}))
    values.setdefault("n_estimators", 300)
    values.setdefault("max_depth", 8)
    values.setdefault("min_samples_leaf", 2)
    values.setdefault("min_samples_split", 4)
    values.setdefault("random_state", seed)
    values.setdefault("n_jobs", 1)
    return values


def build_action_models(
    config: dict[str, Any],
    seed: int,
) -> dict[str, Any]:
    rf_config = _tree_config(config, "random_forest", seed)
    rf_config["class_weight"] = rf_config.get("class_weight", "balanced_subsample")
    gb_config = _tree_config(config, "gradient_boosting", seed)
    gb_config.pop("n_jobs", None)
    gb_config.pop("class_weight", None)
    lr_config = dict(config.get("logistic_regression", {}))
    lr_config.setdefault("max_iter", 3000)
    lr_config.setdefault("class_weight", "balanced")
    lr_config.setdefault("random_state", seed)
    lr_config.setdefault("solver", "lbfgs")
    return {
        "random_forest": RandomForestClassifier(**rf_config),
        "gradient_boosting": GradientBoostingClassifier(**gb_config),
        "logistic_regression": Pipeline(
            [
                ("scale", StandardScaler()),
                ("classifier", LogisticRegression(**lr_config)),
            ]
        ),
    }


def build_quality_models(
    config: dict[str, Any],
    seed: int,
) -> dict[str, Any]:
    quality_config = _tree_config(config, "quality_random_forest", seed)
    quality_config["class_weight"] = quality_config.get(
        "class_weight", "balanced_subsample"
    )
    lr_config = dict(config.get("quality_logistic_regression", {}))
    lr_config.setdefault("max_iter", 3000)
    lr_config.setdefault("class_weight", "balanced")
    lr_config.setdefault("random_state", seed)
    lr_config.setdefault("solver", "lbfgs")
    return {
        "random_forest": RandomForestClassifier(**quality_config),
        "logistic_regression": Pipeline(
            [
                ("scale", StandardScaler()),
                ("classifier", LogisticRegression(**lr_config)),
            ]
        ),
    }


def classification_metrics(
    y_true: np.ndarray,
    y_pred: np.ndarray,
    labels: list[str],
) -> dict[str, Any]:
    y_true = np.asarray(y_true).astype(str)
    y_pred = np.asarray(y_pred).astype(str)
    report = classification_report(
        y_true,
        y_pred,
        labels=labels,
        output_dict=True,
        zero_division=0,
    )
    per_class: dict[str, Any] = {}
    for label in labels:
        item = report.get(label, {})
        per_class[label] = {
            "precision": float(item.get("precision", 0.0)),
            "recall": float(item.get("recall", 0.0)),
            "f1": float(item.get("f1-score", 0.0)),
            "support": int(item.get("support", 0)),
        }
    matrix = confusion_matrix(y_true, y_pred, labels=labels)
    return {
        "accuracy": float(accuracy_score(y_true, y_pred)),
        "balanced_accuracy": float(balanced_accuracy_score(y_true, y_pred)),
        "macro_f1": float(f1_score(y_true, y_pred, labels=labels, average="macro", zero_division=0)),
        "weighted_f1": float(
            f1_score(y_true, y_pred, labels=labels, average="weighted", zero_division=0)
        ),
        "per_class": per_class,
        "confusion_matrix": {
            "labels": labels,
            "matrix": matrix.astype(int).tolist(),
        },
        "n_samples": int(len(y_true)),
    }


def action_context_frame(
    base: pd.DataFrame,
    predicted_action: np.ndarray,
    action_classes: list[str],
) -> pd.DataFrame:
    context: dict[str, np.ndarray] = {}
    predicted = np.asarray(predicted_action).astype(str)
    for label in action_classes:
        context[f"action_context__{label}"] = (predicted == label).astype(float)
    context_frame = pd.DataFrame(context, index=base.index)
    return pd.concat([base.reset_index(drop=True), context_frame.reset_index(drop=True)], axis=1)


def _oof_predictions(
    model: Any,
    x_train: pd.DataFrame,
    y_train: np.ndarray,
    train_frame: pd.DataFrame,
    group_column: str,
    stratum_series: pd.Series,
    seed: int,
) -> np.ndarray:
    n_splits = max(2, min(5, int(train_frame[group_column].nunique())))
    try:
        folds = grouped_kfold_indices(
            train_frame.reset_index(drop=True),
            group_column=group_column,
            stratum_series=stratum_series.reset_index(drop=True),
            n_splits=n_splits,
            seed=seed,
        )
    except ValueError:
        folds = []
    oof = np.empty(len(train_frame), dtype=object)
    assigned = np.zeros(len(train_frame), dtype=bool)
    for fold_index, (fold_train, fold_test) in enumerate(folds):
        fold_model = clone(model)
        fold_model.fit(x_train.iloc[fold_train], y_train[fold_train])
        predictions = np.asarray(fold_model.predict(x_train.iloc[fold_test])).astype(str)
        oof[fold_test] = predictions
        assigned[fold_test] = True
    if not assigned.all():
        fallback = clone(model).fit(x_train, y_train)
        missing = np.flatnonzero(~assigned)
        oof[missing] = np.asarray(fallback.predict(x_train.iloc[missing])).astype(str)
    return oof.astype(str)


def train_models(
    x_train: pd.DataFrame,
    y_action_train: np.ndarray,
    y_quality_train: np.ndarray,
    x_test: pd.DataFrame,
    y_action_test: np.ndarray,
    y_quality_test: np.ndarray,
    train_frame: pd.DataFrame,
    test_frame: pd.DataFrame,
    group_column: str,
    action_classes: list[str],
    quality_classes: list[str],
    config: dict[str, Any],
    seed: int,
    primary_action_model: str = "random_forest",
) -> tuple[ModelBundle, dict[str, Any], pd.DataFrame, pd.DataFrame]:
    action_models = build_action_models(config, seed)
    primary_action_model = (
        primary_action_model
        if primary_action_model in action_models
        else "random_forest"
    )

    action_predictions: dict[str, np.ndarray] = {}
    for name, model in action_models.items():
        model.fit(x_train, y_action_train)
        action_predictions[name] = np.asarray(model.predict(x_test)).astype(str)

    action_metrics = {
        name: classification_metrics(y_action_test, predictions, action_classes)
        for name, predictions in action_predictions.items()
    }

    action_oof: dict[str, np.ndarray] = {}
    action_oof[primary_action_model] = _oof_predictions(
        action_models[primary_action_model],
        x_train=x_train,
        y_train=y_action_train,
        train_frame=train_frame,
        group_column=group_column,
        stratum_series=train_frame["action_label"].astype(str)
        + "|"
        + train_frame["quality_label"].astype(str),
        seed=seed + 101,
    )
    action_oof["logistic_regression"] = _oof_predictions(
        action_models["logistic_regression"],
        x_train=x_train,
        y_train=y_action_train,
        train_frame=train_frame,
        group_column=group_column,
        stratum_series=train_frame["action_label"].astype(str)
        + "|"
        + train_frame["quality_label"].astype(str),
        seed=seed + 211,
    )

    quality_models = build_quality_models(config, seed)
    quality_prediction_map: dict[str, np.ndarray] = {}
    quality_feature_names: list[str] = []
    for quality_name, action_context_source in (
        ("random_forest", primary_action_model),
        ("logistic_regression", "logistic_regression"),
    ):
        context_train = action_context_frame(
            x_train, action_oof[action_context_source], action_classes
        )
        context_test = action_context_frame(
            x_test, action_predictions[action_context_source], action_classes
        )
        quality_feature_names = list(context_train.columns)
        model = quality_models[quality_name]
        model.fit(context_train, y_quality_train)
        quality_prediction_map[quality_name] = np.asarray(
            model.predict(context_test)
        ).astype(str)

    quality_metrics = {
        name: classification_metrics(y_quality_test, predictions, quality_classes)
        for name, predictions in quality_prediction_map.items()
    }

    per_action_quality: dict[str, Any] = {}
    for quality_name, predictions in quality_prediction_map.items():
        rows = []
        for action in action_classes:
            mask = y_action_test == action
            if not np.any(mask):
                rows.append(
                    {
                        "action": action,
                        "n_samples": 0,
                        "macro_f1": None,
                        "weighted_f1": None,
                        "accuracy": None,
                        "per_class_recall": {},
                    }
                )
                continue
            metrics = classification_metrics(
                y_quality_test[mask], predictions[mask], quality_classes
            )
            rows.append(
                {
                    "action": action,
                    "n_samples": int(mask.sum()),
                    "macro_f1": metrics["macro_f1"],
                    "weighted_f1": metrics["weighted_f1"],
                    "accuracy": metrics["accuracy"],
                    "per_class_recall": {
                        label: item["recall"]
                        for label, item in metrics["per_class"].items()
                    },
                    "confusion_matrix": metrics["confusion_matrix"],
                }
            )
        valid_macro = [
            row["macro_f1"] for row in rows if row["macro_f1"] is not None
        ]
        per_action_quality[quality_name] = {
            "rows": rows,
            "unweighted_mean_action_macro_f1": float(np.mean(valid_macro))
            if valid_macro
            else None,
            "aggregation_note": (
                "汇总口径：1) pooled_macro_f1 将所有动作的记录合并后按质量类别宏平均；"
                "2) unweighted_mean_action_macro_f1 先在各真实动作内计算质量宏F1，再对动作等权平均。"
            ),
        }

    bundle = ModelBundle(
        action_models=action_models,
        quality_models=quality_models,
        action_oof=action_oof,
        action_predictions=action_predictions,
        quality_predictions=quality_prediction_map,
        action_classes=action_classes,
        quality_classes=quality_classes,
        quality_feature_names=quality_feature_names,
        primary_action_model=primary_action_model,
        primary_quality_model="random_forest",
    )

    prediction_frame = pd.DataFrame(
        {
            "record_id": test_frame["record_id"].to_numpy()
            if "record_id" in test_frame
            else np.arange(len(test_frame)),
            "athlete_id": test_frame[group_column].to_numpy(),
            "y_true_action": y_action_test,
            "y_pred_action_primary": action_predictions[primary_action_model],
            "action_correct_primary": (
                action_predictions[primary_action_model] == y_action_test
            ).astype(int),
            "y_pred_action_gb": action_predictions["gradient_boosting"],
            "action_correct_gb": (
                action_predictions["gradient_boosting"] == y_action_test
            ).astype(int),
            "y_pred_action_lr": action_predictions["logistic_regression"],
            "action_correct_lr": (
                action_predictions["logistic_regression"] == y_action_test
            ).astype(int),
            "y_true_quality": y_quality_test,
            "y_pred_quality_primary": quality_prediction_map["random_forest"],
            "quality_correct_primary": (
                quality_prediction_map["random_forest"] == y_quality_test
            ).astype(int),
            "y_pred_quality_lr": quality_prediction_map["logistic_regression"],
            "quality_correct_lr": (
                quality_prediction_map["logistic_regression"] == y_quality_test
            ).astype(int),
        }
    )
    primary_action_model_object = action_models[primary_action_model]
    if hasattr(primary_action_model_object, "predict_proba"):
        probabilities = primary_action_model_object.predict_proba(x_test)
        model_classes = list(primary_action_model_object.classes_)
        for label in action_classes:
            if label in model_classes:
                prediction_frame[f"action_probability__{label}"] = probabilities[
                    :, model_classes.index(label)
                ]
    quality_model_object = quality_models["random_forest"]
    quality_probabilities = quality_model_object.predict_proba(
        action_context_frame(
            x_test,
            action_predictions[primary_action_model],
            action_classes,
        )
    )
    quality_model_classes = list(quality_model_object.classes_)
    for label in quality_classes:
        if label in quality_model_classes:
            prediction_frame[f"quality_probability__{label}"] = quality_probabilities[
                :, quality_model_classes.index(label)
            ]

    return bundle, {
        "action": action_metrics,
        "quality": quality_metrics,
        "quality_per_action": per_action_quality,
    }, prediction_frame, x_test


def _importance_table(
    model: Any,
    x_test: pd.DataFrame,
    y_test: np.ndarray,
    task: str,
    model_name: str,
    seed: int,
    n_repeats: int,
    top_k: int,
    rank_gap_threshold: int,
) -> tuple[pd.DataFrame, dict[str, Any], np.ndarray | None]:
    impurities = getattr(model, "feature_importances_", None)
    if impurities is None and isinstance(model, Pipeline):
        final_estimator = model.steps[-1][1]
        coefficients = getattr(final_estimator, "coef_", None)
        if coefficients is not None:
            if np.ndim(coefficients) == 2 and coefficients.shape[0] > 1:
                impurities = np.mean(np.abs(coefficients), axis=0)
            else:
                impurities = np.abs(np.ravel(coefficients))
    permutation = permutation_importance(
        model,
        x_test,
        y_test,
        scoring="f1_macro",
        n_repeats=max(1, n_repeats),
        random_state=seed,
        n_jobs=1,
    )
    features = list(x_test.columns)
    impurity_values = (
        np.asarray(impurities, dtype=float)
        if impurities is not None
        else np.full(len(features), np.nan)
    )
    table = pd.DataFrame(
        {
            "task": task,
            "model": model_name,
            "feature": features,
            "impurity_or_coefficient": impurity_values,
            "permutation_mean": permutation.importances_mean,
            "permutation_std": permutation.importances_std,
        }
    )
    table["impurity_rank"] = (
        table["impurity_or_coefficient"].rank(method="min", ascending=False)
        if np.isfinite(impurity_values).any()
        else np.nan
    )
    table["permutation_rank"] = table["permutation_mean"].rank(
        method="min", ascending=False
    )
    table["rank_gap"] = table["permutation_rank"] - table["impurity_rank"]
    table["both_top_k"] = (
        (table["impurity_rank"] <= top_k) & (table["permutation_rank"] <= top_k)
    )
    table = table.sort_values(
        ["permutation_rank", "impurity_rank", "feature"],
        ascending=[True, True, True],
        kind="mergesort",
    ).reset_index(drop=True)

    finite = table.loc[
        np.isfinite(table["impurity_or_coefficient"])
        & np.isfinite(table["permutation_mean"])
    ]
    if len(finite) >= 3 and finite["impurity_or_coefficient"].nunique() > 1:
        rho = spearmanr(
            finite["impurity_or_coefficient"], finite["permutation_mean"]
        ).statistic
    else:
        rho = np.nan

    disagreements = []
    for _, row in table.iterrows():
        rank_gap = row["rank_gap"]
        if not np.isfinite(rank_gap):
            continue
        if abs(rank_gap) < rank_gap_threshold and not (
            row["impurity_rank"] <= top_k and row["permutation_mean"] <= 0
        ):
            continue
        if row["impurity_rank"] < row["permutation_rank"]:
            explanation = (
                "不纯度排名更靠前而置换排名靠后：树模型可能频繁使用该特征，"
                "但其信息可由保留的相关特征替代，置换单列后指标下降不明显。"
            )
        else:
            explanation = (
                "置换排名更靠前而不纯度排名靠后：该特征可能通过交互或少数关键样本"
                "影响预测，单棵树的不纯度收益低估了其整体作用。"
            )
        disagreements.append(
            {
                "feature": row["feature"],
                "impurity_rank": int(row["impurity_rank"])
                if np.isfinite(row["impurity_rank"])
                else None,
                "permutation_rank": int(row["permutation_rank"]),
                "rank_gap_permutation_minus_impurity": int(rank_gap),
                "impurity_or_coefficient": float(row["impurity_or_coefficient"])
                if np.isfinite(row["impurity_or_coefficient"])
                else None,
                "permutation_mean": float(row["permutation_mean"]),
                "explanation": explanation,
            }
        )

    comparison = {
        "task": task,
        "model": model_name,
        "impurity_definition": (
            "mean decrease in impurity"
            if model_name != "logistic_regression"
            else "mean absolute standardized coefficient"
        ),
        "permutation_definition": "drop in macro-F1 after single-feature permutation on the holdout set",
        "n_repeats": n_repeats,
        "spearman_rank_correlation": float(rho) if np.isfinite(rho) else None,
        "top_k": top_k,
        "rank_gap_threshold": rank_gap_threshold,
        "top_features_by_permutation": table.head(top_k)["feature"].tolist(),
        "top_features_by_impurity": table.sort_values(
            "impurity_rank", kind="mergesort"
        )
        .head(top_k)["feature"]
        .tolist()
        if np.isfinite(table["impurity_rank"]).any()
        else [],
        "disagreements": disagreements[:20],
        "n_disagreements": len(disagreements),
    }
    return table, comparison, permutation.importances


def compute_importances(
    bundle: ModelBundle,
    x_test: pd.DataFrame,
    y_action_test: np.ndarray,
    y_quality_test: np.ndarray,
    seed: int,
    config: dict[str, Any],
) -> tuple[pd.DataFrame, dict[str, Any]]:
    n_repeats = int(config.get("permutation_repeats", 5))
    top_k = int(config.get("importance_top_k", 10))
    rank_gap_threshold = int(config.get("importance_rank_gap_threshold", 5))
    tables: list[pd.DataFrame] = []
    comparisons: dict[str, Any] = {"action": {}, "quality": {}}

    for model_name in ("random_forest", "gradient_boosting"):
        model = bundle.action_models[model_name]
        table, comparison, _ = _importance_table(
            model,
            x_test,
            y_action_test,
            task="action",
            model_name=model_name,
            seed=seed + 401,
            n_repeats=n_repeats,
            top_k=top_k,
            rank_gap_threshold=rank_gap_threshold,
        )
        tables.append(table)
        comparisons["action"][model_name] = comparison

    quality_context_test = action_context_frame(
        x_test,
        bundle.action_predictions[bundle.primary_action_model],
        bundle.action_classes,
    )
    quality_model = bundle.quality_models["random_forest"]
    table, comparison, permutation_values = _importance_table(
        quality_model,
        quality_context_test,
        y_quality_test,
        task="quality",
        model_name="random_forest_action_conditioned",
        seed=seed + 503,
        n_repeats=n_repeats,
        top_k=top_k,
        rank_gap_threshold=rank_gap_threshold,
    )
    context_mask = table["feature"].str.startswith("action_context__")
    context_share = float(table.loc[context_mask, "permutation_mean"].sum())
    sensor_share = float(table.loc[~context_mask, "permutation_mean"].sum())
    comparison["action_context_features"] = table.loc[context_mask, "feature"].tolist()
    comparison["sensor_features"] = table.loc[~context_mask, "feature"].tolist()
    comparison["action_context_permutation_importance_sum"] = context_share
    comparison["sensor_permutation_importance_sum"] = sensor_share
    comparison["note"] = (
        "质量模型以动作预测 one-hot 作为条件上下文；action_context 特征的重要性反映"
        "质量判定对动作类别的依赖，传感器特征重要性反映动作条件化后的附加质量信息。"
    )
    tables.append(table)
    comparisons["quality"]["random_forest_action_conditioned"] = comparison

    lr_model = bundle.action_models["logistic_regression"]
    lr_table, lr_comparison, _ = _importance_table(
        lr_model,
        x_test,
        y_action_test,
        task="action",
        model_name="logistic_regression",
        seed=seed + 607,
        n_repeats=n_repeats,
        top_k=top_k,
        rank_gap_threshold=rank_gap_threshold,
    )
    tables.append(lr_table)
    comparisons["action"]["logistic_regression_reference"] = lr_comparison
    return pd.concat(tables, ignore_index=True), comparisons


def baseline_comparison(
    metrics: dict[str, Any],
    primary_action_model: str,
) -> dict[str, Any]:
    action_metrics = metrics["action"]
    quality_metrics = metrics["quality"]
    action_lr = action_metrics["logistic_regression"]
    quality_lr = quality_metrics["logistic_regression"]
    action_primary = action_metrics[primary_action_model]
    quality_primary = quality_metrics["random_forest"]
    action_gb = action_metrics["gradient_boosting"]

    def differences(reference: dict[str, Any], baseline: dict[str, Any]) -> dict[str, float]:
        return {
            "macro_f1_delta": float(reference["macro_f1"] - baseline["macro_f1"]),
            "weighted_f1_delta": float(reference["weighted_f1"] - baseline["weighted_f1"]),
            "accuracy_delta": float(reference["accuracy"] - baseline["accuracy"]),
            "balanced_accuracy_delta": float(
                reference["balanced_accuracy"] - baseline["balanced_accuracy"]
            ),
        }

    return {
        "split_consistency": (
            "所有动作模型与质量模型使用完全相同的训练/验证记录索引；"
            "质量集成模型与质量LR均使用各自动作模型的折外动作预测来训练条件上下文。"
        ),
        "action": {
            "primary_ensemble_model": primary_action_model,
            "random_forest": action_primary,
            "gradient_boosting": action_gb,
            "logistic_regression": action_lr,
            "random_forest_minus_logistic_regression": differences(action_primary, action_lr),
            "gradient_boosting_minus_logistic_regression": differences(action_gb, action_lr),
        },
        "quality": {
            "primary_ensemble_model": "random_forest_action_conditioned",
            "random_forest_action_conditioned": quality_primary,
            "logistic_regression_action_conditioned": quality_lr,
            "random_forest_minus_logistic_regression": differences(
                quality_primary, quality_lr
            ),
        },
    }
