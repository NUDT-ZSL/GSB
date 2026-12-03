"""完整半监督判定流程：图传播 -> 逐轮伪标签决策 -> 重训练 -> 预测与复核清单。"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import numpy as np

from .classifier import class_probabilities, classifier_params, train_classifier
from .data import CleanedDataset, select_seed_indices
from .decisions import evaluate_chunk
from .graph import build_symmetric_knn_graph, restarted_propagation
from .storage import utc_now_iso, write_json
from .summary import build_review_priority, build_summary


@dataclass
class PipelineOutcome:
    cfg: dict[str, Any]
    cleaned: CleanedDataset
    artifact_dir: Path
    seed_idx: np.ndarray
    seed_ids: list[str]
    holdout_idx: np.ndarray | None
    pool_idx: np.ndarray
    graph_info: dict[str, Any]
    prop: Any
    seed_clf: Any
    final_clf: Any
    final_proba: np.ndarray
    final_pred: np.ndarray
    predictions: list[dict[str, Any]]
    review_items: list[dict[str, Any]]
    summary: dict[str, Any]
    rounds: list[dict[str, Any]]
    accepted_records: list[dict[str, Any]] = field(default_factory=list)
    run_id: str | None = None

    @property
    def accepted_count(self) -> int:
        return len(self.accepted_records)

    def accepted_indices_and_labels(self) -> tuple[np.ndarray, np.ndarray]:
        idx = np.array([rec["chunk_index"] for rec in self.accepted_records], dtype=int)
        labels = np.array([rec["pseudo_label"] for rec in self.accepted_records], dtype=int)
        return idx, labels


def write_dataset_artifacts(cleaned: CleanedDataset, cfg: dict[str, Any],
                            data_dir: str | Path) -> dict[str, Any]:
    data_dir = Path(data_dir)
    data_dir.mkdir(parents=True, exist_ok=True)
    np.savez(
        data_dir / "features.npz",
        features=cleaned.features,
        chunk_ids=np.asarray(cleaned.chunk_ids),
        labels=cleaned.labels,
        ripeness=cleaned.ripeness,
        feature_columns=np.asarray(cleaned.feature_columns),
    )
    removed_payload = {
        "generated_at": utc_now_iso(),
        "generator_seed": cleaned.generator_seed,
        "raw_shape": {"rows": cleaned.raw_shape[0], "columns": cleaned.raw_shape[1]},
        "kept_rows": cleaned.n_samples,
        "removed_count": len(cleaned.removed_rows),
        "fill_strategy": cfg["features"].get("missing_fill", "column_median"),
        "column_medians": cleaned.medians,
        "missing_per_column": cleaned.missing_per_column,
        "removed_rows": cleaned.removed_rows,
    }
    write_json(data_dir / "removed_rows.json", removed_payload)
    preprocess_payload = {
        "generated_at": utc_now_iso(),
        "generator_seed": cleaned.generator_seed,
        "feature_columns": cleaned.feature_columns,
        "physical_ranges": cfg["features"]["physical_ranges"],
        "raw_rows": cleaned.raw_shape[0],
        "cleaned_rows": cleaned.n_samples,
        "removed_illegal_rows": len(cleaned.removed_rows),
        "missing_cells_total": sum(cleaned.missing_per_column.values()),
        "missing_per_column": cleaned.missing_per_column,
        "column_medians": cleaned.medians,
        "class_counts_truth": {
            cleaned.class_names[i]: int((cleaned.labels == i).sum())
            for i in range(cleaned.n_classes)
        },
    }
    write_json(data_dir / "data_preprocess.json", preprocess_payload)
    return preprocess_payload


def execute_pipeline(
    cleaned: CleanedDataset,
    cfg: dict[str, Any],
    *,
    artifact_dir: str | Path,
    holdout_idx: np.ndarray | None = None,
    seed_idx: np.ndarray | None = None,
    run_id: str | None = None,
    write_artifacts: bool = True,
) -> PipelineOutcome:
    artifact_dir = Path(artifact_dir)
    artifact_dir.mkdir(parents=True, exist_ok=True)
    ids = list(cleaned.chunk_ids)
    x = cleaned.features
    y = cleaned.labels
    n = cleaned.n_samples
    n_classes = cleaned.n_classes
    class_names = cleaned.class_names
    class_names_cn = cleaned.class_names_cn

    if holdout_idx is not None:
        holdout_idx = np.asarray(sorted(int(i) for i in holdout_idx), dtype=int)
    holdout_set = set(int(i) for i in holdout_idx) if holdout_idx is not None else set()

    if seed_idx is None:
        allowed = np.array(
            [i for i in range(n) if i not in holdout_set], dtype=int
        )
        seed_idx = select_seed_indices(y, cfg, allowed_indices=allowed)
    seed_idx = np.asarray(sorted(int(i) for i in seed_idx), dtype=int)
    seed_set = set(int(i) for i in seed_idx)
    seed_ids = [ids[i] for i in seed_idx]

    pool_idx = np.array(
        [i for i in range(n) if i not in seed_set and i not in holdout_set], dtype=int
    )

    graph = build_symmetric_knn_graph(x, ids, cfg["graph"])
    prop = restarted_propagation(
        seed_idx, y[seed_idx], n_classes, ids, graph, cfg["propagation"]
    )

    seed_clf = train_classifier(x[seed_idx], y[seed_idx], cfg)
    seed_clf_proba = class_probabilities(seed_clf, x, n_classes)
    seed_params = classifier_params(seed_clf, seed_idx, y[seed_idx], cfg)

    training_idx = [int(i) for i in seed_idx]
    training_labels = [int(v) for v in y[seed_idx]]
    remaining = set(int(i) for i in pool_idx)
    rounds_payload: list[dict[str, Any]] = []
    accepted_records: list[dict[str, Any]] = []

    total_rounds = int(cfg["pseudo"]["rounds"])
    for round_no in range(1, total_rounds + 1):
        if round_no == 1:
            round_clf = seed_clf
        else:
            round_clf = train_classifier(
                x[np.asarray(training_idx, dtype=int)],
                np.asarray(training_labels, dtype=int),
                cfg,
            )
        round_proba = class_probabilities(round_clf, x, n_classes)
        round_params = classifier_params(
            round_clf, np.asarray(training_idx, dtype=int),
            np.asarray(training_labels, dtype=int), cfg,
        )
        disagreement_basis = str(cfg["pseudo"].get("disagreement_basis", "current"))
        decision_proba = seed_clf_proba if disagreement_basis == "seed" else round_proba

        evaluated = sorted(remaining)
        records = [
            evaluate_chunk(
                chunk_index=i,
                chunk_id=ids[i],
                prop_proba=prop.probabilities[i],
                clf_proba=decision_proba[i],
                cfg=cfg,
                round_no=round_no,
                seed_clf_proba=seed_clf_proba[i],
            )
            for i in evaluated
        ]
        accepted = [rec for rec in records if rec["decision"] == "accept"]
        rejected = [rec for rec in records if rec["decision"] == "reject"]

        accepted_by_class: dict[str, int] = {name: 0 for name in class_names}
        rules_triggered: dict[str, int] = {}
        for rec in accepted:
            accepted_by_class[rec["pseudo_class"]] += 1
            rules_triggered[rec["rule"]] = rules_triggered.get(rec["rule"], 0) + 1
            training_idx.append(rec["chunk_index"])
            training_labels.append(int(rec["pseudo_label"]))
            remaining.discard(rec["chunk_index"])
            accepted_records.append(rec)

        reject_rules: dict[str, int] = {}
        for rec in rejected:
            reject_rules[rec["rule"]] = reject_rules.get(rec["rule"], 0) + 1

        round_summary = {
            "round": round_no,
            "evaluated_unlabeled": len(records),
            "accepted_count": len(accepted),
            "rejected_count": len(rejected),
            "accepted_by_class": accepted_by_class,
            "accept_rules_triggered": rules_triggered,
            "reject_rules_triggered": reject_rules,
            "classifier_n_train": round_params["n_train"],
            "classifier_train_class_counts": round_params["train_class_counts"],
            "thresholds": {
                "conf_min": float(cfg["pseudo"]["conf_min"]),
                "disagree_max": float(cfg["pseudo"]["disagree_max"]),
                "rule_mode": cfg["pseudo"].get("rule_mode", "and"),
                "boundary_conf_min": cfg["pseudo"].get("boundary_conf_min"),
                "disagreement_basis": disagreement_basis,
            },
            "remaining_pool_after_round": len(remaining),
        }
        round_payload = {
            "run_id": run_id,
            "round": round_no,
            "generated_at": utc_now_iso(),
            "round_summary": round_summary,
            "accepted": accepted,
            "rejected": rejected,
        }
        rounds_payload.append(round_payload)

        if write_artifacts:
            write_json(artifact_dir / f"adoption_round_{round_no}.json", round_payload)
            write_json(artifact_dir / f"classifier_round_{round_no}.json", {
                "run_id": run_id,
                "round": round_no,
                "basis": "seed_only" if round_no == 1 else f"seed_plus_pseudo_rounds_1_to_{round_no - 1}",
                "thresholds": round_summary["thresholds"],
                "classifier": round_params,
            })

    final_clf = train_classifier(
        x[np.asarray(training_idx, dtype=int)],
        np.asarray(training_labels, dtype=int),
        cfg,
    )
    final_proba = class_probabilities(final_clf, x, n_classes)
    final_pred = np.argmax(final_proba, axis=1)
    final_confidence = final_proba[np.arange(n), final_pred]
    low_conf_threshold = float(cfg["final"]["low_conf_threshold"])
    low_conf_mask = final_confidence < low_conf_threshold

    review_items = build_review_priority(ids, final_proba, final_pred, cfg)
    summary = build_summary(ids, final_pred, final_proba, low_conf_mask, review_items, cfg)

    predictions: list[dict[str, Any]] = []
    seed_label_set = {int(i): int(y[i]) for i in seed_idx}
    accepted_round_by_index = {rec["chunk_index"]: rec["round"] for rec in accepted_records}
    for i, chunk_id in enumerate(ids):
        pred_cls = int(final_pred[i])
        order = np.argsort(-final_proba[i], kind="stable")
        second_cls = int(order[1]) if order.size > 1 else pred_cls
        predictions.append({
            "chunk_index": int(i),
            "chunk_id": chunk_id,
            "pred_class": class_names[pred_cls],
            "pred_class_cn": class_names_cn[pred_cls],
            "confidence": round(float(final_confidence[i]), 6),
            "margin": round(float(final_confidence[i] - final_proba[i, second_cls]), 6),
            "low_confidence": bool(low_conf_mask[i]),
            "low_conf_threshold": low_conf_threshold,
            "probabilities": {
                class_names[k]: round(float(final_proba[i, k]), 6) for k in range(n_classes)
            },
            "prop_pred_class": class_names[int(prop.top1[i])],
            "prop_confidence_margin": round(float(prop.confidence_margin[i]), 6),
            "is_seed": i in seed_set,
            "seed_label": class_names[seed_label_set[i]] if i in seed_label_set else None,
            "is_holdout": i in holdout_set,
            "pseudo_adopted_round": accepted_round_by_index.get(i),
        })

    graph_info = {
        "knn_k_config": int(cfg["graph"]["knn_k"]),
        "knn_k_effective": graph.k_effective,
        "kernel": cfg["graph"].get("kernel", "gaussian"),
        "sigma": round(graph.sigma, 6),
        "sigma_scale": float(cfg["graph"].get("sigma_scale", 1.0)),
        "symmetrize": cfg["graph"].get("symmetrize", "union"),
        "directed_edges": graph.directed_edge_count,
        "undirected_edges": graph.undirected_edge_count,
        "n_nodes": n,
    }
    prop_payload = {
        "run_id": run_id,
        "generated_at": utc_now_iso(),
        "config": {
            "restart_alpha": float(cfg["propagation"]["restart_alpha"]),
            "tol": float(cfg["propagation"]["tol"]),
            "max_iter": int(cfg["propagation"]["max_iter"]),
        },
        "converged": prop.converged,
        "convergence_round": prop.convergence_round,
        "iterations_run": prop.iterations_run,
        "residuals": prop.residuals,
        "final_residual": prop.residuals[-1]["max_abs_change"] if prop.residuals else None,
        "unconverged_chunk_count": len(prop.unconverged_chunk_ids),
        "unconverged_chunk_ids": prop.unconverged_chunk_ids,
        "graph": graph_info,
    }

    if write_artifacts:
        write_dataset_artifacts(cleaned, cfg, artifact_dir)
        write_json(artifact_dir / "propagation_residuals.json", prop_payload)
        write_json(artifact_dir / "classifier_seed.json", {
            "run_id": run_id,
            "generated_at": utc_now_iso(),
            "classifier": seed_params,
        })
        write_json(artifact_dir / "classifier_final.json", {
            "run_id": run_id,
            "generated_at": utc_now_iso(),
            "training_sources": {
                "seed_count": int(seed_idx.shape[0]),
                "pseudo_accepted_total": len(accepted_records),
                "total_train": len(training_idx),
            },
            "classifier": classifier_params(
                final_clf, np.asarray(training_idx, dtype=int),
                np.asarray(training_labels, dtype=int), cfg,
            ),
        })
        write_json(artifact_dir / "predictions.json", {
            "run_id": run_id,
            "generated_at": utc_now_iso(),
            "n_chunks": n,
            "low_conf_threshold": low_conf_threshold,
            "predictions": predictions,
        })
        write_json(artifact_dir / "review_priority.json", {
            "run_id": run_id,
            "generated_at": utc_now_iso(),
            "boundary_margin_threshold": float(cfg["final"]["boundary_margin"]),
            "review_total": len(review_items),
            "items": review_items,
        })
        write_json(artifact_dir / "summary.json", summary)
        write_json(artifact_dir / "pseudo_labels.json", {
            "run_id": run_id,
            "generated_at": utc_now_iso(),
            "accepted_total": len(accepted_records),
            "records": accepted_records,
        })
        manifest = {
            "run_id": run_id,
            "generated_at": utc_now_iso(),
            "entry": "orchard_maturity.pipeline.execute_pipeline",
            "config": cfg,
            "dataset": {
                "generator_seed": cleaned.generator_seed,
                "raw_rows": cleaned.raw_shape[0],
                "cleaned_rows": n,
                "removed_illegal_rows": len(cleaned.removed_rows),
                "missing_cells_total": sum(cleaned.missing_per_column.values()),
            },
            "seed": {
                "ratio_config": float(cfg["seeds"]["ratio"]),
                "seed_count": int(seed_idx.shape[0]),
                "seed_ids": seed_ids,
                "seed_indices": [int(i) for i in seed_idx],
                "class_counts": {
                    class_names[i]: int((y[seed_idx] == i).sum()) for i in range(n_classes)
                },
            },
            "holdout": {
                "count": int(holdout_idx.shape[0]) if holdout_idx is not None else 0,
                "indices": [int(i) for i in holdout_idx] if holdout_idx is not None else [],
                "chunk_ids": [ids[i] for i in holdout_idx] if holdout_idx is not None else [],
            },
            "propagation": {
                "converged": prop.converged,
                "convergence_round": prop.convergence_round,
                "iterations_run": prop.iterations_run,
                "unconverged_chunk_count": len(prop.unconverged_chunk_ids),
            },
            "adoption_rounds": [
                {
                    "round": rp["round"],
                    "file": f"adoption_round_{rp['round']}.json",
                    **rp["round_summary"],
                }
                for rp in rounds_payload
            ],
            "artifacts": [
                "features.npz",
                "removed_rows.json",
                "data_preprocess.json",
                "propagation_residuals.json",
                "classifier_seed.json",
                "classifier_final.json",
                "predictions.json",
                "review_priority.json",
                "summary.json",
                "pseudo_labels.json",
                *[f"adoption_round_{r}.json" for r in range(1, total_rounds + 1)],
                *[f"classifier_round_{r}.json" for r in range(1, total_rounds + 1)],
            ],
        }
        write_json(artifact_dir / "run_manifest.json", manifest)

    return PipelineOutcome(
        cfg=cfg,
        cleaned=cleaned,
        artifact_dir=artifact_dir,
        seed_idx=seed_idx,
        seed_ids=seed_ids,
        holdout_idx=holdout_idx,
        pool_idx=pool_idx,
        graph_info=graph_info,
        prop=prop,
        seed_clf=seed_clf,
        final_clf=final_clf,
        final_proba=final_proba,
        final_pred=final_pred,
        predictions=predictions,
        review_items=review_items,
        summary=summary,
        rounds=rounds_payload,
        accepted_records=accepted_records,
        run_id=run_id,
    )
