"""End-to-end acceptance run for the buoy adapter merge workbench."""

from __future__ import annotations

import csv
import hashlib
import itertools
import json
import platform
import resource
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Mapping, Sequence

import numpy as np

from .conflicts import adjudicate, build_review_list, conflict_summary
from .data import (
    TASKS,
    build_all_task_data,
    inconsistency_list,
    label_coverage,
    load_samples,
    load_vocab,
    validate_sample_batch,
)
from .errors import (
    BusinessError,
    E_ADAPTER_SHAPE,
    E_BASE_DIFF_BUDGET,
)
from .evaluate import (
    evaluate_tasks,
    predict_all,
    predictions_equal,
    raw_single_adapter_weights,
    tensor_max_abs_diff,
)
from .io_utils import load_tensors, read_json, save_tensors, write_json
from .lora import Adapter, builtin_adapter_paths, load_adapter, merge_adapters, validate_adapter
from .model_np import ModelConfig, base_parameter_names, base_shape_errors
from .paths import (
    ADAPTER_DIR,
    BASE_CONFIG,
    BASE_WEIGHTS,
    MERGED_WEIGHTS,
    MERGE_STATS,
    PLATFORM_MERGE_LOG,
    REPORT_DIR,
    SAMPLES_DB,
    VOCAB,
)

DEFAULT_BUDGET = 9.0e-4
ACCURACY_LIMIT_PP = 1.5
TIGHT_LIMIT_PP = 0.5
SPAN_LIMIT_PP = 2.0
RELOAD_LIMIT = 1.0e-6


class AcceptanceRecorder:
    def __init__(self) -> None:
        self.checks: list[dict] = []

    def check(self, name: str, passed: bool, details: dict | None = None) -> bool:
        self.checks.append({"name": name, "pass": bool(passed), "details": details or {}})
        return bool(passed)

    @property
    def all_pass(self) -> bool:
        return all(item["pass"] for item in self.checks)


def _task_table(
    baseline: Mapping[str, Mapping],
    merged: Mapping[str, Mapping],
) -> dict:
    result = {}
    for task in TASKS:
        base_acc = float(baseline[task]["accuracy"])
        merged_acc = float(merged[task]["accuracy"])
        drop_pp = (base_acc - merged_acc) * 100.0
        result[task] = {
            "baseline_accuracy": base_acc,
            "merged_accuracy": merged_acc,
            "drop_pp": drop_pp,
            "n": int(merged[task]["n"]),
            "within_1_5pp": drop_pp <= ACCURACY_LIMIT_PP + 1e-12,
        }
    return result


def _reload_check(
    merged: Mapping[str, np.ndarray],
    config: ModelConfig,
    samples,
    vocab,
    before,
) -> dict:
    MERGED_WEIGHTS.parent.mkdir(parents=True, exist_ok=True)
    save_tensors(MERGED_WEIGHTS, merged)
    loaded = load_tensors(MERGED_WEIGHTS)
    diff = tensor_max_abs_diff(merged, loaded)
    after = predict_all(loaded, config, samples, vocab, config.max_position_embeddings)
    equal = predictions_equal(before, after)
    return {
        "path": str(MERGED_WEIGHTS),
        "max_abs_diff": diff,
        "predictions_identical": equal,
        "pass": diff <= RELOAD_LIMIT + 1e-12 and equal,
    }


def _platform_entries(path: Path) -> list[dict]:
    if path.exists():
        data = read_json(path)
        entries = data.get("entries", [])
        if entries:
            return entries
    ids = ["sea_state", "sensor", "repair"]
    return [
        {"order": list(order), "scale_multipliers": {"sea_state": 1.0, "sensor": 1.0, "repair": 1.0}}
        for order in itertools.permutations(ids)
    ]


def _order_scale_sweep(
    base,
    adapters: Sequence[Adapter],
    config: ModelConfig,
    samples,
    vocab,
    task_data,
    baseline: Mapping[str, Mapping],
    entries: Sequence[dict],
) -> dict:
    per_task: Dict[str, list[float]] = {task: [] for task in TASKS}
    scenarios = []
    default_merged = None
    max_weight_delta = 0.0
    for entry in entries:
        order = list(entry["order"])
        scales = {k: float(v) for k, v in entry.get("scale_multipliers", {}).items()}
        merged, stats = merge_adapters(
            base,
            adapters,
            config,
            budget=DEFAULT_BUDGET,
            scale_overrides=scales,
            input_order=order,
        )
        if default_merged is None:
            default_merged = merged
        else:
            max_weight_delta = max(max_weight_delta, tensor_max_abs_diff(default_merged, merged))
        pred = predict_all(merged, config, samples, vocab, config.max_position_embeddings)
        metrics = evaluate_tasks(pred, task_data)
        scenario = {
            "order": order,
            "scale_multipliers": scales,
            "accuracy": {task: float(metrics[task]["accuracy"]) for task in TASKS},
            "max_abs_base_diff": stats["max_abs_base_diff"],
        }
        scenarios.append(scenario)
        for task in TASKS:
            per_task[task].append(float(metrics[task]["accuracy"]))
    summary = {}
    for task in TASKS:
        values = per_task[task]
        best = max(values)
        worst = min(values)
        span_pp = (best - worst) * 100.0
        worst_drop_pp = (float(baseline[task]["accuracy"]) - worst) * 100.0
        summary[task] = {
            "min_accuracy": worst,
            "max_accuracy": best,
            "span_pp": span_pp,
            "span_within_2pp": span_pp <= SPAN_LIMIT_PP + 1e-12,
            "worst_drop_pp": worst_drop_pp,
            "worst_within_1_5pp": worst_drop_pp <= ACCURACY_LIMIT_PP + 1e-12,
        }
    return {
        "scenario_count": len(scenarios),
        "scenarios": scenarios,
        "max_merge_weight_delta": max_weight_delta,
        "all_merge_weights_identical": max_weight_delta <= RELOAD_LIMIT + 1e-12,
        "per_task": summary,
        "pass": all(
            item["span_within_2pp"] and item["worst_within_1_5pp"]
            for item in summary.values()
        ),
    }


def _budget_sweep(
    base,
    adapters: Sequence[Adapter],
    config: ModelConfig,
    samples,
    vocab,
    task_data,
    baseline: Mapping[str, Mapping],
) -> dict:
    results = {}
    for label, budget, limit in (
        ("near_1e_6", 1.0e-6, ACCURACY_LIMIT_PP),
        ("at_1e_3", 1.0e-3, TIGHT_LIMIT_PP),
    ):
        merged, stats = merge_adapters(base, adapters, config, budget=budget)
        pred = predict_all(merged, config, samples, vocab, config.max_position_embeddings)
        metrics = evaluate_tasks(pred, task_data)
        table = _task_table(baseline, metrics)
        results[label] = {
            "requested_budget": budget,
            "actual_max_abs_base_diff": stats["max_abs_base_diff"],
            "diff_within_1e_6_to_1e_3": 1.0e-6 - 1e-12
            <= stats["max_abs_base_diff"]
            <= 1.0e-3 + 1e-12,
            "tasks": table,
            "required_limit_pp": limit,
            "pass": all(item["drop_pp"] <= limit + 1e-12 for item in table.values())
            and 1.0e-6 - 1e-12 <= stats["max_abs_base_diff"] <= 1.0e-3 + 1e-12,
        }
    over_budget_code = None
    try:
        merge_adapters(base, adapters, config, budget=1.0001e-3)
    except BusinessError as exc:
        over_budget_code = exc.code
    results["over_1e_3"] = {
        "requested_budget": 1.0001e-3,
        "rejected": over_budget_code == E_BASE_DIFF_BUDGET,
        "error_code": over_budget_code,
        "pass": over_budget_code == E_BASE_DIFF_BUDGET,
    }
    return results


def _adapter_validation_selftest(
    base,
    config: ModelConfig,
    adapters: Sequence[Adapter],
) -> dict:
    adapter = adapters[0]
    tensors = {key: value.copy() for key, value in adapter.tensors.items()}
    prefix = adapter.declared_targets[0]
    b = tensors[f"{prefix}.lora_B"]
    # Wrong input dimension on B: declare a shape that cannot match the base.
    tensors[f"{prefix}.lora_B"] = np.zeros((b.shape[0] + 1, b.shape[1]), dtype=b.dtype)
    bad = Adapter(
        adapter_id="corrupt_declaration_demo",
        task=adapter.task,
        rank=adapter.rank,
        alpha=adapter.alpha,
        target_modules=list(adapter.target_modules),
        tensors=tensors,
        declared_targets=list(adapter.declared_targets),
        target_prefix=dict(adapter.target_prefix),
    )
    code = None
    identified = None
    try:
        validate_adapter(bad, base, config)
    except BusinessError as exc:
        code = exc.code
        identified = exc.adapter_id
    return {
        "corrupt_adapter_id": "corrupt_declaration_demo",
        "expected_code": E_ADAPTER_SHAPE,
        "actual_code": code,
        "identified_adapter": identified,
        "pass": code == E_ADAPTER_SHAPE and identified == "corrupt_declaration_demo",
    }


def _write_review_csv(path: Path, samples, rows, selected_ids: Sequence[str]) -> None:
    by_id = {row.sample_id: row for row in rows}
    sample_by_id = {sample.sample_id: sample for sample in samples}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as fh:
        writer = csv.writer(fh)
        writer.writerow(
            [
                "sample_id",
                "source_id",
                "sea_pred",
                "sea_conf",
                "sensor_pred",
                "sensor_conf",
                "repair_pred",
                "repair_conf",
                "conflict_type",
                "verdict",
                "attribution",
                "review_score",
                "gold_conflict_type",
                "gold_verdict",
            ]
        )
        for sample_id in selected_ids:
            row = by_id[sample_id]
            sample = sample_by_id[sample_id]
            writer.writerow(
                [
                    row.sample_id,
                    row.source_id,
                    row.sea_pred,
                    f"{row.sea_conf:.6f}",
                    row.sensor_pred,
                    f"{row.sensor_conf:.6f}",
                    row.repair_pred,
                    f"{row.repair_conf:.6f}",
                    row.conflict_type or "",
                    row.verdict,
                    row.attribution,
                    f"{row.review_score:.6f}",
                    sample.gold_conflict_type or "",
                    sample.gold_verdict,
                ]
            )


def _write_predictions(path: Path, samples, predictions, rows, low_ids, coverage_ids) -> None:
    by_id = {row.sample_id: row for row in rows}
    low = set(low_ids)
    coverage = set(coverage_ids)
    maps = {
        task: {
            sample_id: (int(predictions[task].pred[i]), float(predictions[task].prob[i].max()))
            for i, sample_id in enumerate(predictions[task].sample_ids)
        }
        for task in TASKS
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        for sample in samples:
            row = by_id[sample.sample_id]
            payload = {
                "sample_id": sample.sample_id,
                "source_id": sample.source_id,
                "observed_at": sample.observed_at,
                "gold_labels": dict(sample.labels),
                "predictions": {
                    task: {"label": maps[task][sample.sample_id][0], "confidence": maps[task][sample.sample_id][1]}
                    for task in TASKS
                },
                "unique_verdict": row.verdict,
                "attribution": row.attribution,
                "conflict": row.conflict,
                "conflict_type": row.conflict_type,
                "review_low_ratio": sample.sample_id in low,
                "review_coverage": sample.sample_id in coverage,
                "gold_conflict_type": sample.gold_conflict_type,
                "gold_verdict": sample.gold_verdict,
            }
            fh.write(json.dumps(payload, ensure_ascii=False) + "\n")


def _markdown(report: Mapping) -> str:
    lines: list[str] = []
    lines.append("# 海洋浮标 LoRA 合并验收报告")
    lines.append("")
    lines.append(f"- 生成时间：{report['generated_at']}")
    lines.append(f"- 总体结论：**{'通过' if report['overall_pass'] else '不通过'}**")
    lines.append(f"- 基座：4 层，hidden=64，heads=4，intermediate=128，vocab={report['model']['vocab_size']}")
    lines.append(f"- 验收样本：{report['sample_integrity']['total_samples']} 条")
    lines.append("")
    lines.append("## 1. 适配器读取与维度校验")
    lines.append("")
    lines.append("| 适配器 | 任务 | rank | alpha | target 数 | 声明缩放 |")
    lines.append("|---|---|---:|---:|---:|---:|")
    for item in report["adapters"]:
        lines.append(
            f"| {item['adapter_id']} | {item['task']} | {item['rank']} | "
            f"{item['alpha']:g} | {len(item['target_modules'])} | {item['declared_scaling']:g} |"
        )
    lines.append("")
    lines.append(
        f"维度错误自检：`{report['adapter_validation_selftest']['actual_code']}`，"
        f"定位适配器 `{report['adapter_validation_selftest']['identified_adapter']}`。"
    )
    lines.append("")
    lines.append("## 2. 三类任务准确率")
    lines.append("")
    lines.append("| 任务 | 基线适配器 | 单独适配器基线 | 合并后 | 下降 (pp) | 样本数 | ≤1.5pp |")
    lines.append("|---|---|---:|---:|---:|---:|---|")
    for task, item in report["accuracy"].items():
        lines.append(
            f"| {task} | {item.get('baseline_adapter', task)} | {item['baseline_accuracy']:.4f} | {item['merged_accuracy']:.4f} | "
            f"{item['drop_pp']:.3f} | {item['n']} | {'是' if item['within_1_5pp'] else '否'} |"
        )
    lines.append("")
    lines.append("## 3. 落盘/重载一致性")
    lines.append("")
    reload_info = report["reload"]
    lines.append(
        f"逐元素最大差异 `{reload_info['max_abs_diff']:.3e}`（要求 ≤1e-6），"
        f"三类判定完全一致：{'是' if reload_info['predictions_identical'] else '否'}。"
    )
    lines.append("")
    lines.append("## 4. 合并顺序与缩放系数回放")
    lines.append("")
    lines.append("| 任务 | 最差 | 最好 | 跨度 (pp) | 最差下降 (pp) | 结果 |")
    lines.append("|---|---:|---:|---:|---:|---|")
    for task, item in report["order_scale"]["per_task"].items():
        lines.append(
            f"| {task} | {item['min_accuracy']:.4f} | {item['max_accuracy']:.4f} | "
            f"{item['span_pp']:.3f} | {item['worst_drop_pp']:.3f} | "
            f"{'通过' if item['span_within_2pp'] and item['worst_within_1_5pp'] else '失败'} |"
        )
    lines.append("")
    lines.append(f"回放场景数：{report['order_scale']['scenario_count']}；"
                 f"所有场景合并权重一致：{'是' if report['order_scale']['all_merge_weights_identical'] else '否'}。")
    lines.append("")
    lines.append("## 5. 基座参数差异预算")
    lines.append("")
    lines.append("| 场景 | 实际最大差异 | 准确率下降上限 | 结果 |")
    lines.append("|---|---:|---:|---|")
    for label, item in report["base_diff"].items():
        if label == "over_1e_3":
            lines.append(
                f"| 超过 1e-3 | 拒绝 | 业务错误码 `{item['error_code']}` | "
                f"{'通过' if item['pass'] else '失败'} |"
            )
        else:
            max_drop = max(v["drop_pp"] for v in item["tasks"].values())
            lines.append(
                f"| {label} | {item['actual_max_abs_base_diff']:.3e} | "
                f"{max_drop:.3f}pp / {item['required_limit_pp']:.1f}pp | "
                f"{'通过' if item['pass'] else '失败'} |"
            )
    lines.append("")
    lines.append("## 6. 冲突判定与人工复核")
    lines.append("")
    conflict = report["conflict"]
    lines.append(
        f"预测冲突样本 {conflict['conflict_samples']} / {conflict['total_samples']} "
        f"({conflict['conflict_ratio'] * 100:.2f}%)，≤30%：{'是' if conflict['under_30_percent'] else '否'}。"
    )
    lines.append("")
    lines.append("| 策略 | 比例 | 复核数 | 真冲突命中率 | 判定改判率 | 覆盖全部冲突类型 | 最大归因占比 |")
    lines.append("|---|---:|---:|---:|---:|---|---:|")
    for label, item in report["review"].items():
        coverage_cell = (
            ("是" if item["covers_all_conflict_types"] else "否")
            if item.get("coverage_requirement_applies", True)
            else "不适用"
        )
        lines.append(
            f"| {label} | {item['actual_ratio'] * 100:.2f}% | {item['selected_n']} | "
            f"{item['gold_conflict_precision'] * 100:.1f}% | "
            f"{item['verdict_correction_precision'] * 100:.1f}% | "
            f"{coverage_cell} | "
            f"{item['max_attribution_share'] * 100:.1f}% |"
        )
    lines.append("")
    lines.append("## 7. 耗时与峰值内存")
    lines.append("")
    resource_info = report["resource"]
    lines.append(
        f"端到端耗时 `{resource_info['elapsed_sec']:.2f}s`，峰值 RSS "
        f"`{resource_info['peak_mem_mib']:.1f} MiB`；允许组合："
        f"≤{resource_info['allowed_mem_mib']:.0f} MiB / ≤{resource_info['allowed_sec']:.0f}s。"
    )
    lines.append("")
    lines.append("## 8. 样本完整性与不一致清单")
    lines.append("")
    integrity = report["sample_integrity"]
    lines.append(
        f"样本总数 {integrity['total_samples']}；不一致条目 {integrity['inconsistency_count']}；"
        f"清单 SHA256 `{integrity['inconsistency_sha256']}`。"
    )
    lines.append("")
    lines.append("| 任务 | 有效标注 | 缺失 | 覆盖率 |")
    lines.append("|---|---:|---:|---:|")
    for task, item in integrity["label_coverage"]["tasks"].items():
        lines.append(
            f"| {task} | {item['labelled']} | {item['missing']} | {item['coverage'] * 100:.2f}% |"
        )
    lines.append("")
    lines.append("## 业务错误码")
    lines.append("")
    for code, description in report["business_error_codes"].items():
        lines.append(f"- `{code}`：{description}")
    lines.append("")
    lines.append("## 检查明细")
    lines.append("")
    lines.append("| 检查 | 结果 |")
    lines.append("|---|---|")
    for item in report["checks"]:
        lines.append(f"| {item['name']} | {'PASS' if item['pass'] else 'FAIL'} |")
    lines.append("")
    return "\n".join(lines)


def run_acceptance(
    *,
    base_weights_path: Path = BASE_WEIGHTS,
    base_config_path: Path = BASE_CONFIG,
    adapter_dir: Path = ADAPTER_DIR,
    samples_db: Path = SAMPLES_DB,
    vocab_path: Path = VOCAB,
    report_dir: Path = REPORT_DIR,
    budget: float = DEFAULT_BUDGET,
) -> dict:
    started = time.perf_counter()
    recorder = AcceptanceRecorder()
    config = ModelConfig.from_dict(read_json(base_config_path))
    base = load_tensors(base_weights_path)
    vocab = load_vocab(vocab_path)
    samples = load_samples(samples_db)
    validate_sample_batch(samples, 600)
    task_data = build_all_task_data(samples, vocab, config.max_position_embeddings)

    missing_base = [name for name in base_parameter_names(config) if name not in base]
    expected_base_keys = set(base_parameter_names(config))
    extra_base = sorted(set(base) - expected_base_keys)
    shape_errors = base_shape_errors(config, base)
    recorder.check(
        "base_weight_keys_match_config",
        not missing_base and not extra_base and not shape_errors,
        {
            "missing": missing_base[:8],
            "extra": extra_base[:8],
            "shape_errors": shape_errors[:8],
            "parameter_count": int(sum(v.size for v in base.values())),
        },
    )
    recorder.check(
        "sample_batch_is_600_with_traceable_ids",
        len(samples) == 600 and all(s.sample_id and s.source_id for s in samples),
        {"total": len(samples)},
    )

    adapters = [load_adapter(path, base, config) for path in builtin_adapter_paths(adapter_dir)]
    adapters = sorted(adapters, key=lambda item: item.adapter_id)
    by_task = {adapter.task: adapter for adapter in adapters}
    recorder.check(
        "all_three_adapters_loaded_and_dimensionally_valid",
        set(by_task) == set(TASKS),
        {
            "adapters": [
                {
                    "adapter_id": adapter.adapter_id,
                    "task": adapter.task,
                    "rank": adapter.rank,
                    "alpha": adapter.alpha,
                    "declared_scaling": adapter.declared_scale,
                    "target_modules": adapter.declared_targets,
                }
                for adapter in adapters
            ]
        },
    )
    selftest = _adapter_validation_selftest(base, config, adapters)
    recorder.check("dimension_mismatch_is_rejected_with_adapter_id", selftest["pass"], selftest)

    # Individual adapter baselines.
    base_predictions = predict_all(base, config, samples, vocab, config.max_position_embeddings)
    base_metrics = evaluate_tasks(base_predictions, task_data)
    baseline_metrics: Dict[str, dict] = {}
    single_adapter_metrics: Dict[str, dict] = {}
    for task in TASKS:
        adapter = by_task[task]
        weights = raw_single_adapter_weights(base, adapter)
        predictions = predict_all(weights, config, samples, vocab, config.max_position_embeddings)
        metrics = evaluate_tasks(predictions, task_data)
        single_adapter_metrics[task] = metrics
        baseline_metrics[task] = metrics[task]

    merged, merge_stats = merge_adapters(base, adapters, config, budget=budget)
    MERGE_STATS.parent.mkdir(parents=True, exist_ok=True)
    write_json(MERGE_STATS, merge_stats)
    merged_predictions = predict_all(merged, config, samples, vocab, config.max_position_embeddings)
    merged_metrics = evaluate_tasks(merged_predictions, task_data)
    uncovered = [name for name in base if name not in merge_stats["coverage"]]
    uncovered_changed = {
        name: float(np.max(np.abs(merged[name].astype(np.float64) - base[name].astype(np.float64))))
        for name in uncovered
        if float(np.max(np.abs(merged[name].astype(np.float64) - base[name].astype(np.float64)))) > 0
    }
    single_covered = [
        module for module, adapter_ids in merge_stats["coverage"].items() if len(adapter_ids) == 1
    ]
    single_covered_changed = {
        module: merge_stats["per_module_max_abs_diff"].get(module, 0.0) > 0.0
        for module in single_covered
    }
    recorder.check(
        "uncovered_base_modules_are_not_invented",
        not uncovered_changed,
        {
            "uncovered_count": len(uncovered),
            "changed": sorted(uncovered_changed)[:8],
        },
    )
    recorder.check(
        "single_adapter_only_modules_are_merged",
        all(single_covered_changed.values()),
        {
            "single_covered_count": len(single_covered),
            "all_changed": all(single_covered_changed.values()),
            "samples": dict(list(sorted(single_covered_changed.items()))[:8]),
        },
    )
    accuracy = _task_table(baseline_metrics, merged_metrics)
    for task in TASKS:
        accuracy[task]["baseline_adapter"] = by_task[task].adapter_id
    recorder.check(
        "three_task_accuracy_drop_each_at_most_1_5pp",
        all(item["within_1_5pp"] for item in accuracy.values()),
        accuracy,
    )

    reload_info = _reload_check(merged, config, samples, vocab, merged_predictions)
    recorder.check("save_reload_diff_le_1e_6_and_predictions_identical", reload_info["pass"], reload_info)

    entries = _platform_entries(PLATFORM_MERGE_LOG)
    order_scale = _order_scale_sweep(
        base,
        adapters,
        config,
        samples,
        vocab,
        task_data,
        baseline_metrics,
        entries,
    )
    recorder.check(
        "order_and_scale_span_at_most_2pp_per_task_and_within_1_5pp",
        order_scale["pass"],
        {"per_task": order_scale["per_task"], "scenario_count": order_scale["scenario_count"]},
    )
    recorder.check(
        "order_and_scale_merge_weights_are_canonical",
        order_scale["all_merge_weights_identical"],
        {"max_merge_weight_delta": order_scale["max_merge_weight_delta"]},
    )

    base_diff = _budget_sweep(
        base,
        adapters,
        config,
        samples,
        vocab,
        task_data,
        baseline_metrics,
    )
    recorder.check(
        "base_diff_near_1e_6_accuracy_within_1_5pp",
        base_diff["near_1e_6"]["pass"],
        base_diff["near_1e_6"],
    )
    recorder.check(
        "base_diff_at_1e_3_accuracy_drop_at_most_0_5pp",
        base_diff["at_1e_3"]["pass"],
        base_diff["at_1e_3"],
    )
    recorder.check(
        "base_diff_over_1e_3_rejected",
        base_diff["over_1e_3"]["pass"],
        base_diff["over_1e_3"],
    )

    rows = adjudicate(samples, merged_predictions)
    conflict = conflict_summary(samples, rows)
    recorder.check(
        "predicted_conflict_share_at_most_30_percent",
        conflict["under_30_percent"],
        conflict,
    )
    low_review = build_review_list(samples, rows, 0.05)
    coverage_review = build_review_list(samples, rows, 0.07)
    low_ok = (
        0.04 <= low_review["actual_ratio"] <= 0.10
        and low_review["verdict_correction_precision"] >= 0.5
        and low_review["gold_conflict_precision"] >= 0.5
        and low_review["not_single_task_compression"]
    )
    coverage_ok = (
        0.06 <= coverage_review["actual_ratio"] <= 0.10
        and coverage_review["covers_all_conflict_types"]
        and coverage_review["not_single_task_compression"]
    )
    recorder.check("review_low_ratio_yield_and_diversity", low_ok, low_review)
    recorder.check("review_coverage_mode_types_and_diversity", coverage_ok, coverage_review)
    recorder.check(
        "review_list_does_not_change_accuracy_denominator",
        all(
            merged_metrics[task]["n"] == task_data[task].__len__()
            for task in TASKS
        ),
        {task: {"accuracy_n": merged_metrics[task]["n"], "labelled_n": len(task_data[task])} for task in TASKS},
    )

    inconsistency = inconsistency_list(samples)
    inconsistency_json = json.dumps(inconsistency, ensure_ascii=False, sort_keys=True)
    integrity = {
        "total_samples": len(samples),
        "inconsistency_count": len(inconsistency),
        "inconsistency_sha256": hashlib.sha256(inconsistency_json.encode("utf-8")).hexdigest(),
        "label_coverage": label_coverage(samples),
        "inconsistency_items": inconsistency,
    }
    recorder.check(
        "missing_labels_excluded_and_inconsistency_list_is_static",
        all(
            len(task_data[task]) == integrity["label_coverage"]["tasks"][task]["labelled"]
            for task in TASKS
        ),
        {
            "task_n": {task: len(task_data[task]) for task in TASKS},
            "inconsistency_count": len(inconsistency),
            "inconsistency_sha256": integrity["inconsistency_sha256"],
        },
    )

    elapsed = time.perf_counter() - started
    peak_kib = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mib = peak_kib / 1024.0
    if elapsed <= 240:
        allowed_mem = 384.0
        allowed_sec = 240.0
        tier = "<=4min"
    elif elapsed <= 360:
        allowed_mem = 512.0
        allowed_sec = 360.0
        tier = "4-6min"
    elif elapsed <= 600:
        allowed_mem = 640.0
        allowed_sec = 600.0
        tier = "6-10min"
    else:
        allowed_mem = 0.0
        allowed_sec = 600.0
        tier = ">10min"
    resource_info = {
        "elapsed_sec": elapsed,
        "peak_mem_mib": peak_mib,
        "tier": tier,
        "allowed_mem_mib": allowed_mem,
        "allowed_sec": allowed_sec,
        "pass": elapsed <= 600 and peak_mib <= allowed_mem,
    }
    recorder.check("runtime_and_peak_memory_combination", resource_info["pass"], resource_info)

    report_dir.mkdir(parents=True, exist_ok=True)
    _write_review_csv(report_dir / "review_list_low.csv", samples, rows, low_review["reviewed_sample_ids"])
    _write_review_csv(
        report_dir / "review_list_coverage.csv",
        samples,
        rows,
        coverage_review["reviewed_sample_ids"],
    )
    _write_predictions(
        report_dir / "sample_predictions.jsonl",
        samples,
        merged_predictions,
        rows,
        low_review["reviewed_sample_ids"],
        coverage_review["reviewed_sample_ids"],
    )
    write_json(report_dir / "inconsistency_list.json", inconsistency)

    business_error_codes = {
        "E_ADAPTER_CONFIG": "适配器配置缺失或字段非法",
        "E_ADAPTER_RANK": "声明的 rank 非法",
        "E_ADAPTER_SCALE": "声明的 alpha/缩放系数非法",
        "E_ADAPTER_TARGET": "目标模块不在基座配置中",
        "E_ADAPTER_SHAPE": "LoRA A/B 维度与 rank 或基座模块不匹配",
        "E_ADAPTER_KEY": "适配器张量键与 target_modules 不一致",
        "E_BASE_DIM": "基座模块维度非法",
        "E_LABEL_MISSING": "样本缺少任务所需标注，排除并计入不一致清单",
        "E_BASE_DIFF_BUDGET": "基座参数差异预算越界",
        "E_RELOAD_MISMATCH": "落盘/重载一致性失败",
        "E_ACCEPTANCE_FAILED": "验收未通过",
    }
    report = {
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "overall_pass": recorder.all_pass,
        "model": config.as_dict(),
        "environment": {
            "python": platform.python_version(),
            "platform": platform.platform(),
            "numpy": np.__version__,
            "cpu_only": True,
        },
        "input_paths": {
            "base_weights": str(base_weights_path),
            "base_config": str(base_config_path),
            "adapter_dir": str(adapter_dir),
            "samples_db": str(samples_db),
            "vocab": str(vocab_path),
        },
        "adapters": [
            {
                "adapter_id": adapter.adapter_id,
                "task": adapter.task,
                "rank": adapter.rank,
                "alpha": adapter.alpha,
                "declared_scaling": adapter.declared_scale,
                "target_modules": list(adapter.declared_targets),
                "resolved_base_keys": list(adapter.target_modules),
                "max_abs_delta": adapter.max_abs_delta(),
            }
            for adapter in adapters
        ],
        "adapter_validation_selftest": selftest,
        "merge": merge_stats,
        "base_metrics": base_metrics,
        "single_adapter_metrics": single_adapter_metrics,
        "accuracy": accuracy,
        "reload": reload_info,
        "order_scale": order_scale,
        "base_diff": base_diff,
        "conflict": conflict,
        "review": {
            "low_ratio_5pct": low_review,
            "coverage_7pct": coverage_review,
        },
        "resource": resource_info,
        "sample_integrity": integrity,
        "business_error_codes": business_error_codes,
        "checks": recorder.checks,
    }
    write_json(report_dir / "acceptance_report.json", report)
    (report_dir / "acceptance_report.md").write_text(_markdown(report), encoding="utf-8")
    return report


def main() -> int:
    report = run_acceptance()
    print(json.dumps({"overall_pass": report["overall_pass"], "checks": report["checks"]}, ensure_ascii=False, indent=2))
    return 0 if report["overall_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())

