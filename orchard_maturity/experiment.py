"""对照实验：同一样本上扫描种子比例与传播最大轮次。"""

from __future__ import annotations

import copy
from typing import Any

import numpy as np

from .classifier import accuracy_on
from .data import stratified_holdout
from .pipeline import PipelineOutcome, execute_pipeline
from .storage import ResultStore, make_run_id, utc_now_iso, write_json


def compute_holdout_metrics(outcome: PipelineOutcome,
                            holdout_idx: np.ndarray) -> dict[str, Any]:
    cleaned = outcome.cleaned
    x = cleaned.features
    y = cleaned.labels
    holdout_idx = np.asarray(holdout_idx, dtype=int)

    baseline_acc = accuracy_on(outcome.seed_clf, x[holdout_idx], y[holdout_idx])
    pseudo_acc = accuracy_on(outcome.final_clf, x[holdout_idx], y[holdout_idx])
    prop_pred = outcome.prop.top1
    prop_acc = float(np.mean(prop_pred[holdout_idx] == y[holdout_idx]))

    truth = y
    accepted = outcome.accepted_records
    pseudo_correct = sum(
        1 for rec in accepted
        if int(truth[rec["chunk_index"]]) == int(rec["pseudo_label"])
    )
    pseudo_precision = (pseudo_correct / len(accepted)) if accepted else 0.0

    per_round = [
        {
            "round": rp["round"],
            "accepted_count": rp["round_summary"]["accepted_count"],
            "rejected_count": rp["round_summary"]["rejected_count"],
            "accepted_by_class": rp["round_summary"]["accepted_by_class"],
        }
        for rp in outcome.rounds
    ]

    gain = pseudo_acc - baseline_acc
    return {
        "holdout_size": int(holdout_idx.size),
        "baseline_seed_only_accuracy": round(baseline_acc, 6),
        "pseudo_augmented_accuracy": round(pseudo_acc, 6),
        "propagation_only_accuracy": round(prop_acc, 6),
        "accuracy_gain": round(gain, 6),
        "pseudo_hurts": bool(gain < 0.0),
        "pseudo_hurts_tolerance": 0.0,
        "accepted_pseudo_total": len(accepted),
        "pseudo_label_correct_vs_truth": int(pseudo_correct),
        "pseudo_label_precision_vs_truth": round(pseudo_precision, 6),
        "per_round": per_round,
        "converged": outcome.prop.converged,
        "convergence_round": outcome.prop.convergence_round,
        "unconverged_chunk_count": len(outcome.prop.unconverged_chunk_ids),
    }


def run_experiment(cfg: dict[str, Any], store: ResultStore, *,
                   write_index: bool = True) -> dict[str, Any]:
    """在同一生成样本与同一留出集上运行完整配置矩阵。"""
    from .data import prepare_dataset

    exp_cfg = cfg["experiment"]
    cleaned = prepare_dataset(cfg)
    holdout_idx = stratified_holdout(
        cleaned.labels,
        float(exp_cfg["holdout_ratio"]),
        int(exp_cfg["experiment_seed"]),
    )

    experiment_id = make_run_id("exp")
    exp_dir = store.experiments_dir / experiment_id
    exp_dir.mkdir(parents=True, exist_ok=True)

    config_rows: list[dict[str, Any]] = []
    for seed_ratio in exp_cfg["seed_ratios"]:
        for prop_rounds in exp_cfg["prop_rounds"]:
            cfg_i = copy.deepcopy(cfg)
            cfg_i["seeds"]["ratio"] = float(seed_ratio)
            cfg_i["propagation"]["max_iter"] = int(prop_rounds)

            cfg_id = f"seed{float(seed_ratio):.3f}_prop{int(prop_rounds)}"
            cfg_dir = exp_dir / cfg_id
            run_id = f"{experiment_id}/{cfg_id}"
            outcome = execute_pipeline(
                cleaned, cfg_i,
                artifact_dir=cfg_dir,
                holdout_idx=holdout_idx,
                run_id=run_id,
            )
            metrics = compute_holdout_metrics(outcome, holdout_idx)
            metrics.update({
                "experiment_id": experiment_id,
                "config_id": cfg_id,
                "seed_ratio": float(seed_ratio),
                "prop_rounds": int(prop_rounds),
                "prop_tol": float(cfg_i["propagation"]["tol"]),
                "adoption_rounds": int(cfg_i["pseudo"]["rounds"]),
                "thresholds": {
                    "conf_min": float(cfg_i["pseudo"]["conf_min"]),
                    "disagree_max": float(cfg_i["pseudo"]["disagree_max"]),
                },
                "artifact_dir": str(cfg_dir),
            })
            write_json(cfg_dir / "metrics.json", metrics)
            config_rows.append(metrics)

            if write_index:
                store.add_index_record({
                    "kind": "experiment_config",
                    "run_id": run_id,
                    "experiment_id": experiment_id,
                    "config_id": cfg_id,
                    "dir": str(cfg_dir),
                    "seed_ratio": float(seed_ratio),
                    "prop_rounds": int(prop_rounds),
                    "baseline_accuracy": metrics["baseline_seed_only_accuracy"],
                    "pseudo_accuracy": metrics["pseudo_augmented_accuracy"],
                    "accuracy_gain": metrics["accuracy_gain"],
                    "accepted_pseudo_total": metrics["accepted_pseudo_total"],
                    "pseudo_hurts": metrics["pseudo_hurts"],
                    "generated_at": utc_now_iso(),
                })

    hurt_configs = [
        {
            "config_id": row["config_id"],
            "seed_ratio": row["seed_ratio"],
            "prop_rounds": row["prop_rounds"],
            "accuracy_gain": row["accuracy_gain"],
        }
        for row in config_rows if row["pseudo_hurts"]
    ]
    matrix = {
        "experiment_id": experiment_id,
        "generated_at": utc_now_iso(),
        "generator_seed": int(cfg["generator"]["seed"]),
        "same_sample": True,
        "holdout_ratio": float(exp_cfg["holdout_ratio"]),
        "holdout_size": int(holdout_idx.size),
        "holdout_chunk_ids": [cleaned.chunk_ids[i] for i in holdout_idx],
        "seed_ratios": list(exp_cfg["seed_ratios"]),
        "prop_rounds": list(exp_cfg["prop_rounds"]),
        "note": "baseline 仅用种子标签训练；pseudo 为合并逐轮采纳伪标签后重训练",
        "configs": config_rows,
        "hurt_configs": hurt_configs,
        "hurt_config_count": len(hurt_configs),
    }
    write_json(exp_dir / "experiment_matrix.json", matrix)
    if write_index:
        store.add_index_record({
            "kind": "experiment",
            "run_id": experiment_id,
            "experiment_id": experiment_id,
            "dir": str(exp_dir),
            "config_count": len(config_rows),
            "hurt_config_count": len(hurt_configs),
            "generated_at": utc_now_iso(),
        })
    return matrix


def format_matrix_table(matrix: dict[str, Any]) -> str:
    header = (
        f"{'种子比例':>8} {'传播轮次':>8} {'基线准确率':>10} {'伪标签准确率':>12} "
        f"{'收益差值':>9} {'采纳数':>6} {'伪标签精度':>10} {'下降?':>6}"
    )
    lines = [header, "-" * len(header)]
    for row in matrix["configs"]:
        flag = "是" if row["pseudo_hurts"] else "否"
        lines.append(
            f"{row['seed_ratio']:>8.3f} {row['prop_rounds']:>8d} "
            f"{row['baseline_seed_only_accuracy']:>10.4f} "
            f"{row['pseudo_augmented_accuracy']:>12.4f} "
            f"{row['accuracy_gain']:>+9.4f} {row['accepted_pseudo_total']:>6d} "
            f"{row['pseudo_label_precision_vs_truth']:>10.4f} {flag:>6}"
        )
    lines.append("")
    if matrix["hurt_configs"]:
        lines.append("伪标签导致准确率下降的配置:")
        for item in matrix["hurt_configs"]:
            lines.append(
                f"  - {item['config_id']} 收益 {item['accuracy_gain']:+.4f}"
            )
    else:
        lines.append("所有配置均未出现伪标签导致的留出准确率下降。")
    return "\n".join(lines)
