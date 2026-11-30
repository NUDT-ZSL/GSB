from __future__ import annotations

import hashlib
import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .errors import BusinessError
from .io_utils import json_safe, write_json


DEFAULT_RANDOM_SEED = 20261201
DEFAULT_ENSEMBLE_SIZE = 24
DEFAULT_RIDGE_LAMBDA = 1.0


def _scaler(matrix: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    mean = matrix.mean(axis=0)
    scale = matrix.std(axis=0, ddof=0)
    scale = np.where(scale < 1e-12, 1.0, scale)
    return mean, scale


def _ridge_fit(
    matrix: np.ndarray,
    target: np.ndarray,
    mean: np.ndarray,
    scale: np.ndarray,
    ridge_lambda: float,
) -> tuple[np.ndarray, float]:
    standardised = (matrix - mean) / scale
    y_mean = float(target.mean())
    centred_target = target - y_mean
    gram = standardised.T @ standardised
    gram += ridge_lambda * np.eye(gram.shape[0])
    rhs = standardised.T @ centred_target
    try:
        coefficients = np.linalg.solve(gram, rhs)
    except np.linalg.LinAlgError:
        coefficients = np.linalg.lstsq(gram, rhs, rcond=None)[0]
    return coefficients, y_mean


def _member_predict(
    matrix: np.ndarray,
    member: dict[str, Any],
) -> np.ndarray:
    mean = np.asarray(member["scaler"]["mean"], dtype=float)
    scale = np.asarray(member["scaler"]["scale"], dtype=float)
    coefficients = np.asarray(member["coefficients"], dtype=float)
    standardised = (matrix - mean) / scale
    return standardised @ coefficients + float(member["intercept"])


def fit_regression_ensemble(
    matrix: np.ndarray,
    target: np.ndarray,
    feature_names: list[str],
    target_name: str,
    direction: str,
    n_members: int = DEFAULT_ENSEMBLE_SIZE,
    ridge_lambda: float = DEFAULT_RIDGE_LAMBDA,
    random_seed: int = DEFAULT_RANDOM_SEED,
) -> dict[str, Any]:
    if matrix.ndim != 2 or matrix.shape[1] != len(feature_names):
        raise BusinessError(
            "E_FEATURE_SCHEMA_MISMATCH",
            "训练矩阵维度与特征名不一致。",
            details={"matrix_shape": list(matrix.shape), "n_features": len(feature_names)},
        )
    if matrix.shape[0] < 8:
        raise BusinessError(
            "E_INSUFFICIENT_TRAINING_DATA",
            f"有效训练样本仅 {matrix.shape[0]} 个，少于最低要求 8 个。",
            details={"n_train": int(matrix.shape[0])},
        )
    if target.ndim != 1 or len(target) != matrix.shape[0]:
        raise BusinessError("E_INVALID_TARGET", "目标向量与训练矩阵行数不一致。")
    if not np.all(np.isfinite(matrix)):
        raise BusinessError("E_NONFINITE_FEATURE", "训练特征矩阵包含 NaN/无穷值。")
    if not np.all(np.isfinite(target)):
        raise BusinessError("E_INVALID_TARGET", "训练目标包含 NaN/无穷值。")

    global_mean, global_scale = _scaler(matrix)
    rng = np.random.default_rng(random_seed)
    members: list[dict[str, Any]] = []
    oob_squared_errors: list[float] = []

    for member_index in range(n_members):
        indices = rng.integers(0, matrix.shape[0], size=matrix.shape[0])
        member_matrix = matrix[indices]
        member_target = target[indices]
        member_mean, member_scale = _scaler(member_matrix)
        coefficients, intercept = _ridge_fit(
            member_matrix,
            member_target,
            member_mean,
            member_scale,
            ridge_lambda,
        )
        member = {
            "member_index": member_index,
            "bootstrap_indices": indices.tolist(),
            "scaler": {
                "mean": member_mean.tolist(),
                "scale": member_scale.tolist(),
            },
            "coefficients": coefficients.tolist(),
            "intercept": intercept,
        }
        members.append(member)

        oob_mask = np.ones(matrix.shape[0], dtype=bool)
        oob_mask[np.unique(indices)] = False
        if np.any(oob_mask):
            predictions = _member_predict(matrix[oob_mask], member)
            oob_squared_errors.extend(
                ((predictions - target[oob_mask]) ** 2).tolist()
            )

    oob_residual_std = (
        float(math.sqrt(float(np.mean(oob_squared_errors))))
        if oob_squared_errors
        else 0.0
    )
    fallback_predictions = np.mean(
        np.vstack([_member_predict(matrix, member) for member in members]), axis=0
    )
    train_rmse = float(np.sqrt(np.mean((fallback_predictions - target) ** 2)))
    if oob_residual_std <= 0.0:
        oob_residual_std = train_rmse

    applicability_indices = [
        index
        for index, name in enumerate(feature_names)
        if not name.startswith("graph_morgan_")
    ]
    applicability_matrix = matrix[:, applicability_indices]
    applicability_mean = global_mean[applicability_indices]
    applicability_scale = global_scale[applicability_indices]
    standardised_train = (
        applicability_matrix - applicability_mean
    ) / applicability_scale
    novelty_scores = np.sqrt(np.mean(standardised_train ** 2, axis=1))
    max_abs_z = np.max(np.abs(standardised_train), axis=1)
    novelty_threshold = (
        float(np.quantile(novelty_scores, 0.99)) if len(novelty_scores) >= 2 else float(novelty_scores.max())
    )
    max_abs_z_threshold = (
        float(np.quantile(max_abs_z, 0.99)) if len(max_abs_z) >= 2 else float(max_abs_z.max())
    )

    return {
        "schema_version": "1.0",
        "artifact_type": "molecular_property_ridge_ensemble",
        "target_name": target_name,
        "target_direction": direction,
        "feature_names": feature_names,
        "feature_scaler": {
            "mean": global_mean.tolist(),
            "scale": global_scale.tolist(),
        },
        "ensemble": {
            "method": "bootstrap_ridge",
            "n_members": n_members,
            "ridge_lambda": ridge_lambda,
            "random_seed": random_seed,
            "oob_residual_std": oob_residual_std,
            "train_rmse": train_rmse,
            "members": members,
        },
        "applicability_domain": {
            "feature_indices": applicability_indices,
            "feature_names": [feature_names[index] for index in applicability_indices],
            "novelty_score": "rms_z_score",
            "novelty_threshold_quantile_99": novelty_threshold,
            "max_abs_z_threshold_quantile_99": max_abs_z_threshold,
            "train_novelty_max": float(novelty_scores.max()),
            "train_max_abs_z": float(max_abs_z.max()),
        },
    }


def predict_with_ensemble(
    matrix: np.ndarray,
    model: dict[str, Any],
    ood_z_threshold: float = 3.0,
) -> dict[str, np.ndarray]:
    feature_names = model.get("feature_names")
    if not isinstance(feature_names, list):
        raise BusinessError("E_MODEL_INVALID", "模型缺少 feature_names。")
    if matrix.ndim != 2 or matrix.shape[1] != len(feature_names):
        raise BusinessError(
            "E_FEATURE_SCHEMA_MISMATCH",
            "当前特征向量维度与模型定义不一致。",
            details={"matrix_shape": list(matrix.shape), "model_features": len(feature_names)},
        )
    if not np.all(np.isfinite(matrix)):
        raise BusinessError("E_NONFINITE_FEATURE", "预测特征矩阵包含 NaN/无穷值。")

    members = model.get("ensemble", {}).get("members", [])
    if not members:
        raise BusinessError("E_MODEL_INVALID", "模型集成成员为空。")
    member_predictions = np.vstack([_member_predict(matrix, member) for member in members])
    prediction = member_predictions.mean(axis=0)
    model_std = member_predictions.std(axis=0, ddof=0) if len(members) > 1 else np.zeros_like(prediction)
    residual_std = float(model.get("ensemble", {}).get("oob_residual_std", 0.0))
    uncertainty = np.sqrt(model_std ** 2 + residual_std ** 2)

    scaler = model.get("feature_scaler", {})
    mean = np.asarray(scaler.get("mean", []), dtype=float)
    scale = np.asarray(scaler.get("scale", []), dtype=float)
    if mean.shape[0] != matrix.shape[1] or scale.shape[0] != matrix.shape[1]:
        raise BusinessError("E_MODEL_INVALID", "模型标准化统计量与特征维度不一致。")
    applicability_indices = model.get("applicability_domain", {}).get("feature_indices")
    if applicability_indices is None:
        applicability_indices = list(range(matrix.shape[1]))
    applicability_indices = [int(index) for index in applicability_indices]
    applicable_matrix = matrix[:, applicability_indices]
    applicable_mean = mean[applicability_indices]
    applicable_scale = scale[applicability_indices]
    standardised = (
        applicable_matrix - applicable_mean
    ) / np.where(applicable_scale < 1e-12, 1.0, applicable_scale)
    novelty = np.sqrt(np.mean(standardised ** 2, axis=1))
    max_abs_z = np.max(np.abs(standardised), axis=1)

    domain = model.get("applicability_domain", {})
    novelty_threshold = float(domain.get("novelty_threshold_quantile_99", 3.0))
    distribution_shift = (max_abs_z > float(ood_z_threshold)) | (novelty > novelty_threshold)
    return {
        "prediction": prediction,
        "model_std": model_std,
        "residual_std": np.full_like(prediction, residual_std),
        "uncertainty": uncertainty,
        "novelty_score": novelty,
        "max_abs_z": max_abs_z,
        "distribution_shift": distribution_shift.astype(bool),
    }


def regression_metrics(actual: np.ndarray, predicted: np.ndarray) -> dict[str, Any]:
    actual = np.asarray(actual, dtype=float)
    predicted = np.asarray(predicted, dtype=float)
    if actual.shape != predicted.shape:
        raise ValueError("actual and predicted shapes differ")
    n = int(actual.size)
    if n == 0:
        return {"n": 0, "rmse": None, "mae": None, "r2": None, "note": "empty"}
    errors = predicted - actual
    rmse = float(np.sqrt(np.mean(errors ** 2)))
    mae = float(np.mean(np.abs(errors)))
    ss_res = float(np.sum(errors ** 2))
    ss_tot = float(np.sum((actual - actual.mean()) ** 2))
    r2 = float(1.0 - ss_res / ss_tot) if ss_tot > 1e-12 else None
    return {
        "n": n,
        "rmse": rmse,
        "mae": mae,
        "r2": r2,
        "mean_actual": float(actual.mean()),
        "mean_prediction": float(predicted.mean()),
        "max_abs_error": float(np.max(np.abs(errors))),
        "r2_note": None if r2 is not None else "目标值方差为 0，R² 未定义。",
    }


def evaluate_model(
    model: dict[str, Any],
    matrices: dict[str, np.ndarray],
    targets: dict[str, np.ndarray],
    ood_z_threshold: float = 3.0,
) -> dict[str, Any]:
    results: dict[str, Any] = {}
    for split_name in ("validation", "holdout"):
        if split_name not in matrices or split_name not in targets:
            continue
        predicted = predict_with_ensemble(
            matrices[split_name], model, ood_z_threshold=ood_z_threshold
        )
        results[split_name] = {
            **regression_metrics(targets[split_name], predicted["prediction"]),
            "mean_uncertainty": float(np.mean(predicted["uncertainty"])) if len(predicted["uncertainty"]) else None,
            "distribution_shift_count": int(np.sum(predicted["distribution_shift"])) if len(predicted["distribution_shift"]) else 0,
        }
    return results


def detect_binary_class_balance(
    target: np.ndarray,
    min_class_fraction: float = 0.10,
) -> dict[str, Any]:
    values = np.asarray(target, dtype=float)
    binary = bool(values.size and np.all(np.isin(values, [0.0, 1.0])))
    if not binary:
        return {
            "is_binary": False,
            "positive_count": None,
            "negative_count": None,
            "positive_fraction": None,
            "extreme_imbalance": False,
        }
    positive_count = int(np.sum(values == 1.0))
    negative_count = int(np.sum(values == 0.0))
    positive_fraction = positive_count / values.size if values.size else 0.0
    minority_fraction = min(positive_fraction, 1.0 - positive_fraction)
    return {
        "is_binary": True,
        "positive_count": positive_count,
        "negative_count": negative_count,
        "positive_fraction": float(positive_fraction),
        "minority_fraction": float(minority_fraction),
        "extreme_imbalance": minority_fraction < min_class_fraction,
    }


def save_model(path: str | Path, model: dict[str, Any]) -> str:
    path = Path(path)
    write_json(path, model)
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    return digest


def load_model(path: str | Path) -> dict[str, Any]:
    path = Path(path)
    if not path.exists():
        raise BusinessError(
            "E_MODEL_NOT_FOUND",
            f"模型文件不存在：{path}",
            details={"path": str(path)},
        )
    try:
        model = json.loads(path.read_text(encoding="utf-8-sig"))
    except (json.JSONDecodeError, OSError) as exc:
        raise BusinessError(
            "E_MODEL_INVALID",
            f"模型文件无法读取：{exc}",
            details={"path": str(path)},
        ) from exc
    if not isinstance(model, dict) or model.get("artifact_type") != "molecular_property_ridge_ensemble":
        raise BusinessError("E_MODEL_INVALID", "模型文件类型不受支持。")
    required = ("feature_names", "feature_scaler", "ensemble", "target_direction")
    missing = [field for field in required if field not in model]
    if missing:
        raise BusinessError(
            "E_MODEL_INVALID",
            "模型缺少必要字段。",
            details={"missing_fields": missing},
        )
    return model


def model_fingerprint(model: dict[str, Any]) -> str:
    payload_model = {
        key: value for key, value in model.items() if key != "created_at"
    }
    payload = json.dumps(
        json_safe(payload_model),
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

