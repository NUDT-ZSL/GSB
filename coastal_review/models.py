"""Deterministic multi-model training, probability fusion and policy tuning."""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
from sklearn.base import clone
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import f1_score, recall_score
from sklearn.model_selection import StratifiedKFold
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import OneHotEncoder, StandardScaler
from sklearn.compose import ColumnTransformer

from . import RANDOM_SEED

MODEL_NAMES = ("hgb", "logreg", "rf")


def make_preprocessor(kind: str, numeric_cols: list[str], categorical_cols: list[str]) -> ColumnTransformer:
    transformers: list[tuple[str, Any, list[str]]] = []
    if kind == "hgb":
        numeric_transformer: Any = "passthrough"
    elif kind == "logreg":
        numeric_transformer = Pipeline([
            ("impute", SimpleImputer(strategy="median")),
            ("scale", StandardScaler()),
        ])
    else:
        numeric_transformer = SimpleImputer(strategy="median")
    if numeric_cols:
        transformers.append(("num", numeric_transformer, numeric_cols))
    if categorical_cols:
        categorical_transformer = OneHotEncoder(
            handle_unknown="ignore",
            min_frequency=2,
            max_categories=64,
        )
        transformers.append(("cat", categorical_transformer, categorical_cols))
    return ColumnTransformer(transformers=transformers, remainder="drop", sparse_threshold=0.0)


def build_models(numeric_cols: list[str], categorical_cols: list[str], seed: int = RANDOM_SEED) -> dict[str, Pipeline]:
    pre_hgb = make_preprocessor("hgb", numeric_cols, categorical_cols)
    pre_log = make_preprocessor("logreg", numeric_cols, categorical_cols)
    pre_rf = make_preprocessor("rf", numeric_cols, categorical_cols)
    return {
        "hgb": Pipeline([
            ("preprocess", pre_hgb),
            ("classifier", HistGradientBoostingClassifier(
                max_iter=260,
                learning_rate=0.055,
                max_leaf_nodes=15,
                min_samples_leaf=18,
                l2_regularization=1.2,
                class_weight="balanced",
                early_stopping=False,
                random_state=seed,
            )),
        ]),
        "logreg": Pipeline([
            ("preprocess", pre_log),
            ("classifier", LogisticRegression(
                C=0.65,
                max_iter=3000,
                class_weight="balanced",
                solver="lbfgs",
                random_state=seed,
            )),
        ]),
        "rf": Pipeline([
            ("preprocess", pre_rf),
            ("classifier", RandomForestClassifier(
                n_estimators=360,
                min_samples_leaf=3,
                max_features="sqrt",
                class_weight="balanced_subsample",
                random_state=seed,
                n_jobs=1,
            )),
        ]),
    }


def fit_models(models: dict[str, Pipeline], frame: pd.DataFrame, y: pd.Series) -> dict[str, Pipeline]:
    for name, model in models.items():
        model.fit(frame, y)
    return models


def predict_probabilities(
    models: dict[str, Pipeline],
    frame: pd.DataFrame,
    class_order: list[str],
) -> dict[str, pd.DataFrame]:
    probabilities: dict[str, pd.DataFrame] = {}
    index = frame.index
    for name, model in models.items():
        raw = model.predict_proba(frame)
        classes = [str(code) for code in model.classes_]
        proba = pd.DataFrame(raw, columns=classes, index=index)
        proba = proba.reindex(columns=class_order, fill_value=0.0)
        row_sum = proba.sum(axis=1).replace(0.0, np.nan)
        probabilities[name] = proba.div(row_sum, axis=0).fillna(0.0)
    return probabilities


def manual_oof_probabilities(
    models: dict[str, Pipeline],
    frame: pd.DataFrame,
    y: pd.Series,
    class_order: list[str],
    seed: int = RANDOM_SEED,
) -> dict[str, pd.DataFrame]:
    counts = y.value_counts()
    min_count = int(counts.min()) if len(counts) else 0
    if min_count < 2 or len(y) < 12:
        return {name: pd.DataFrame(0.0, index=frame.index, columns=class_order) for name in models}
    n_splits = max(2, min(5, min_count))
    cv = StratifiedKFold(n_splits=n_splits, shuffle=True, random_state=seed)
    oof = {
        name: pd.DataFrame(0.0, index=frame.index, columns=class_order)
        for name in models
    }
    y_values = y.astype(str).to_numpy()
    for train_index, valid_index in cv.split(frame, y_values):
        train_frame = frame.iloc[train_index]
        valid_frame = frame.iloc[valid_index]
        train_y = y.iloc[train_index].astype(str)
        for name, model in models.items():
            folded = clone(model)
            folded.fit(train_frame, train_y)
            raw = folded.predict_proba(valid_frame)
            classes = [str(code) for code in folded.classes_]
            part = pd.DataFrame(raw, columns=classes, index=valid_frame.index)
            oof[name].loc[valid_frame.index, class_order] = part.reindex(columns=class_order, fill_value=0.0).to_numpy()
    for name in models:
        row_sum = oof[name].sum(axis=1).replace(0.0, np.nan)
        oof[name] = oof[name].div(row_sum, axis=0).fillna(0.0)
    return oof


WEIGHT_GRID = (
    (0.50, 0.25, 0.25),
    (0.45, 0.30, 0.25),
    (0.40, 0.30, 0.30),
    (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0),
    (0.55, 0.25, 0.20),
)

EROSION_BOOST_GRID = (1.0, 1.10, 1.20, 1.35, 1.55)
STABLE_BOOST_GRID = (0.92, 1.0, 1.08)


def fused_probability(
    probabilities: dict[str, pd.DataFrame],
    weights: tuple[float, float, float] | dict[str, float],
    class_order: list[str],
) -> pd.DataFrame:
    if isinstance(weights, dict):
        weight_map = weights
    else:
        weight_map = dict(zip(MODEL_NAMES, weights))
    result = None
    for name in MODEL_NAMES:
        contribution = probabilities[name][class_order].astype(float) * float(weight_map[name])
        result = contribution if result is None else result + contribution
    assert result is not None
    total = result.sum(axis=1).replace(0.0, np.nan)
    return result.div(total, axis=0).fillna(0.0)


def decide_labels(
    proba: pd.DataFrame,
    class_order: list[str],
    boosts: dict[str, float] | None = None,
) -> pd.Series:
    boosts = boosts or {}
    adjusted = proba[class_order].copy()
    for code in class_order:
        adjusted[code] = adjusted[code] * float(boosts.get(code, 1.0))
    return adjusted.idxmax(axis=1)


def _metrics_for_prediction(y_true: pd.Series, y_pred: pd.Series, class_order: list[str]) -> dict[str, float]:
    y_true = y_true.astype(str)
    y_pred = y_pred.astype(str)
    present = sorted(set(y_true) | set(y_pred))
    macro_f1 = float(f1_score(y_true, y_pred, labels=class_order, average="macro", zero_division=0))
    per_recall = recall_score(y_true, y_pred, labels=class_order, average=None, zero_division=0)
    recall_map = dict(zip(class_order, per_recall))
    return {
        "macro_f1": macro_f1,
        "erosion_recall": float(recall_map.get("erosion", 0.0)),
        "stable_recall": float(recall_map.get("stable", 0.0)),
        "accretion_recall": float(recall_map.get("accretion", 0.0)),
        "artificial_recall": float(recall_map.get("artificial", 0.0)),
        "present_classes": present,
    }


def choose_fusion_policy(
    oof_probabilities: dict[str, pd.DataFrame],
    y_train: pd.Series,
    class_order: list[str],
) -> dict[str, Any]:
    y_true = y_train.astype(str)
    candidates: list[dict[str, Any]] = []
    for weights in WEIGHT_GRID:
        fused = fused_probability(oof_probabilities, weights, class_order)
        for erosion_boost in EROSION_BOOST_GRID:
            for stable_boost in STABLE_BOOST_GRID:
                boosts = {"erosion": erosion_boost, "stable": stable_boost}
                prediction = decide_labels(fused, class_order, boosts)
                metrics = _metrics_for_prediction(y_true, prediction, class_order)
                feasible = (
                    metrics["macro_f1"] >= 0.77
                    and metrics["erosion_recall"] >= 0.83
                    and metrics["stable_recall"] >= 0.67
                )
                candidates.append({
                    "weights": dict(zip(MODEL_NAMES, weights)),
                    "boosts": boosts,
                    "metrics": metrics,
                    "feasible": feasible,
                    "sort_score": metrics["macro_f1"] + 0.08 * metrics["erosion_recall"],
                })
    feasible = [item for item in candidates if item["feasible"]]
    if feasible:
        chosen = max(feasible, key=lambda item: (item["metrics"]["macro_f1"], item["metrics"]["erosion_recall"], item["sort_score"]))
    else:
        chosen = max(
            candidates,
            key=lambda item: (
                min(item["metrics"]["erosion_recall"] - 0.82, item["metrics"]["stable_recall"] - 0.65),
                item["metrics"]["macro_f1"],
                item["metrics"]["erosion_recall"],
            ),
        )
    return {
        "weights": chosen["weights"],
        "boosts": chosen["boosts"],
        "oof_metrics": chosen["metrics"],
        "feasible": chosen["feasible"],
        "candidate_count": len(candidates),
    }


def fit_error_risk_model(
    features: pd.DataFrame,
    oof_fused: pd.DataFrame,
    y_train: pd.Series,
    prediction_train: pd.Series,
    seed: int = RANDOM_SEED,
) -> Pipeline | None:
    target = (prediction_train.astype(str).to_numpy() != y_train.astype(str).to_numpy()).astype(int)
    if int(target.sum()) < 12 or len(np.unique(target)) < 2:
        return None
    risk_frame = _risk_feature_frame(features, oof_fused)
    model = HistGradientBoostingClassifier(
        max_iter=140,
        learning_rate=0.06,
        max_leaf_nodes=10,
        min_samples_leaf=25,
        l2_regularization=1.5,
        random_state=seed,
        early_stopping=False,
    )
    model.fit(risk_frame, target)
    return model


def _risk_feature_frame(features: pd.DataFrame, probabilities: pd.DataFrame) -> pd.DataFrame:
    frame = pd.DataFrame(index=features.index)
    for code in probabilities.columns:
        frame[f"prob_{code}"] = probabilities[code].astype(float)
    probs = probabilities.astype(float)
    frame["confidence"] = probs.max(axis=1)
    frame["entropy"] = -(probs.clip(1e-12, 1.0) * np.log(probs.clip(1e-12, 1.0))).sum(axis=1) / np.log(max(probs.shape[1], 2))
    for column in features.columns:
        if column in {"missing_cell_ratio", "missing_feature_count", "key_feature_missing_ratio", "n_quarters"}:
            frame[column] = pd.to_numeric(features[column], errors="coerce")
        elif column.endswith("__slope") or column.endswith("__last_valid") or column.endswith("__max_abs_qoq_jump") or column.endswith("__missing_rate"):
            frame[column] = pd.to_numeric(features[column], errors="coerce")
    frame = frame.replace([np.inf, -np.inf], np.nan)
    return frame


def predict_error_risk(model: Pipeline | None, features: pd.DataFrame, fused_probability: pd.DataFrame) -> pd.Series:
    if model is None:
        confidence = fused_probability.max(axis=1)
        return (1.0 - confidence).clip(0, 1)
    frame = _risk_feature_frame(features, fused_probability)
    required = list(model.feature_names_in_) if hasattr(model, "feature_names_in_") else list(frame.columns)
    frame = frame.reindex(columns=required)
    return pd.Series(model.predict_proba(frame)[:, 1], index=features.index, name="error_risk")
