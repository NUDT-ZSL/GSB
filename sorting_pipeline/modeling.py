from __future__ import annotations

from collections import defaultdict
from pathlib import Path
from typing import Any

import numpy as np
from sklearn.ensemble import GradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import accuracy_score, log_loss
from sklearn.pipeline import Pipeline
from sklearn.preprocessing import StandardScaler

from .config import class_order, feature_columns
from .io_utils import probability_columns, write_csv, write_json


MODEL_KEYS = ["logistic_regression", "gradient_boosting", "random_forest"]
MODEL_SHORT_NAMES = {
    "logistic_regression": "lr",
    "gradient_boosting": "gbt",
    "random_forest": "rf",
}


def _aligned_probability(
    model: Any,
    matrix: np.ndarray,
    all_codes: np.ndarray,
) -> np.ndarray:
    raw = np.asarray(model.predict_proba(matrix), dtype=float)
    aligned = np.zeros((len(matrix), len(all_codes)), dtype=float)
    model_codes = np.asarray(getattr(model, "classes_", []), dtype=int)
    if len(model_codes) == 0:
        # Pipeline exposes classes_ on its final estimator in supported sklearn versions.
        model_codes = np.asarray(model.steps[-1][1].classes_, dtype=int)
    for raw_index, code in enumerate(model_codes):
        aligned[:, int(np.where(all_codes == code)[0][0])] = raw[:, raw_index]
    row_sums = aligned.sum(axis=1, keepdims=True)
    row_sums[row_sums <= 1e-15] = 1.0
    return aligned / row_sums


def build_model_registry(config: dict[str, Any]) -> dict[str, Any]:
    seed = int(config["seed"])
    model_config = config["models"]
    lr_config = model_config["logistic_regression"]
    gbt_config = model_config["gradient_boosting"]
    rf_config = model_config["random_forest"]
    return {
        "logistic_regression": Pipeline(
            [
                ("scale", StandardScaler()),
                (
                    "model",
                    LogisticRegression(
                        max_iter=int(lr_config["max_iter"]),
                        C=float(lr_config["C"]),
                        random_state=seed,
                    ),
                ),
            ]
        ),
        "gradient_boosting": GradientBoostingClassifier(
            n_estimators=int(gbt_config["n_estimators"]),
            learning_rate=float(gbt_config["learning_rate"]),
            max_depth=int(gbt_config["max_depth"]),
            min_samples_leaf=int(gbt_config["min_samples_leaf"]),
            random_state=seed + 1,
        ),
        "random_forest": RandomForestClassifier(
            n_estimators=int(rf_config["n_estimators"]),
            max_depth=int(rf_config["max_depth"]),
            min_samples_leaf=int(rf_config["min_samples_leaf"]),
            max_features=rf_config["max_features"],
            random_state=seed + 2,
            n_jobs=1,
        ),
    }


def _new_registry(config: dict[str, Any]) -> dict[str, Any]:
    return build_model_registry(config)


def train_and_predict(
    config: dict[str, Any],
    output_dir: Path,
    normalized_rows: list[dict[str, Any]],
) -> dict[str, Any]:
    labels = class_order(config)
    all_codes = np.arange(len(labels), dtype=int)
    feature_names = feature_columns(config)
    z_columns = [f"{name}_z" for name in feature_names]
    matrix = np.asarray([[float(row[name]) for name in z_columns] for row in normalized_rows], dtype=float)
    y_all = np.asarray([int(row["material_code"]) for row in normalized_rows], dtype=int)

    fold_assignments: dict[int, list[int]] = defaultdict(list)
    train_indices: list[int] = []
    calibration_indices: list[int] = []
    evaluation_indices: list[int] = []
    for index, row in enumerate(normalized_rows):
        role = row["split_role"]
        if role == "train":
            train_indices.append(index)
            fold_assignments[int(row["cv_fold"])].append(index)
        elif role == "calibration":
            calibration_indices.append(index)
        elif role == "evaluation":
            evaluation_indices.append(index)

    train_indices_array = np.asarray(train_indices, dtype=int)
    folds = sorted(fold_assignments)
    if len(folds) < 2:
        raise ValueError("Grouped cross-validation needs at least two validation folds")

    probability_by_model: dict[str, np.ndarray] = {
        key: np.zeros((len(normalized_rows), len(labels)), dtype=float) for key in MODEL_KEYS
    }
    training_scope: dict[int, str] = {}

    for fold in folds:
        validation_indices = np.asarray(fold_assignments[fold], dtype=int)
        fit_indices = np.asarray(
            [
                index
                for index in train_indices
                if int(normalized_rows[index]["cv_fold"]) != fold
            ],
            dtype=int,
        )
        if len(fit_indices) == 0:
            raise ValueError(f"Fold {fold} has no training samples")
        fit_batches = {normalized_rows[index]["source_batch"] for index in fit_indices}
        validation_batches = {normalized_rows[index]["source_batch"] for index in validation_indices}
        if fit_batches & validation_batches:
            raise AssertionError("Grouped CV leaked a validation batch into the training fold")

        registry = _new_registry(config)
        for key, model in registry.items():
            model.fit(matrix[fit_indices], y_all[fit_indices])
            probability_by_model[key][validation_indices] = _aligned_probability(
                model, matrix[validation_indices], all_codes
            )
        for index in validation_indices:
            training_scope[int(index)] = f"group_cv_fold_{fold}_oof"

    external_indices = calibration_indices + evaluation_indices
    if external_indices:
        external_matrix_indices = np.asarray(external_indices, dtype=int)
        registry = _new_registry(config)
        for key, model in registry.items():
            model.fit(matrix[train_indices_array], y_all[train_indices_array])
            probability_by_model[key][external_matrix_indices] = _aligned_probability(
                model, matrix[external_matrix_indices], all_codes
            )
        for index in external_indices:
            training_scope[int(index)] = "fit_on_all_training_batches"

    ensemble_probability = np.mean(
        np.stack([probability_by_model[key] for key in MODEL_KEYS], axis=0), axis=0
    )

    probability_rows: list[dict[str, Any]] = []
    divergence_rows: list[dict[str, Any]] = []
    model_predictions: dict[str, np.ndarray] = {}
    model_top_probabilities: dict[str, np.ndarray] = {}
    for key in MODEL_KEYS:
        model_predictions[key] = np.argmax(probability_by_model[key], axis=1)
        model_top_probabilities[key] = np.max(probability_by_model[key], axis=1)
    ensemble_prediction = np.argmax(ensemble_probability, axis=1)
    ensemble_top_probability = np.max(ensemble_probability, axis=1)

    for index, row in enumerate(normalized_rows):
        predicted_by_model = [int(model_predictions[key][index]) for key in MODEL_KEYS]
        final_code = int(ensemble_prediction[index])
        label_disagreements = sum(
            int(predicted_code != final_code) for predicted_code in predicted_by_model
        )
        max_class_probabilities = [
            float(probability_by_model[key][index, final_code]) for key in MODEL_KEYS
        ]
        max_probability_spread = max(max_class_probabilities) - min(
            max_class_probabilities
        )
        top_values = [float(model_top_probabilities[key][index]) for key in MODEL_KEYS]
        top_probability_spread = max(top_values) - min(top_values)
        divergence_score = max_probability_spread + label_disagreements / 3.0

        probability_row: dict[str, Any] = {
            "component_id": row["component_id"],
            "source_batch": row["source_batch"],
            "split_role": row["split_role"],
            "cv_fold": int(row["cv_fold"]),
            "training_scope": training_scope.get(index, ""),
            "material_code": int(row["material_code"]),
            "material_label": row["material_label"],
            "true_label": row["material_label"],
            "boundary_flag": bool(row["boundary_flag"]),
            "scenario": row["scenario"],
            "case_type": row["case_type"],
        }
        for key in MODEL_KEYS:
            short = MODEL_SHORT_NAMES[key]
            for label_index, label in enumerate(labels):
                probability_row[f"p_{short}_{label}"] = float(
                    probability_by_model[key][index, label_index]
                )
            probability_row[f"pred_{short}"] = labels[int(model_predictions[key][index])]
            probability_row[f"max_prob_{short}"] = float(model_top_probabilities[key][index])
        for label_index, label in enumerate(labels):
            probability_row[f"p_ensemble_{label}"] = float(ensemble_probability[index, label_index])
        probability_row["pred_ensemble"] = labels[int(ensemble_prediction[index])]
        probability_row["max_prob_ensemble"] = float(ensemble_top_probability[index])
        probability_rows.append(probability_row)

        divergence_rows.append(
            {
                "component_id": row["component_id"],
                "source_batch": row["source_batch"],
                "split_role": row["split_role"],
                "pred_lr": labels[int(model_predictions["logistic_regression"][index])],
                "pred_gbt": labels[int(model_predictions["gradient_boosting"][index])],
                "pred_rf": labels[int(model_predictions["random_forest"][index])],
                "pred_ensemble": labels[int(ensemble_prediction[index])],
                "max_prob_lr": float(model_top_probabilities["logistic_regression"][index]),
                "max_prob_gbt": float(model_top_probabilities["gradient_boosting"][index]),
                "max_prob_rf": float(model_top_probabilities["random_forest"][index]),
                "max_prob_spread": float(max_probability_spread),
                "top_probability_spread": float(top_probability_spread),
                "ensemble_label_prob_lr": max_class_probabilities[0],
                "ensemble_label_prob_gbt": max_class_probabilities[1],
                "ensemble_label_prob_rf": max_class_probabilities[2],
                "label_disagreement_count": int(label_disagreements),
                "label_disagreement_fraction": float(label_disagreements / 3.0),
                "divergence_score": float(divergence_score),
                "divergence_formula": (
                    "spread of three models' probabilities on the ensemble label + "
                    "models disagreeing with the ensemble label / 3"
                ),
            }
        )

    probability_fieldnames = list(probability_rows[0].keys())
    write_csv(output_dir / "probability_table.csv", probability_rows, fieldnames=probability_fieldnames)
    write_csv(output_dir / "divergence.csv", divergence_rows)

    train_truth = y_all[train_indices_array]
    train_pred = ensemble_prediction[train_indices_array]
    diagnostics = {
        "ensemble_accuracy_train_oof": float(accuracy_score(train_truth, train_pred)),
        "ensemble_log_loss_train_oof": float(
            log_loss(train_truth, ensemble_probability[train_indices_array], labels=all_codes)
        ),
        "model_train_oof_accuracy": {
            MODEL_SHORT_NAMES[key]: float(
                accuracy_score(train_truth, model_predictions[key][train_indices_array])
            )
            for key in MODEL_KEYS
        },
        "label_disagreement_histogram": {
            str(count): int(
                sum(row["label_disagreement_count"] == count for row in divergence_rows)
            )
            for count in range(4)
        },
        "grouped_cv": {
            "fold_count": len(folds),
            "training_batches": sorted(
                {row["source_batch"] for row in normalized_rows if row["split_role"] == "train"}
            ),
            "calibration_batches": sorted(
                {row["source_batch"] for row in normalized_rows if row["split_role"] == "calibration"}
            ),
            "evaluation_batches": sorted(
                {row["source_batch"] for row in normalized_rows if row["split_role"] == "evaluation"}
            ),
            "batch_disjoint": True,
            "same_component_in_fold_train_and_validation": False,
        },
    }
    write_json(output_dir / "model_diagnostics.json", diagnostics)
    return {
        "probability_rows": probability_rows,
        "divergence_rows": divergence_rows,
        "diagnostics": diagnostics,
    }
