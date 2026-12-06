from __future__ import annotations

import datetime as dt
import uuid
from typing import Any

from .config import PruneConfig
from .data import Dataset
from .evaluate import compare_predictions
from .pruning import PruningPlan
from .stats import LayerImportance, uniform_retained_mass


def utc_now_iso() -> str:
    return dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat()


def make_run_id(seed: int) -> str:
    timestamp = dt.datetime.now().strftime("%Y%m%d%H%M%S")
    return f"run-seed{seed}-{timestamp}-{uuid.uuid4().hex[:8]}"


def build_acceptance_checks(
    config: PruneConfig,
    dataset: Dataset,
    plan: PruningPlan,
    importance_by_layer: dict[str, LayerImportance],
    evaluation: dict[str, Any],
) -> dict[str, Any]:
    label_order = [label["label_id"] for label in dataset.labels]
    base_all_correct = evaluation["overall"]["accuracy_before"] >= 1.0 - 1.0e-12
    pruned_all_correct = evaluation["overall"]["accuracy_after"] >= 1.0 - 1.0e-12

    narrow_samples = [sample for sample in dataset.all_samples if sample.dependency_type == "narrow"]
    narrow_checks: list[dict[str, Any]] = []
    missing_critical: dict[str, list[int]] = {}
    narrow_rank_summary: dict[str, list[int]] = {}
    for sample in narrow_samples:
        for layer_name, channels in sample.critical_channels.items():
            retained = set(int(index) for index in plan.layers[layer_name].retained_channels)
            missing = [int(channel) for channel in channels if int(channel) not in retained]
            if missing:
                missing_critical.setdefault(layer_name, [])
                for channel in missing:
                    if channel not in missing_critical[layer_name]:
                        missing_critical[layer_name].append(channel)
            ranks = [int(importance_by_layer[layer_name].rank_of_channel[channel] + 1) for channel in channels]
            narrow_rank_summary.setdefault(layer_name, []).extend(ranks)
            narrow_checks.append(
                {
                    "sample_id": sample.sample_id,
                    "label_id": sample.label_id,
                    "layer_name": layer_name,
                    "critical_channels": [int(x) for x in channels],
                    "missing_channels": missing,
                    "ranks": ranks,
                    "passed": not missing,
                }
            )

    narrow_passed = not missing_critical and bool(narrow_checks)
    uniform_mass = uniform_retained_mass(importance_by_layer, dataset.calibration, plan_retained(plan))
    uniform_records = [record for record in evaluation["records"] if record["dependency_type"] == "uniform"]
    uniform_count = len(uniform_records)
    uniform_base_correct = sum(record["correct_before"] for record in uniform_records)
    uniform_after_correct = sum(record["correct_after"] for record in uniform_records)
    uniform_changed = sum(record["changed"] for record in uniform_records)
    uniform_metrics = {
        "validation_sample_count": uniform_count,
        "accuracy_before": uniform_base_correct / uniform_count if uniform_count else 0.0,
        "accuracy_after": uniform_after_correct / uniform_count if uniform_count else 0.0,
        "consistency": 1.0 - uniform_changed / uniform_count if uniform_count else 1.0,
        "retained_activation_mass_by_layer": uniform_mass,
        "minimum_retained_mass": min(uniform_mass.values()) if uniform_mass else 1.0,
    }
    uniform_mass_passed = uniform_metrics["minimum_retained_mass"] >= config.min_uniform_retained_mass
    uniform_prediction_passed = (
        uniform_metrics["accuracy_after"] >= 1.0 - 1.0e-12 and uniform_metrics["consistency"] >= 1.0 - 1.0e-12
    )

    expected_first = None
    for label_id in label_order:
        metric = evaluation["labels"][label_id]
        if metric["accuracy_drop"] > 1.0e-12:
            expected_first = label_id
            break
    actual_first = evaluation["first_degraded_label"]["label_id"] if evaluation["first_degraded_label"] else None
    first_label_audit_passed = expected_first == actual_first

    checks = {
        "embedded_truth_base_all_correct": base_all_correct,
        "embedded_truth_pruned_all_correct": pruned_all_correct,
        "label_order": label_order,
        "first_degraded_label_audit_passed": first_label_audit_passed,
        "narrow_sample_count": len(narrow_samples),
        "narrow_channel_check_count": len(narrow_checks),
        "narrow_critical_channels_retained": narrow_passed,
        "narrow_missing_critical_channels": missing_critical,
        "narrow_critical_rank_min_by_layer": {
            layer: min(ranks) for layer, ranks in narrow_rank_summary.items() if ranks
        },
        "narrow_critical_rank_max_by_layer": {
            layer: max(ranks) for layer, ranks in narrow_rank_summary.items() if ranks
        },
        "uniform_dependency": uniform_metrics,
        "uniform_retained_mass_passed": uniform_mass_passed,
        "uniform_prediction_passed": uniform_prediction_passed,
        "criteria": {
            "degradation_tolerance": config.degradation_tolerance,
            "min_uniform_retained_mass": config.min_uniform_retained_mass,
            "min_speedup": config.min_speedup,
        },
    }
    checks["passed"] = bool(
        base_all_correct
        and first_label_audit_passed
        and narrow_passed
        and uniform_mass_passed
        and uniform_prediction_passed
    )
    return checks


def plan_retained(plan: PruningPlan) -> dict[str, list[int]]:
    return {name: [int(index) for index in layer.retained_channels] for name, layer in plan.layers.items()}


def build_verdict(
    config: PruneConfig,
    evaluation: dict[str, Any],
    efficiency: dict[str, Any],
    acceptance_checks: dict[str, Any],
    plan: PruningPlan | None = None,
) -> dict[str, Any]:
    tolerance = float(config.degradation_tolerance)
    unacceptable_labels = []
    any_accuracy_degradation = []
    for label_id, metric in evaluation["labels"].items():
        if metric["accuracy_drop"] > 1.0e-12:
            any_accuracy_degradation.append(
                {
                    "label_id": label_id,
                    "label_name": metric["label_name"],
                    "accuracy_drop": metric["accuracy_drop"],
                    "trigger_sample_id": metric["first_trigger_sample_id"],
                }
            )
        if metric["accuracy_drop"] > tolerance + 1.0e-12:
            unacceptable_labels.append(
                {
                    "label_id": label_id,
                    "label_name": metric["label_name"],
                    "accuracy_before": metric["accuracy_before"],
                    "accuracy_after": metric["accuracy_after"],
                    "accuracy_drop": metric["accuracy_drop"],
                    "tolerance": tolerance,
                    "flip_count": metric["flip_count"],
                    "harmful_flip_sample_ids": metric["harmful_flip_sample_ids"],
                    "first_trigger_sample_id": metric["first_trigger_sample_id"],
                }
            )

    speedup = float(efficiency["speedup"])
    param_reduction = float(efficiency["nonzero_parameter_reduction_ratio"])
    latency_benefit_ok = speedup >= float(config.min_speedup)
    parameter_benefit_ok = param_reduction >= 1.0e-6
    benefit_ok = latency_benefit_ok and parameter_benefit_ok
    channel_audit_ok = bool(acceptance_checks.get("narrow_critical_channels_retained")) and bool(
        acceptance_checks.get("uniform_prediction_passed")
    )

    if unacceptable_labels:
        decision = "REJECT"
        reason_code = "UNACCEPTABLE_LABEL_DEGRADATION"
        summary = (
            f"{len(unacceptable_labels)} 个标签的准确率下降超过容忍阈值 {tolerance:.2%}；"
            "首个不可接受退化标签为 "
            f"{unacceptable_labels[0]['label_name']}，触发样本 {unacceptable_labels[0]['first_trigger_sample_id']}。"
        )
    elif not channel_audit_ok:
        decision = "REJECT"
        reason_code = "UNACCEPTABLE_LABEL_DEGRADATION"
        summary = "关键窄依赖通道保护或均匀依赖样本一致性审计未通过，按不可接受标签退化风险拒绝。"
    elif not benefit_ok:
        decision = "REJECT"
        reason_code = "INSUFFICIENT_BENEFIT"
        summary = (
            f"标签退化在容忍范围内，但收益不足：中位耗时加速比 {speedup:.3f}，"
            f"非零参数下降 {param_reduction:.2%}，要求加速比不低于 {config.min_speedup:.3f}。"
        )
    else:
        decision = "ACCEPT"
        reason_code = "ACCEPTABLE"
        summary = (
            f"全部标签准确率下降均不超过 {tolerance:.2%}，窄依赖关键通道全部保留，"
            f"中位推理加速 {speedup:.3f}，非零参数减少 {param_reduction:.2%}，接受该剪枝配置。"
        )

    if plan is not None:
        total_channels = sum(layer.channel_count for layer in plan.layers.values())
        pruned_channels = sum(layer.pruned_channels.size for layer in plan.layers.values())
        weighted_channel_sparsity = pruned_channels / max(total_channels, 1)
    else:
        weighted_channel_sparsity = 0.0
    return {
        "decision": decision,
        "reason_code": reason_code,
        "summary": summary,
        "tolerance": tolerance,
        "unacceptable_labels": unacceptable_labels,
        "any_accuracy_degradation": any_accuracy_degradation,
        "benefit": {
            "speedup": speedup,
            "min_speedup": float(config.min_speedup),
            "latency_benefit_ok": latency_benefit_ok,
            "nonzero_parameter_reduction_ratio": param_reduction,
            "parameter_benefit_ok": parameter_benefit_ok,
            "benefit_ok": benefit_ok,
            "latency_reduction_ratio": float(efficiency["latency_reduction_ratio"]),
        },
        "channel_audit_ok": channel_audit_ok,
        "acceptance_checks_passed": bool(acceptance_checks.get("passed")),
        "weighted_channel_sparsity": weighted_channel_sparsity,
    }
