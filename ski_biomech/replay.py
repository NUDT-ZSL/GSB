from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import numpy as np

from .database import AnalysisDB
from .kernels import kernel_knn_predict, kernel_matrix
from .records import SamplePrediction
from .transforms import FoldTransform


@dataclass
class ReplayArtifact:
    batch_id: str
    config_id: str
    family: str
    params: dict[str, Any]
    knn_k: int
    transform: FoldTransform
    X_ref: np.ndarray
    ref_ids: list[str]
    ref_actions: np.ndarray
    ref_grades: np.ndarray
    feature_names: list[str]
    reference_npz_path: Path


def load_replay_artifact(db: AnalysisDB, batch_id: str) -> ReplayArtifact:
    row = db.get_selected_config(batch_id)
    if row is None:
        raise ValueError(f"批次 {batch_id} 没有选定核配置记录")
    path = Path(row["reference_npz_path"])
    if not path.is_absolute():
        from .config import ROOT

        path = ROOT / path
    if not path.exists():
        raise FileNotFoundError(f"重放参考矩阵不存在: {path}")
    with np.load(path, allow_pickle=False) as npz:
        transform = FoldTransform(
            scaler_mean=npz["scaler_mean"],
            scaler_scale=npz["scaler_scale"],
            pca_mean=npz["pca_mean"],
            components=npz["components"],
            explained_variance=npz["explained_variance"],
            n_components=int(npz["n_components"]),
            whiten_scale=(
                npz["whiten_scale"] if npz["whiten_scale"].size > 0 else None
            ),
        )
        params = json.loads(str(npz["kernel_params_json"]))
        config_id = str(npz["config_id"])
        family = str(npz["family"])
        X_ref = npz["X_ref"]
        ref_ids = [str(v) for v in npz["ref_ids"]]
        ref_actions = np.asarray([str(v) for v in npz["ref_actions"]])
        ref_grades = np.asarray([str(v) for v in npz["ref_grades"]])
        feature_names = [str(v) for v in npz["feature_names"]]
    return ReplayArtifact(
        batch_id=batch_id,
        config_id=config_id,
        family=family,
        params=params,
        knn_k=int(row["knn_k"]),
        transform=transform,
        X_ref=X_ref,
        ref_ids=ref_ids,
        ref_actions=ref_actions,
        ref_grades=ref_grades,
        feature_names=feature_names,
        reference_npz_path=path,
    )


def score_raw_features(
    artifact: ReplayArtifact, X_raw: np.ndarray
) -> list[SamplePrediction]:
    X_query = artifact.transform.transform(X_raw)
    K = kernel_matrix(X_query, artifact.X_ref, artifact.family, artifact.params)
    neighbors = kernel_knn_predict(
        K, artifact.ref_actions, artifact.ref_grades, artifact.knn_k
    )
    predictions: list[SamplePrediction] = []
    for q, result in enumerate(neighbors):
        neighbor_positions = result.neighbor_positions
        predictions.append(
            SamplePrediction(
                batch_id=artifact.batch_id,
                fold=-1,
                config_id=artifact.config_id,
                family=artifact.family,
                sample_id=f"REPLAY-{q + 1:04d}",
                row_index=q,
                true_action="",
                true_grade="",
                pred_action=result.pred_action,
                pred_grade=result.pred_grade,
                neighbor_ids=[artifact.ref_ids[i] for i in neighbor_positions],
                neighbor_sims=[float(v) for v in result.similarities],
                neighbor_actions=[str(v) for v in result.neighbor_action],
                neighbor_grades=[str(v) for v in result.neighbor_grade],
                grade_votes=result.grade_votes,
                action_votes=result.action_votes,
            )
        )
    return predictions
