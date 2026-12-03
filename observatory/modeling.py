"""Station-stratified validation and a two-model tree ensemble."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.metrics import confusion_matrix, f1_score
from sklearn.utils.class_weight import compute_sample_weight

from .config import Settings
from .data import normalize_label


@dataclass
class SplitResult:
    train_indices: list[int]
    test_indices: list[int]
    details: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        return {
            "strategy": "station_stratified_holdout",
            "train_rows": len(self.train_indices),
            "validation_rows": len(self.test_indices),
            **self.details,
        }


def _station_seed(seed: int, station: str) -> int:
    checksum = sum((index + 1) * ord(character) for index, character in enumerate(station))
    return int((seed + checksum) % (2**32 - 1))


def station_stratified_holdout(frame: pd.DataFrame, settings: Settings) -> SplitResult:
    """Hold out rows inside every station, retaining rare classes where possible."""

    test_indices: list[int] = []
    station_details: list[dict[str, Any]] = []
    labels = frame["current_label"].map(normalize_label)
    for station in sorted(frame["station"].astype(str).unique().tolist()):
        station_frame = frame.assign(__label=labels)[frame["station"] == station]
        rng = np.random.default_rng(_station_seed(settings.seed, station))
        station_test: list[int] = []
        class_details: list[dict[str, Any]] = []
        for label in sorted(station_frame["__label"].unique().tolist()):
            class_indices = np.asarray(station_frame[station_frame["__label"] == label].index.tolist(), dtype=int)
            class_size = len(class_indices)
            if class_size <= 1:
                class_test_count = 0
            else:
                class_test_count = max(1, int(round(class_size * settings.test_size)))
                class_test_count = min(class_test_count, class_size - 1)
            chosen = (
                rng.choice(class_indices, size=class_test_count, replace=False).tolist()
                if class_test_count
                else []
            )
            station_test.extend(int(index) for index in chosen)
            class_details.append(
                {
                    "class": label,
                    "rows": class_size,
                    "validation_rows": len(chosen),
                }
            )

        if not station_test and len(station_frame) >= 2:
            largest_label = max(
                station_frame["__label"].unique().tolist(),
                key=lambda label: (
                    int((station_frame["__label"] == label).sum()),
                    label,
                ),
            )
            class_indices = station_frame[station_frame["__label"] == largest_label].index.tolist()
            if len(class_indices) >= 2:
                chosen = rng.choice(np.asarray(class_indices), size=1, replace=False).tolist()
                station_test.extend(int(index) for index in chosen)
                for detail in class_details:
                    if detail["class"] == largest_label:
                        detail["validation_rows"] += 1
        test_indices.extend(station_test)
        station_details.append(
            {
                "station": station,
                "rows": int(len(station_frame)),
                "validation_rows": len(station_test),
                "classes": class_details,
            }
        )

    test_indices = sorted(set(test_indices))
    all_indices = sorted(int(index) for index in frame.index.tolist())
    train_indices = [index for index in all_indices if index not in set(test_indices)]
    if not test_indices or not train_indices:
        raise ValueError("station-stratified split produced an empty train or validation set")
    details = {
        "test_size": settings.test_size,
        "stations": station_details,
        "train_class_counts": {
            label: int((labels.loc[train_indices] == label).sum()) for label in sorted(labels.unique())
        },
        "validation_class_counts": {
            label: int((labels.loc[test_indices] == label).sum()) for label in sorted(labels.unique())
        },
    }
    return SplitResult(train_indices=train_indices, test_indices=test_indices, details=details)


def _aligned_probabilities(estimator: Any, matrix: np.ndarray, class_count: int, class_names: list[str]) -> np.ndarray:
    local = estimator.predict_proba(matrix)
    output = np.zeros((len(matrix), class_count), dtype=float)
    for local_index, class_value in enumerate(estimator.classes_):
        global_index = int(class_value)
        output[:, global_index] = local[:, local_index]
    return output


@dataclass
class EnsembleModel:
    rf: RandomForestClassifier
    gb: GradientBoostingClassifier
    class_names: list[str]
    selected_features: list[str]
    seed: int
    fallback_full_fit: bool = False
    extra_trees: int = 0
    extra_stages: int = 0

    @classmethod
    def fit_new(
        cls,
        matrix: pd.DataFrame,
        labels: pd.Series,
        selected_features: list[str],
        settings: Settings,
    ) -> "EnsembleModel":
        class_names = sorted({normalize_label(value) for value in labels.tolist()})
        class_index = {name: index for index, name in enumerate(class_names)}
        y = labels.map(lambda value: class_index[normalize_label(value)]).to_numpy(dtype=int)
        X = matrix[selected_features].to_numpy(dtype=float)
        rf = RandomForestClassifier(
            n_estimators=settings.rf_estimators,
            max_depth=settings.rf_max_depth,
            min_samples_leaf=2,
            class_weight="balanced_subsample",
            random_state=settings.seed,
            n_jobs=1,
        )
        gb = GradientBoostingClassifier(
            n_estimators=settings.gb_estimators,
            max_depth=settings.gb_max_depth,
            learning_rate=settings.gb_learning_rate,
            random_state=settings.seed + 1,
        )
        rf.fit(X, y)
        gb.fit(X, y, sample_weight=compute_sample_weight("balanced", y))
        return cls(
            rf=rf,
            gb=gb,
            class_names=class_names,
            selected_features=list(selected_features),
            seed=settings.seed,
        )

    def base_probabilities(self, matrix: pd.DataFrame) -> tuple[np.ndarray, np.ndarray]:
        X = matrix[self.selected_features].to_numpy(dtype=float)
        class_count = len(self.class_names)
        rf_probability = _aligned_probabilities(self.rf, X, class_count, self.class_names)
        gb_probability = _aligned_probabilities(self.gb, X, class_count, self.class_names)
        return rf_probability, gb_probability

    def predict_proba(self, matrix: pd.DataFrame) -> np.ndarray:
        rf_probability, gb_probability = self.base_probabilities(matrix)
        return (rf_probability + gb_probability) / 2.0

    def predict(self, matrix: pd.DataFrame) -> np.ndarray:
        probabilities = self.predict_proba(matrix)
        indices = np.argmax(probabilities, axis=1)
        return np.asarray([self.class_names[index] for index in indices], dtype=object)

    def has_class(self, label: str) -> bool:
        return normalize_label(label) in self.class_names

    def warm_update(
        self,
        matrix: pd.DataFrame,
        labels: pd.Series,
        settings: Settings,
    ) -> "EnsembleModel":
        """Add trees/stages while retaining the previously learned forest and booster."""

        normalized_labels = {normalize_label(value) for value in labels.tolist()}
        if normalized_labels != set(self.class_names) or len(normalized_labels) != len(self.class_names):
            return EnsembleModel.fit_new(matrix, labels, self.selected_features, settings)

        class_index = {name: index for index, name in enumerate(self.class_names)}
        y = labels.map(lambda value: class_index[normalize_label(value)]).to_numpy(dtype=int)
        X = matrix[self.selected_features].to_numpy(dtype=float)
        rf = copy.deepcopy(self.rf)
        gb = copy.deepcopy(self.gb)
        previous_rf_trees = len(rf.estimators_)
        previous_gb_stages = len(gb.estimators_)
        rf.set_params(
            warm_start=True,
            n_estimators=previous_rf_trees + settings.incremental_rf_trees,
            class_weight=None,
        )
        gb.set_params(warm_start=True, n_estimators=previous_gb_stages + settings.incremental_gb_stages)
        rf.fit(X, y, sample_weight=compute_sample_weight("balanced", y))
        gb.fit(X, y, sample_weight=compute_sample_weight("balanced", y))
        return EnsembleModel(
            rf=rf,
            gb=gb,
            class_names=list(self.class_names),
            selected_features=list(self.selected_features),
            seed=self.seed,
            fallback_full_fit=False,
            extra_trees=settings.incremental_rf_trees,
            extra_stages=settings.incremental_gb_stages,
        )


def evaluate_classifier(
    model: EnsembleModel,
    matrix: pd.DataFrame,
    labels: pd.Series,
    split: SplitResult,
    settings: Settings,
) -> dict[str, Any]:
    train_labels = labels.loc[split.train_indices].map(normalize_label)
    validation_labels = labels.loc[split.test_indices].map(normalize_label)
    predictions = model.predict(matrix.loc[split.test_indices])
    class_names = sorted(
        set(train_labels.unique().tolist()) | set(validation_labels.unique().tolist()) | set(model.class_names)
    )
    matrix_values = confusion_matrix(
        validation_labels.to_numpy(dtype=object),
        predictions,
        labels=class_names,
    )

    evaluable_labels = [
        label
        for label in class_names
        if int((validation_labels == label).sum()) >= settings.min_class_eval_support
    ]
    if not evaluable_labels:
        evaluable_labels = sorted(validation_labels.unique().tolist())
    macro_f1 = float(
        f1_score(
            validation_labels.to_numpy(dtype=object),
            predictions,
            labels=evaluable_labels,
            average="macro",
            zero_division=0,
        )
    )
    per_class: list[dict[str, Any]] = []
    for class_index, label in enumerate(class_names):
        validation_support = int((validation_labels == label).sum())
        train_support = int((train_labels == label).sum())
        true_positive = int(matrix_values[class_index, class_index])
        recall = float(true_positive / validation_support) if validation_support else None
        included = label in evaluable_labels
        if validation_support < settings.min_class_eval_support:
            reason = (
                f"验证集仅 {validation_support} 条，低于最小评估支持 "
                f"{settings.min_class_eval_support}；不进入宏平均F1和逐类召回评估"
            )
        elif train_support == 0:
            reason = "训练集无该类样本，评估仅作诊断"
        else:
            reason = "验证支持数达到阈值，进入评估范围"
        per_class.append(
            {
                "class": label,
                "train_support": train_support,
                "validation_support": validation_support,
                "true_positive": true_positive,
                "recall": recall,
                "evaluation_status": "included" if included else "excluded_sparse",
                "reason": reason,
            }
        )

    return {
        "macro_f1": macro_f1,
        "evaluated_classes": evaluable_labels,
        "per_class_recall": {entry["class"]: entry["recall"] for entry in per_class},
        "per_class": per_class,
        "confusion_matrix": {
            "labels": class_names,
            "matrix": matrix_values.astype(int).tolist(),
        },
        "min_class_eval_support": settings.min_class_eval_support,
        "validation_row_count": len(split.test_indices),
        "ensemble": {
            "base_learners": ["random_forest", "gradient_boosting"],
            "combination": "mean_class_probability",
            "random_forest_trees": int(len(model.rf.estimators_)),
            "gradient_boosting_stages": int(len(model.gb.estimators_)),
            "class_weight": "balanced",
        },
    }

