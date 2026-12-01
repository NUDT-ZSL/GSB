from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from firmware_guard.checkpoint import resolve_checkpoint_dir, save_checkpoint
from firmware_guard.data import build_dataset, export_logs_csv
from firmware_guard.metrics import evaluate_new_modes, evaluate_old_knowledge
from firmware_guard.model import accuracy, params_hash
from firmware_guard.training import (
    finetune_hard_label_baseline,
    train_old_model,
    update_with_distillation_ewc,
)


def load_config(path: Path) -> dict[str, Any]:
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)


def _count_parameters(params: Any) -> int:
    return int(sum(array.size for array in (params.w1, params.b1, params.w2, params.b2)))


def _parameter_count_breakdown(params: Any) -> dict[str, int]:
    return {
        "feature_layer": int(params.w1.size + params.b1.size),
        "classification_head": int(params.w2.size + params.b2.size),
        "total": _count_parameters(params),
    }


def _print_epoch(kind: str, record: dict[str, Any]) -> None:
    print(
        f"[{kind}] epoch={int(record['epoch']):03d} "
        f"distill_loss={float(record['distill_loss']):.8f} "
        f"hard_loss={float(record['hard_loss']):.8f} "
        f"ewc_penalty={float(record['ewc_penalty']):.8f} "
        f"total_loss={float(record['total_loss']):.8f} "
        f"strong_param_ratio={float(record['strong_parameter_ratio']):.6f} "
        f"projected={bool(record['ewc_projection_applied'])}",
        flush=True,
    )


def build_analysis(
    old_evaluation: dict[str, Any],
    new_evaluation: dict[str, Any],
    config: dict[str, Any],
) -> dict[str, Any]:
    baseline_forgetting = old_evaluation["mean_baseline_forgetting_rate"]
    updated_forgetting = old_evaluation["mean_forgetting_rate"]
    if baseline_forgetting > 0.0:
        suppression_ratio = max(0.0, (baseline_forgetting - updated_forgetting) / baseline_forgetting)
    else:
        suppression_ratio = 0.0
    return {
        "old_knowledge_suppression": {
            "baseline_mean_forgetting_rate": baseline_forgetting,
            "updated_mean_forgetting_rate": updated_forgetting,
            "relative_forgetting_reduction": suppression_ratio,
            "updated_overall_retention_rate": old_evaluation["overall_retention_rate"],
            "baseline_overall_old_accuracy": old_evaluation["overall_baseline_accuracy"],
        },
        "small_new_sample_effect": {
            "new_training_samples_per_mode": config["dataset"]["new_samples_per_mode"],
            "explanation": (
                "新增故障训练样本较少时，仅硬标签微调容易让共享特征层和旧分类头发生快速漂移；"
                "旧日志软标签持续约束旧决策边界，EWC 的 Fisher 权重再限制重要参数位移，"
                "因此更新路径在保留旧模式的同时，对新模式验证集表现出更好的小样本泛化。"
            ),
        },
        "new_mode_accuracy": {
            "updated_overall_accuracy": new_evaluation["overall_updated_accuracy"],
            "baseline_overall_accuracy": new_evaluation["overall_baseline_accuracy"],
            "overall_improvement": new_evaluation["overall_accuracy_improvement"],
            "updated_beats_baseline": new_evaluation["updated_beats_baseline"],
        },
        "summary_text": (
            f"旧模式平均遗忘率由仅微调基线的 {baseline_forgetting:.4f} 降至 "
            f"{updated_forgetting:.4f}；新故障总体准确率更新路径为 "
            f"{new_evaluation['overall_updated_accuracy']:.4f}，仅微调基线为 "
            f"{new_evaluation['overall_baseline_accuracy']:.4f}。"
        ),
    }


def run(config_path: Path, version: str) -> dict[str, Any]:
    config = load_config(config_path)
    checkpoint_dir = resolve_checkpoint_dir(config["checkpoint"]["base_dir"], version)
    dataset = build_dataset(config)
    print(
        f"dataset fingerprint={dataset.fingerprint} "
        f"old_total={len(dataset.y_old_all)} old_train={len(dataset.y_old_train)} "
        f"old_eval={len(dataset.y_old_eval)} new_total={len(dataset.y_new_all)} "
        f"new_train={len(dataset.y_new_train)} new_eval={len(dataset.y_new_eval)}"
    )
    print(f"old_total_counts={json.dumps(dataset.old_counts, ensure_ascii=False, sort_keys=True)}")
    print(f"old_train_counts={json.dumps(dataset.old_train_counts, ensure_ascii=False, sort_keys=True)}")
    print(f"old_eval_counts={json.dumps(dataset.old_eval_counts, ensure_ascii=False, sort_keys=True)}")
    print(f"new_total_counts={json.dumps(dataset.new_counts, ensure_ascii=False, sort_keys=True)}")
    print(f"new_train_counts={json.dumps(dataset.new_train_counts, ensure_ascii=False, sort_keys=True)}")
    print(f"new_eval_counts={json.dumps(dataset.new_eval_counts, ensure_ascii=False, sort_keys=True)}")

    old_params, scaler, old_history = train_old_model(
        dataset.x_old_train, dataset.y_old_train, config
    )
    old_train_scaled = scaler.transform(dataset.x_old_train)
    old_eval_scaled = scaler.transform(dataset.x_old_eval)
    new_train_scaled = scaler.transform(dataset.x_new_train)
    new_eval_scaled = scaler.transform(dataset.x_new_eval)
    old_train_accuracy = accuracy(old_params, old_train_scaled, dataset.y_old_train)
    old_eval_accuracy = accuracy(old_params, old_eval_scaled, dataset.y_old_eval)
    print(
        f"[old] epochs={len(old_history)} train_accuracy={old_train_accuracy:.6f} "
        f"old_eval_accuracy={old_eval_accuracy:.6f}"
    )

    old_class_count = len(dataset.old_mode_names)
    total_class_count = old_class_count + len(dataset.new_mode_names)
    new_train_global = dataset.y_new_train + old_class_count
    baseline_params, baseline_history, baseline_metadata = finetune_hard_label_baseline(
        old_params,
        new_train_scaled,
        new_train_global,
        total_class_count,
        config,
    )
    for record in baseline_history:
        _print_epoch("baseline", record)

    updated_params, fisher, updated_history, updated_metadata = update_with_distillation_ewc(
        old_params,
        old_train_scaled,
        new_train_scaled,
        new_train_global,
        total_class_count,
        config,
    )
    for record in updated_history:
        _print_epoch("updated", record)

    old_evaluation = evaluate_old_knowledge(
        old_params,
        updated_params,
        baseline_params,
        old_eval_scaled,
        dataset.y_old_eval,
        dataset.old_mode_names,
        float(config["evaluation"]["forgetting_threshold"]),
    )
    new_evaluation = evaluate_new_modes(
        updated_params,
        baseline_params,
        new_eval_scaled,
        dataset.y_new_eval,
        old_class_count,
        dataset.new_mode_names,
    )
    ewc_values = [float(record["ewc_penalty"]) for record in updated_history]
    monotonic_tolerance = 1e-12
    ewc_monotonic = all(
        ewc_values[index] + monotonic_tolerance >= ewc_values[index + 1]
        for index in range(len(ewc_values) - 1)
    )
    identical_start = (
        baseline_metadata["start_params_hash"] == updated_metadata["start_params_hash"]
    )
    analysis = build_analysis(old_evaluation, new_evaluation, config)
    acceptance = {
        "both_paths_start_from_identical_old_model": identical_start,
        "ewc_penalty_monotonic_non_increasing": ewc_monotonic,
        "updated_new_mode_accuracy_exceeds_baseline": bool(
            new_evaluation["updated_beats_baseline"]
        ),
        "updated_forgetting_lower_than_baseline": bool(
            old_evaluation["mean_forgetting_rate"] < old_evaluation["mean_baseline_forgetting_rate"]
        ),
        "all_acceptance_checks_passed": bool(
            identical_start
            and ewc_monotonic
            and new_evaluation["updated_beats_baseline"]
            and old_evaluation["mean_forgetting_rate"] < old_evaluation["mean_baseline_forgetting_rate"]
        ),
    }

    histories = {
        "old_model": old_history,
        "baseline": baseline_history,
        "updated": updated_history,
    }
    report = {
        "schema_version": "1.0",
        "project": "firmware_fault_mode_knowledge_retention",
        "version": version,
        "generated_at_utc": datetime.now(timezone.utc).isoformat(),
        "config_path": str(config_path),
        "dataset": {
            "seed": int(config["dataset"]["seed"]),
            "fingerprint": dataset.fingerprint,
            "feature_names": dataset.feature_names,
            "old_mode_names": dataset.old_mode_names,
            "new_mode_names": dataset.new_mode_names,
            "mode_definitions": dataset.mode_definitions,
            "split_rule": {
                "strategy": "label_stratified_per_class_shuffle",
                "old_eval_fraction": float(config["dataset"]["old_eval_fraction"]),
                "new_eval_fraction": float(config["dataset"]["new_eval_fraction"]),
            },
            "counts": {
                "old_total": dataset.old_counts,
                "old_train": dataset.old_train_counts,
                "old_eval": dataset.old_eval_counts,
                "new_total": dataset.new_counts,
                "new_train": dataset.new_train_counts,
                "new_eval": dataset.new_eval_counts,
            },
        },
        "model": {
            "architecture": "relu_mlp_softmax",
            "feature_dim": len(dataset.feature_names),
            "hidden_dim": int(config["model"]["hidden_dim"]),
            "old_class_count": old_class_count,
            "new_class_count": len(dataset.new_mode_names),
            "total_class_count": total_class_count,
            "old_parameter_count": _parameter_count_breakdown(old_params),
            "updated_parameter_count": _parameter_count_breakdown(updated_params),
            "old_params_hash": params_hash(old_params),
            "updated_params_hash": params_hash(updated_params),
            "baseline_params_hash": params_hash(baseline_params),
            "old_train_accuracy": old_train_accuracy,
            "old_eval_accuracy": old_eval_accuracy,
        },
        "knowledge_keep_config": {
            "distillation_temperature": float(
                config["knowledge_keep"]["distillation_temperature"]
            ),
            "soft_label_weight": float(config["knowledge_keep"]["soft_label_weight"]),
            "hard_label_weight": float(config["knowledge_keep"]["hard_label_weight"]),
            "ewc_regularization_strength": float(
                config["ewc"]["regularization_strength"]
            ),
            "ewc_strong_constraint_quantile": float(
                config["ewc"]["strong_constraint_quantile"]
            ),
            "ewc_monotonic_penalty_decay": float(
                config["ewc"]["monotonic_penalty_decay"]
            ),
        },
        "training": {
            "baseline_metadata": baseline_metadata,
            "updated_metadata": updated_metadata,
            "loss_curves": {
                "baseline": baseline_history,
                "updated": updated_history,
            },
            "ewc_penalty_series": ewc_values,
            "ewc_penalty_monotonic_non_increasing": ewc_monotonic,
        },
        "old_knowledge_evaluation": old_evaluation,
        "new_mode_validation": new_evaluation,
        "analysis": analysis,
        "acceptance": acceptance,
    }

    generated_paths = export_logs_csv(dataset, checkpoint_dir / "generated_logs")
    report["generated_logs"] = generated_paths
    saved = save_checkpoint(
        checkpoint_dir,
        config,
        report,
        histories,
        old_params,
        updated_params,
        baseline_params,
        fisher,
        scaler.mean,
        scaler.std,
        dataset.feature_names,
        dataset.old_mode_names,
        dataset.new_mode_names,
        dataset.fingerprint,
    )
    report["checkpoint"] = saved
    report["version"] = version
    with (checkpoint_dir / "report.json").open("w", encoding="utf-8") as handle:
        json.dump(report, handle, sort_keys=True, ensure_ascii=False, indent=2)
        handle.write("\n")

    print("old_knowledge_evaluation:")
    for mode_name, record in old_evaluation["per_mode"].items():
        print(
            f"  {mode_name}: samples={record['sample_count']} "
            f"before={record['before_accuracy']:.6f} after={record['updated_accuracy']:.6f} "
            f"forgetting={record['forgetting_rate']:.6f} "
            f"baseline_forgetting={record['baseline_forgetting_rate']:.6f} "
            f"degraded={record['capability_degraded']}"
        )
    print(
        f"overall_retention={old_evaluation['overall_retention_rate']:.6f} "
        f"updated_old_accuracy={old_evaluation['overall_updated_accuracy']:.6f} "
        f"baseline_old_accuracy={old_evaluation['overall_baseline_accuracy']:.6f} "
        f"degraded_modes={json.dumps(old_evaluation['degraded_modes'], ensure_ascii=False)}"
    )
    print("new_mode_validation:")
    for mode_name, record in new_evaluation["per_mode"].items():
        print(
            f"  {mode_name}: samples={record['sample_count']} "
            f"updated={record['updated_accuracy']:.6f} "
            f"baseline={record['baseline_accuracy']:.6f} "
            f"improvement={record['accuracy_improvement']:.6f}"
        )
    print(
        f"new_overall_updated={new_evaluation['overall_updated_accuracy']:.6f} "
        f"new_overall_baseline={new_evaluation['overall_baseline_accuracy']:.6f} "
        f"improvement={new_evaluation['overall_accuracy_improvement']:.6f}"
    )
    print(f"analysis: {analysis['summary_text']}")
    print(f"acceptance: {json.dumps(acceptance, ensure_ascii=False, sort_keys=True)}")
    print(f"checkpoint: {saved['checkpoint_path']}")
    print(f"report: {saved['report_path']}")
    return report


def main() -> int:
    parser = argparse.ArgumentParser(description="Train firmware fault-mode update with distillation and EWC.")
    parser.add_argument(
        "--config",
        type=Path,
        default=Path("configs/knowledge_keep.json"),
        help="Path to deterministic data and knowledge-retention configuration.",
    )
    parser.add_argument(
        "--version",
        default=None,
        help="Checkpoint version. Defaults to checkpoint.default_version from the config.",
    )
    args = parser.parse_args()
    config = load_config(args.config)
    version = args.version or str(config["checkpoint"]["default_version"])
    report = run(args.config, version)
    return 0 if report["acceptance"]["all_acceptance_checks_passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
