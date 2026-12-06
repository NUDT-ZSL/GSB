from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable

import numpy as np
from sklearn.model_selection import StratifiedKFold

from .config import Config, now_iso
from .database import AnalysisDB
from .diagnosis import diagnose_error, select_focus_sample
from .generator import Dataset
from .kernels import build_grid, kernel_knn_predict, kernel_matrix, resolve_params
from .records import (
    SamplePrediction,
    build_evidence_rows,
    consensus_map,
    distribution,
    serialize_prediction_rows,
)
from .replay import score_raw_features
from .selection import ConfigMetrics, build_metrics, choose_family_champions, select_global_kernel
from .transforms import FoldTransform


@dataclass
class FoldCache:
    fold: int
    train_idx: np.ndarray
    val_idx: np.ndarray
    train_ids: list[str]
    val_ids: list[str]
    transform: FoldTransform
    X_train: np.ndarray
    X_val: np.ndarray


@dataclass
class RunResult:
    batch_id: str
    dataset: Dataset
    created_at: str
    config_snapshot: dict[str, Any]
    split_rows: list[dict[str, Any]]
    metrics: dict[str, ConfigMetrics]
    champions: dict[str, ConfigMetrics]
    selection: Any
    champion_preds: dict[str, list[SamplePrediction]]
    error_details: list[dict[str, Any]]
    misclass_rows: list[dict[str, Any]]
    focus: dict[str, Any] | None
    replay_summary: dict[str, Any]
    paths: dict[str, Path]
    accuracy_db_rows: list[dict[str, Any]] = field(default_factory=list)


def npz_key(config_id: str) -> str:
    return config_id.replace(":", "_").replace(".", "p").replace("-", "_")


def _save_samples_npz(path: Path, dataset: Dataset, source_config_json: str) -> None:
    payload: dict[str, Any] = dict(
        X=dataset.X,
        sample_ids=np.asarray(dataset.sample_ids),
        actions=dataset.actions,
        grades=dataset.grades,
        feature_names=np.asarray(dataset.feature_names),
        feature_blocks=dataset.feature_blocks,
        source_config_json=np.asarray(source_config_json),
        seed=np.asarray(dataset.seed),
    )
    for key, value in dataset.latent.items():
        if isinstance(value, np.ndarray) and value.shape[0] == dataset.n_samples:
            payload[f"latent_{key}"] = value
    np.savez_compressed(path, **payload)


def _euclidean_grade_dist(fold_cache: FoldCache, query_row_in_val: int, k: int, grades: np.ndarray) -> dict[str, int]:
    q = fold_cache.X_val[query_row_in_val : query_row_in_val + 1]
    sq = ((q - fold_cache.X_train) ** 2).sum(axis=1)
    order = np.argsort(sq, kind="stable")[:k]
    return distribution([str(g) for g in grades[fold_cache.train_idx[order]]])


def run_dataset(
    *,
    db: AnalysisDB,
    cfg: Config,
    dataset: Dataset,
    batch_id: str,
    artifact_root: Path,
    fresh_fn: Callable[[int, int], Dataset] | None = None,
) -> RunResult:
    created_at = now_iso()
    batch_dir = artifact_root / batch_id
    data_dir = batch_dir / "data"
    matrix_dir = batch_dir / "matrices"
    reference_dir = batch_dir / "reference"
    for directory in (data_dir, matrix_dir, reference_dir):
        directory.mkdir(parents=True, exist_ok=True)

    source_config_json = json.dumps(dataset.source_config, ensure_ascii=False)
    snapshot = {
        "pipeline": {
            "cv_splits": cfg.cv_splits,
            "knn_k": cfg.knn_k,
            "pca_components": cfg.pca_components if dataset.kind == "biomech" else cfg.synthetic_pca_components,
            "pca_whiten": bool(cfg.pca_whiten),
            "accuracy_tie_threshold": cfg.accuracy_tie_threshold,
            "rbf_gamma_scales": list(cfg.rbf_gamma_scales),
            "poly_degrees": list(cfg.poly_degrees),
            "poly_coef0": cfg.poly_coef0,
            "classification": "kernel-similarity top-k weighted vote (class score=sum of kernel similarities; stable descending order)",
        },
        "dataset": dataset.source_config,
    }
    snapshot_json = json.dumps(snapshot, ensure_ascii=False, sort_keys=True)
    snapshot_hash = hashlib.sha256(snapshot_json.encode("utf-8")).hexdigest()[:10]
    pca_components = int(snapshot["pipeline"]["pca_components"])

    db.create_batch(
        {
            "batch_id": batch_id,
            "created_at": created_at,
            "dataset_kind": dataset.kind,
            "dataset_name": dataset.name,
            "seed": dataset.seed,
            "n_samples": dataset.n_samples,
            "n_features": dataset.n_features,
            "config_hash": snapshot_hash,
            "config_json": snapshot_json,
            "cv_splits": cfg.cv_splits,
            "knn_k": cfg.knn_k,
            "pca_components": pca_components,
            "artifact_dir": str(batch_dir),
        }
    )
    db.insert_samples(
        batch_id,
        dataset.sample_ids,
        [str(a) for a in dataset.actions],
        [str(g) for g in dataset.grades],
        source_config_json,
    )
    samples_npz_path = data_dir / f"{batch_id}_samples.npz"
    _save_samples_npz(samples_npz_path, dataset, source_config_json)

    strata = np.asarray([f"{a}|{g}" for a, g in zip(dataset.actions, dataset.grades)])
    stratum_counts = {s: int((strata == s).sum()) for s in np.unique(strata)}
    min_stratum = min(stratum_counts.values())
    if min_stratum < cfg.cv_splits:
        raise ValueError(
            f"每个动作类别×档位分层至少需要 {cfg.cv_splits} 个样本才能做 {cfg.cv_splits} 折分层 CV；"
            f"当前最小分层仅 {min_stratum} 个（{stratum_counts}），请增大 n_samples 或减小 cv_splits。"
        )
    skf = StratifiedKFold(n_splits=cfg.cv_splits, shuffle=True, random_state=dataset.seed)
    split_rows: list[dict[str, Any]] = []
    fold_caches: list[FoldCache] = []
    for fold, (train_idx, val_idx) in enumerate(skf.split(dataset.X, strata)):
        train_idx = np.asarray(train_idx)
        val_idx = np.asarray(val_idx)
        split_rows.append(
            {
                "fold": fold,
                "train_indices": [int(i) for i in train_idx],
                "val_indices": [int(i) for i in val_idx],
                "train_ids": [dataset.sample_ids[i] for i in train_idx],
                "val_ids": [dataset.sample_ids[i] for i in val_idx],
            }
        )
        transform = FoldTransform.fit(
            dataset.X[train_idx], pca_components, whiten=bool(cfg.pca_whiten)
        )
        X_train = transform.transform(dataset.X[train_idx])
        X_val = transform.transform(dataset.X[val_idx])
        fold_caches.append(
            FoldCache(
                fold=fold,
                train_idx=train_idx,
                val_idx=val_idx,
                train_ids=[dataset.sample_ids[i] for i in train_idx],
                val_ids=[dataset.sample_ids[i] for i in val_idx],
                transform=transform,
                X_train=X_train,
                X_val=X_val,
            )
        )
    db.insert_splits(batch_id, split_rows, stratify_key="action_category|grade")

    grid = build_grid(cfg)
    fold_records: dict[str, list[dict[str, Any]]] = {spec.config_id: [] for spec in grid}
    all_preds: dict[str, list[SamplePrediction]] = {spec.config_id: [] for spec in grid}

    for fold_cache in fold_caches:
        fold = fold_cache.fold
        for spec in grid:
            params = resolve_params(spec, fold_cache.X_train)
            K_val_train = kernel_matrix(fold_cache.X_val, fold_cache.X_train, spec.family, params)
            neighbors = kernel_knn_predict(
                K_val_train,
                dataset.actions[fold_cache.train_idx],
                dataset.grades[fold_cache.train_idx],
                cfg.knn_k,
            )
            correct_action = 0
            correct_grade = 0
            for q, result in enumerate(neighbors):
                global_val_row = int(fold_cache.val_idx[q])
                query_id = dataset.sample_ids[global_val_row]
                true_action = str(dataset.actions[global_val_row])
                true_grade = str(dataset.grades[global_val_row])
                neighbor_global = fold_cache.train_idx[result.neighbor_positions]
                pred = SamplePrediction(
                    batch_id=batch_id,
                    fold=fold,
                    config_id=spec.config_id,
                    family=spec.family,
                    sample_id=query_id,
                    row_index=global_val_row,
                    true_action=true_action,
                    true_grade=true_grade,
                    pred_action=result.pred_action,
                    pred_grade=result.pred_grade,
                    neighbor_ids=[dataset.sample_ids[int(i)] for i in neighbor_global],
                    neighbor_sims=[float(v) for v in result.similarities],
                    neighbor_actions=[str(v) for v in result.neighbor_action],
                    neighbor_grades=[str(v) for v in result.neighbor_grade],
                    grade_votes=result.grade_votes,
                    action_votes=result.action_votes,
                    grade_weighted=result.grade_weighted,
                    action_weighted=result.action_weighted,
                )
                all_preds[spec.config_id].append(pred)
                correct_action += int(pred.action_correct)
                correct_grade += int(pred.grade_correct)
            n_val = len(neighbors)
            fold_records[spec.config_id].append(
                {
                    "fold": fold,
                    "n_val": n_val,
                    "correct_action": correct_action,
                    "correct_grade": correct_grade,
                    "action_acc": correct_action / n_val,
                    "grade_acc": correct_grade / n_val,
                }
            )

    metrics: dict[str, ConfigMetrics] = {
        spec.config_id: build_metrics(spec, fold_records[spec.config_id]) for spec in grid
    }
    champions = choose_family_champions(metrics)
    selection = select_global_kernel(champions, cfg.accuracy_tie_threshold)
    winner_cid = selection.winner_config_id
    champion_cids = {m.spec.config_id for m in champions.values()}

    accuracy_db_rows: list[dict[str, Any]] = []
    for spec in grid:
        records = fold_records[spec.config_id]
        for rec in records:
            accuracy_db_rows.append(
                {
                    "batch_id": batch_id,
                    "config_id": spec.config_id,
                    "family": spec.family,
                    "label": spec.label,
                    "params": spec.params,
                    "fold": rec["fold"],
                    "n_val": rec["n_val"],
                    "correct_action": rec["correct_action"],
                    "correct_grade": rec["correct_grade"],
                    "action_acc": rec["action_acc"],
                    "grade_acc": rec["grade_acc"],
                }
            )
        total_val = sum(r["n_val"] for r in records)
        ca = sum(r["correct_action"] for r in records)
        cg = sum(r["correct_grade"] for r in records)
        accuracy_db_rows.append(
            {
                "batch_id": batch_id,
                "config_id": spec.config_id,
                "family": spec.family,
                "label": spec.label,
                "params": spec.params,
                "fold": -1,
                "n_val": total_val,
                "correct_action": ca,
                "correct_grade": cg,
                "action_acc": ca / total_val,
                "grade_acc": cg / total_val,
            }
        )
    db.insert_accuracy(accuracy_db_rows)

    selection_rows = []
    for family, metric in champions.items():
        row = metric.as_selection_row(batch_id, cfg.accuracy_tie_threshold)
        row["is_family_champion"] = 1
        row["selected"] = int(metric.spec.config_id == winner_cid)
        row["selection_reason"] = selection.reason
        selection_rows.append(row)
    db.insert_selection_rows(selection_rows)
    db.complete_batch(
        batch_id,
        {
            "config_id": winner_cid,
            "family": selection.winner_family,
            "params": selection.winner.spec.params,
            "score": selection.winner.pooled_combined,
            "reason": selection.reason,
        },
    )

    champion_preds: dict[str, list[SamplePrediction]] = {
        cid: all_preds[cid] for cid in champion_cids
    }
    consensus = consensus_map(champion_preds)

    for cid, preds in champion_preds.items():
        db.insert_predictions(serialize_prediction_rows(batch_id, preds))
        db.insert_evidence(build_evidence_rows(batch_id, preds))

    misclass_rows: list[dict[str, Any]] = []
    error_details: list[dict[str, Any]] = []
    for cid, preds in champion_preds.items():
        for pred in preds:
            if pred.grade_correct and pred.action_correct:
                continue
            fold_cache = fold_caches[pred.fold]
            q_pos = fold_cache.val_ids.index(pred.sample_id)
            euclid_dist = _euclidean_grade_dist(
                fold_cache, q_pos, cfg.knn_k, dataset.grades
            )
            diagnosis = diagnose_error(pred, consensus, euclid_dist)
            row = {
                "batch_id": batch_id,
                "config_id": cid,
                "family": pred.family,
                "fold": pred.fold,
                "sample_id": pred.sample_id,
                "row_index": pred.row_index,
                "true_action": pred.true_action,
                "true_grade": pred.true_grade,
                "pred_action": pred.pred_action,
                "pred_grade": pred.pred_grade,
                "error_scope": diagnosis["error_scope"],
                "neighbor_ids": pred.neighbor_ids,
                "neighbor_sims": pred.neighbor_sims,
                "neighbor_actions": pred.neighbor_actions,
                "neighbor_grades": pred.neighbor_grades,
                "neighbor_grade_dist": diagnosis["neighbor_grade_dist"],
                "neighbor_action_dist": diagnosis["neighbor_action_dist"],
                "euclidean_grade_dist": euclid_dist,
                "kernel_consensus": diagnosis["kernel_consensus"],
                "diagnosis_category": diagnosis["diagnosis_category"],
                "diagnosis_detail": diagnosis["diagnosis_detail"],
                "grouped_key": f"{pred.true_action}|{pred.true_grade}",
                "created_at": created_at,
            }
            misclass_rows.append(row)
            error_details.append({"pred": pred, "diagnosis": diagnosis})
    db.insert_misclassifications(misclass_rows)

    for fold_cache in fold_caches:
        save_kwargs: dict[str, Any] = {
            "X_train": fold_cache.X_train,
            "X_val": fold_cache.X_val,
            "train_indices": fold_cache.train_idx,
            "val_indices": fold_cache.val_idx,
            "train_ids": np.asarray(fold_cache.train_ids),
            "val_ids": np.asarray(fold_cache.val_ids),
            "scaler_mean": fold_cache.transform.scaler_mean,
            "scaler_scale": fold_cache.transform.scaler_scale,
            "pca_mean": fold_cache.transform.pca_mean,
            "components": fold_cache.transform.components,
            "explained_variance": fold_cache.transform.explained_variance,
            "n_components": np.asarray(fold_cache.transform.n_components),
            "whiten_scale": (
                fold_cache.transform.whiten_scale
                if fold_cache.transform.whiten_scale is not None
                else np.asarray([])
            ),
        }
        resolved_by_config: dict[str, dict[str, Any]] = {}
        for cid in champion_cids:
            spec = metrics[cid].spec
            params = resolve_params(spec, fold_cache.X_train)
            resolved_by_config[cid] = params
            key = npz_key(cid)
            save_kwargs[f"Ktrain_{key}"] = kernel_matrix(
                fold_cache.X_train, fold_cache.X_train, spec.family, params
            )
            save_kwargs[f"Kval_{key}"] = kernel_matrix(
                fold_cache.X_val, fold_cache.X_train, spec.family, params
            )
        save_kwargs["resolved_params_json"] = np.asarray(json.dumps(resolved_by_config, ensure_ascii=False))
        np.savez_compressed(matrix_dir / f"fold_{fold_cache.fold}.npz", **save_kwargs)

    selected_spec = selection.winner.spec
    full_transform = FoldTransform.fit(dataset.X, pca_components, whiten=bool(cfg.pca_whiten))
    X_ref = full_transform.transform(dataset.X)
    selected_params = resolve_params(selected_spec, X_ref)
    reference_path = reference_dir / f"{batch_id}_reference.npz"
    np.savez_compressed(
        reference_path,
        X_ref=X_ref,
        ref_ids=np.asarray(dataset.sample_ids),
        ref_actions=dataset.actions,
        ref_grades=dataset.grades,
        feature_names=np.asarray(dataset.feature_names),
        scaler_mean=full_transform.scaler_mean,
        scaler_scale=full_transform.scaler_scale,
        pca_mean=full_transform.pca_mean,
        components=full_transform.components,
        explained_variance=full_transform.explained_variance,
        n_components=np.asarray(full_transform.n_components),
        whiten_scale=(
            full_transform.whiten_scale
            if full_transform.whiten_scale is not None
            else np.asarray([])
        ),
        config_id=np.asarray(selected_spec.config_id),
        family=np.asarray(selected_spec.family),
        kernel_params_json=np.asarray(json.dumps(selected_params, ensure_ascii=False)),
    )
    replay_spec = {
        "config_id": selected_spec.config_id,
        "family": selected_spec.family,
        "kernel_formula": _kernel_formula_text(selected_spec.family),
        "params": selected_params,
        "knn_k": cfg.knn_k,
        "pca_n_components": full_transform.n_components,
        "transform": "StandardScaler(全量样本拟合) -> PCA(n_components, svd_solver=full)，外推时仅套用统计量",
        "reference_matrix": str(reference_path),
        "samples_matrix": str(samples_npz_path),
        "selection": {
            "pooled_combined": selection.winner.pooled_combined,
            "std_combined": selection.winner.std_combined,
            "tie_threshold": cfg.accuracy_tie_threshold,
        },
    }
    db.insert_selected_config(
        {
            "batch_id": batch_id,
            "config_id": selected_spec.config_id,
            "family": selected_spec.family,
            "kernel_params": selected_params,
            "knn_k": cfg.knn_k,
            "pca_n_components": full_transform.n_components,
            "transform_stats_json": full_transform.stats_json(),
            "reference_npz_path": str(reference_path),
            "samples_npz_path": str(samples_npz_path),
            "replay_spec": replay_spec,
            "created_at": created_at,
        }
    )

    replay_summary: dict[str, Any] = {"ran": False}
    if fresh_fn is not None:
        replay_seed = dataset.seed + 7777
        fresh = fresh_fn(replay_seed, cfg.fresh_replay_n)
        fresh_path = data_dir / f"{batch_id}_replay_fresh.npz"
        _save_samples_npz(fresh_path, fresh, json.dumps({"purpose": "replay_demo", "seed": replay_seed}, ensure_ascii=False))
        artifact = _ArtifactShim(
            batch_id=batch_id,
            config_id=selected_spec.config_id,
            family=selected_spec.family,
            params=selected_params,
            knn_k=cfg.knn_k,
            transform=full_transform,
            X_ref=X_ref,
            ref_ids=dataset.sample_ids,
            ref_actions=dataset.actions,
            ref_grades=dataset.grades,
            feature_names=dataset.feature_names,
            reference_npz_path=reference_path,
        )
        replay_preds = score_raw_features(artifact, fresh.X)
        check_rows = []
        ca = cg = 0
        for i, pred in enumerate(replay_preds):
            pred.sample_id = fresh.sample_ids[i]
            pred.true_action = str(fresh.actions[i])
            pred.true_grade = str(fresh.grades[i])
            ca += int(pred.action_correct)
            cg += int(pred.grade_correct)
            check_rows.append(
                {
                    "batch_id": batch_id,
                    "sample_id": pred.sample_id,
                    "true_action": pred.true_action,
                    "true_grade": pred.true_grade,
                    "pred_action": pred.pred_action,
                    "pred_grade": pred.pred_grade,
                    "action_correct": pred.action_correct,
                    "grade_correct": pred.grade_correct,
                    "neighbor_ids": pred.neighbor_ids,
                    "neighbor_sims": pred.neighbor_sims,
                    "seed": replay_seed,
                    "created_at": created_at,
                }
            )
        db.insert_replay_checks(check_rows)
        replay_summary = {
            "ran": True,
            "seed": replay_seed,
            "n": fresh.n_samples,
            "action_acc": ca / fresh.n_samples,
            "grade_acc": cg / fresh.n_samples,
            "correct_action": ca,
            "correct_grade": cg,
            "fresh_npz": str(fresh_path),
        }

    comparison_preds = {cid: champion_preds[cid] for cid in champion_cids}
    focus = select_focus_sample(
        champion_preds[winner_cid],
        comparison_preds,
        focus_action="emergency_stop" if dataset.kind == "biomech" else ("" if dataset.kind == "linear_separable" else ""),
    )
    if focus is None and dataset.kind != "biomech":
        focus = select_focus_sample(
            champion_preds[winner_cid], comparison_preds, focus_action="turn"
        )

    return RunResult(
        batch_id=batch_id,
        dataset=dataset,
        created_at=created_at,
        config_snapshot=snapshot,
        split_rows=split_rows,
        metrics=metrics,
        champions=champions,
        selection=selection,
        champion_preds=champion_preds,
        error_details=error_details,
        misclass_rows=misclass_rows,
        focus=focus,
        replay_summary=replay_summary,
        paths={
            "samples_npz": samples_npz_path,
            "matrix_dir": matrix_dir,
            "reference_npz": reference_path,
            "batch_dir": batch_dir,
        },
        accuracy_db_rows=accuracy_db_rows,
    )


class _ArtifactShim:
    def __init__(self, **kwargs: Any) -> None:
        self.__dict__.update(kwargs)


def _kernel_formula_text(family: str) -> str:
    if family == "linear":
        return "K(x,y)=x^T y（PCA 投影矩阵上的线性内积）"
    if family == "poly":
        return "K(x,y)=(gamma * x^T y + coef0)^degree，gamma=1/训练折中位 |x_i^T x_j|"
    return "K(x,y)=exp(-gamma * ||x-y||^2)，gamma=gamma_scale/训练折中位成对平方距离"
