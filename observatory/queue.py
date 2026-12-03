"""Expert-review queue scoring and deterministic ordering."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from .config import Settings
from .data import normalize_label
from .modeling import EnsembleModel
from .reports import write_csv


def _percentile_rank(values: np.ndarray) -> np.ndarray:
    if len(values) == 0:
        return values
    series = pd.Series(values, dtype=float)
    ranked = series.rank(method="average", pct=True).to_numpy(dtype=float)
    return np.clip(ranked, 1.0 / len(values), 1.0)


def _class_centroid_distances(
    matrix: pd.DataFrame,
    model: EnsembleModel,
    labels: pd.Series,
    train_indices: list[int],
    scoring_indices: list[int],
) -> tuple[np.ndarray, np.ndarray]:
    train_matrix = matrix.loc[train_indices, model.selected_features].to_numpy(dtype=float)
    means = train_matrix.mean(axis=0)
    standard_deviations = train_matrix.std(axis=0, ddof=0)
    standard_deviations[standard_deviations == 0.0] = 1.0
    standardized_train = (train_matrix - means) / standard_deviations
    standardized_score = (
        matrix.loc[scoring_indices, model.selected_features].to_numpy(dtype=float) - means
    ) / standard_deviations

    centroids: list[np.ndarray] = []
    train_labels = labels.loc[train_indices].map(normalize_label).to_numpy(dtype=object)
    for class_name in model.class_names:
        class_rows = standardized_train[train_labels == class_name]
        if len(class_rows):
            centroids.append(class_rows.mean(axis=0))
    if not centroids:
        return np.zeros(len(scoring_indices), dtype=float), np.zeros(len(scoring_indices), dtype=float)
    centroid_matrix = np.vstack(centroids)
    distances = np.linalg.norm(
        standardized_score[:, None, :] - centroid_matrix[None, :, :],
        axis=2,
    )
    sorted_distances = np.sort(distances, axis=1)
    nearest = sorted_distances[:, 0]
    second = sorted_distances[:, 1] if sorted_distances.shape[1] > 1 else sorted_distances[:, 0]
    return nearest, second


def score_review_queue(
    frame: pd.DataFrame,
    matrix: pd.DataFrame,
    model: EnsembleModel,
    train_indices: list[int],
    settings: Settings,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Score all un-reviewed observations and return full scores plus the dispatch queue."""

    scoring_indices = frame.index[frame["reviewed"] == 0].tolist()
    if not scoring_indices:
        empty = pd.DataFrame(
            columns=[
                "global_rank",
                "observation_id",
                "rank",
                "predicted_label",
                "confidence",
                "priority_score",
                "review_reason",
                "reason_codes",
            ]
        )
        return empty.copy(), empty.copy()

    scoring_frame = frame.loc[scoring_indices].copy()
    scoring_matrix = matrix.loc[scoring_indices]
    rf_probability, gb_probability = model.base_probabilities(scoring_matrix)
    ensemble_probability = (rf_probability + gb_probability) / 2.0
    class_count = len(model.class_names)
    model_disagreement = 0.5 * np.abs(rf_probability - gb_probability).sum(axis=1)
    confidence = ensemble_probability.max(axis=1)
    probabilities_clipped = np.clip(ensemble_probability, 1e-12, 1.0)
    entropy = -(probabilities_clipped * np.log(probabilities_clipped)).sum(axis=1)
    entropy = entropy / np.log(max(class_count, 2))
    predicted_indices = np.argmax(ensemble_probability, axis=1)
    predicted_labels = [model.class_names[int(index)] for index in predicted_indices]

    nearest_distance, second_distance = _class_centroid_distances(
        matrix,
        model,
        frame["current_label"],
        train_indices,
        scoring_indices,
    )
    typicality = _percentile_rank(-nearest_distance)
    representation_risk = 1.0 - typicality
    centroid_margin = second_distance - nearest_distance
    disagreement_degree = scoring_frame["disagreement_degree"].to_numpy(dtype=float)
    conflict_flag = scoring_frame["disagreement_flag"].to_numpy(dtype=int)

    uncertainty = 0.5 * entropy + 0.5 * (1.0 - confidence)
    priority_score = (
        0.40 * entropy
        + 0.20 * model_disagreement
        + 0.15 * representation_risk
        + 0.25 * (1.0 - confidence)
        + settings.conflict_boost * disagreement_degree
    )

    reasons: list[str] = []
    reason_codes: list[str] = []
    for position, observation_id in enumerate(scoring_frame["observation_id"].tolist()):
        row_reasons: list[str] = []
        row_codes: list[str] = []
        if conflict_flag[position]:
            agreement = float(scoring_frame.iloc[position]["annotation_agreement_ratio"])
            row_reasons.append(f"志愿者标注相反，一致比例 {agreement:.2f}")
            row_codes.append("label_conflict")
        if disagreement_degree[position] >= 0.25:
            row_reasons.append(f"标注分歧度 {disagreement_degree[position]:.2f}")
            row_codes.append("high_label_disagreement")
        if entropy[position] >= 0.45:
            row_reasons.append(f"集成类别概率熵 {entropy[position]:.2f} 偏高")
            row_codes.append("high_ensemble_entropy")
        if model_disagreement[position] >= 0.12:
            row_reasons.append(f"基学习器概率分歧 {model_disagreement[position]:.2f}")
            row_codes.append("base_model_disagreement")
        if confidence[position] <= 0.60:
            row_reasons.append(f"集成置信度仅 {confidence[position]:.2f}")
            row_codes.append("low_confidence")
        if representation_risk[position] >= 0.75:
            row_reasons.append(
                f"特征空间代表性较弱，距最近类中心 {nearest_distance[position]:.2f} 个标准差"
            )
            row_codes.append("weak_feature_representativeness")
        if not row_reasons:
            row_reasons.append("纳入常规优先复核候选")
            row_codes.append("routine_priority")
        reasons.append("；".join(row_reasons))
        reason_codes.append("|".join(row_codes))

    scored = pd.DataFrame(
        {
            "observation_id": scoring_frame["observation_id"].to_numpy(),
            "uploaded_at": scoring_frame["uploaded_at"].to_numpy(),
            "station": scoring_frame["station"].to_numpy(),
            "label_source": scoring_frame["label_source"].to_numpy(),
            "device_type": scoring_frame["device_type"].to_numpy(),
            "current_label": scoring_frame["current_label"].to_numpy(),
            "predicted_label": predicted_labels,
            "confidence": confidence,
            "ensemble_entropy": entropy,
            "model_disagreement": model_disagreement,
            "uncertainty": uncertainty,
            "representativeness": typicality,
            "representation_risk": representation_risk,
            "nearest_centroid_distance": nearest_distance,
            "centroid_margin": centroid_margin,
            "annotation_agreement_ratio": scoring_frame["annotation_agreement_ratio"].to_numpy(),
            "disagreement_flag": conflict_flag,
            "disagreement_degree": disagreement_degree,
            "priority_score": priority_score,
            "review_reason": reasons,
            "reason_codes": reason_codes,
        }
    )
    scored["__conflict_priority"] = (scored["disagreement_flag"] > 0).astype(int)
    scored = scored.sort_values(
        ["__conflict_priority", "priority_score", "observation_id"],
        ascending=[False, False, True],
        kind="mergesort",
    ).reset_index(drop=True)
    scored["global_rank"] = np.arange(1, len(scored) + 1, dtype=int)
    scored = scored.drop(columns=["__conflict_priority"])
    queue = scored.head(settings.queue_size).copy()
    queue["rank"] = np.arange(1, len(queue) + 1, dtype=int)
    queue = queue[
        [
            "global_rank",
            "rank",
            "observation_id",
            "uploaded_at",
            "station",
            "label_source",
            "device_type",
            "current_label",
            "predicted_label",
            "confidence",
            "ensemble_entropy",
            "model_disagreement",
            "uncertainty",
            "representativeness",
            "representation_risk",
            "nearest_centroid_distance",
            "centroid_margin",
            "annotation_agreement_ratio",
            "disagreement_flag",
            "disagreement_degree",
            "priority_score",
            "reason_codes",
            "review_reason",
        ]
    ]
    return scored, queue


def write_queue_reports(
    queue: pd.DataFrame,
    scored: pd.DataFrame,
    reports_dir: str | Path,
    prefix: str = "queue",
) -> dict[str, str]:
    output_dir = Path(reports_dir)
    queue_path = write_csv(f"{output_dir}/{prefix}.csv", queue)
    scored_path = write_csv(f"{output_dir}/{prefix}_all_scores.csv", scored)
    return {"queue_csv": str(queue_path), "all_scores_csv": str(scored_path)}


def queue_summary(queue: pd.DataFrame, scored: pd.DataFrame) -> dict[str, Any]:
    return {
        "unreviewed_rows": int(len(scored)),
        "queue_rows": int(len(queue)),
        "queue_conflict_rows": int(queue["disagreement_flag"].sum()) if len(queue) else 0,
        "top_observation_id": str(queue.iloc[0]["observation_id"]) if len(queue) else None,
        "top_priority_score": float(queue.iloc[0]["priority_score"]) if len(queue) else None,
    }

