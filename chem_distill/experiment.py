"""Baseline, temperature/weight matrix, recommendation, and report generation."""

from __future__ import annotations

import math
import shutil
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

import numpy as np

from .data import (
    DatasetBundle,
    generate_dataset,
    load_dataset,
    save_dataset,
)
from .losses import kl_divergence, soft_target_entropy
from .model import StudentModel
from .persistence import (
    prepare_run_directory,
    save_checkpoint,
    save_training_result,
    write_csv,
    write_json,
    write_run_index,
)
from .trainer import (
    TASKS,
    TrainingConfig,
    TrainingResult,
    prepare_split,
    train_model,
)


DEFAULT_TEMPERATURES = (0.5, 1.0, 2.0, 4.0, 8.0)
DEFAULT_WEIGHT_PAIRS = (
    (1.0, 1.0),
    (1.0, 4.0),
    (1.0, 10.0),
    (2.0, 0.5),
)

SELECTION_RULE = (
    "先要求两个任务相对各自的单任务基线退化不超过 1 个百分点；"
    "在该可行域内最大化任务增益下限，其次最大化两任务平均增益，"
    "再最小化任务总遗忘幅度；若均不可行，则选任务增益下限最高者。"
)


@dataclass
class ExperimentConfig:
    seed: int = 20261207
    output_dir: str | Path = "artifacts/chemistry-distillation"
    dataset_path: str | Path | None = None
    teacher_temperature: float = 4.0
    phenomenon_train_count: int = 600
    procedure_train_count: int = 60
    phenomenon_heldout_count: int = 240
    procedure_heldout_count: int = 240
    max_len: int = 48
    temperatures: tuple[float, ...] = DEFAULT_TEMPERATURES
    weight_pairs: tuple[tuple[float, float], ...] = DEFAULT_WEIGHT_PAIRS
    epochs: int = 100
    batch_size: int = 24
    learning_rate: float = 0.005
    max_grad_norm: float = 5.0
    embedding_dim: int = 16
    hidden_dim: int = 16
    soft_weight: float = 1.0
    checkpoint_interval: int = 10
    baseline_temperature: float = 2.0
    baseline_soft_weight: float = 1.0
    reference_temperature: float = 1.0
    overwrite: bool = True

    def validate(self) -> None:
        if not self.temperatures or any(
            not math.isfinite(value) or value <= 0.0 for value in self.temperatures
        ):
            raise ValueError("temperatures must be a non-empty list of positive values")
        if not self.weight_pairs:
            raise ValueError("weight_pairs must not be empty")
        for phenomenon_weight, procedure_weight in self.weight_pairs:
            if (
                not math.isfinite(phenomenon_weight)
                or not math.isfinite(procedure_weight)
                or phenomenon_weight < 0.0
                or procedure_weight < 0.0
                or phenomenon_weight == 0.0
                or procedure_weight == 0.0
            ):
                raise ValueError(
                    "each task weight pair must contain positive finite weights"
                )


def _format_config_value(value: float) -> str:
    return f"{float(value):.2f}".replace(".", "p")


def _run_id_multitask(temperature: float, phenomenon_weight: float, procedure_weight: float) -> str:
    return (
        f"mt_T{_format_config_value(temperature)}"
        f"_PH{_format_config_value(phenomenon_weight)}"
        f"_PR{_format_config_value(procedure_weight)}"
    )


def _train_and_save(
    *,
    bundle: DatasetBundle,
    config: TrainingConfig,
    output_dir: Path,
    run_id: str,
    kind: str,
    dataset_path: Path,
    overwrite: bool,
    extra: Mapping[str, Any],
) -> tuple[TrainingResult, dict[str, Any], Path]:
    run_dir = prepare_run_directory(output_dir, run_id, overwrite=overwrite)
    checkpoint_entries: list[dict[str, Any]] = []
    config_dict = config.as_dict()

    def checkpoint_callback(
        epoch: int,
        model: StudentModel,
        optimizer: Any,
        history_entry: Mapping[str, Any],
    ) -> None:
        checkpoint_entries.append(
            save_checkpoint(
                run_dir,
                epoch,
                model,
                optimizer,
                history_entry,
                dataset_fingerprint=bundle.dataset_fingerprint,
                config=config_dict,
            )
        )

    result = train_model(
        bundle,
        config,
        checkpoint_callback=checkpoint_callback,
    )
    summary = save_training_result(
        run_dir,
        run_id=run_id,
        kind=kind,
        bundle=bundle,
        result=result,
        dataset_path=str(dataset_path),
        checkpoint_entries=checkpoint_entries,
        extra=extra,
    )
    return result, summary, run_dir


def _task_record(
    *,
    summary: Mapping[str, Any],
    metrics: Mapping[str, Any],
    baselines: Mapping[str, float],
) -> dict[str, Any]:
    config = metrics["config"]
    history = metrics["history"]
    record: dict[str, Any] = {
        "run_id": summary["run_id"],
        "temperature": float(config["temperature"]),
        "phenomenon_weight": float(config["phenomenon_weight"]),
        "procedure_weight": float(config["procedure_weight"]),
        "target_entropy": dict(metrics["target_entropy"]),
    }

    for task in TASKS:
        accuracy = float(metrics["final_accuracy"][task])
        baseline = float(baselines[task])
        gain = accuracy - baseline
        forgetting = max(0.0, -gain)
        grad_norms = [
            float(entry["tasks"][task]["grad_norm"])
            for entry in history
            if entry["tasks"].get(task, {}).get("grad_norm") is not None
        ]
        record[task] = {
            "accuracy": accuracy,
            "baseline_accuracy": baseline,
            "gain": gain,
            "degradation": max(0.0, -gain),
            "forgetting": forgetting,
            "mean_grad_norm": float(np.mean(grad_norms)) if grad_norms else None,
            "best_accuracy": float(metrics["best_accuracy"][task]),
            "best_epoch": int(metrics["best_epoch"][task]),
            "target_entropy": float(metrics["target_entropy"][task]),
        }
    record["minimum_task_gain"] = min(
        record[task]["gain"] for task in TASKS
    )
    record["mean_task_gain"] = float(np.mean([record[task]["gain"] for task in TASKS]))
    record["total_forgetting"] = float(
        np.sum([record[task]["forgetting"] for task in TASKS])
    )
    return record


def _selection_key(record: Mapping[str, Any]) -> tuple[float, ...]:
    task_gains = [float(record[task]["gain"]) for task in TASKS]
    feasible = all(gain >= -0.01 for gain in task_gains)
    return (
        1.0 if feasible else 0.0,
        float(record["minimum_task_gain"]),
        float(record["mean_task_gain"]),
        -float(record["total_forgetting"]),
        -float(record["temperature"]),
    )


def _temperature_gradient_profile(
    bundle: DatasetBundle,
    config: ExperimentConfig,
    temperatures: Sequence[float],
) -> dict[str, Any]:
    """Measure target entropy and KL-only gradient norm at a common init."""
    train_split = prepare_split(bundle, "train")
    num_classes = {task: bundle.tasks[task]["num_classes"] for task in TASKS}
    model = StudentModel(
        len(bundle.vocabulary),
        num_classes,
        max_len=bundle.max_len,
        embedding_dim=config.embedding_dim,
        hidden_dim=config.hidden_dim,
        seed=config.seed,
    )

    points: list[dict[str, Any]] = []
    for temperature in sorted(float(value) for value in set(temperatures)):
        entry: dict[str, Any] = {
            "temperature": temperature,
            "temperature_squared_scale": temperature**2,
            "tasks": {},
        }
        for task in TASKS:
            indices = train_split.task_indices(task)
            if indices.size == 0:
                continue
            # A fixed prefix keeps the diagnostic independent of minibatch order.
            diagnostic_indices = indices[: min(32, indices.size)]
            logits, _ = model.forward(train_split.tokens[diagnostic_indices])
            task_soft = train_split.soft_labels[diagnostic_indices][
                :, : model.num_classes[task]
            ]
            entropy = soft_target_entropy(
                task_soft, temperature
            )
            kl_value, gradient = kl_divergence(
                task_soft,
                logits[task],
                temperature,
            )
            scaled = temperature**2 * config.soft_weight * gradient
            entry["tasks"][task] = {
                "soft_target_entropy": entropy,
                "kl": kl_value,
                "scaled_kl": config.soft_weight * temperature**2 * kl_value,
                "kl_logit_gradient_norm": float(np.linalg.norm(scaled)),
            }
        mean_entropy = float(
            np.mean([entry["tasks"][task]["soft_target_entropy"] for task in entry["tasks"]])
        )
        mean_gradient_norm = float(
            np.mean([entry["tasks"][task]["kl_logit_gradient_norm"] for task in entry["tasks"]])
        )
        entry["mean_soft_target_entropy"] = mean_entropy
        entry["mean_kl_logit_gradient_norm"] = mean_gradient_norm
        points.append(entry)

    entropy_values = [point["mean_soft_target_entropy"] for point in points]
    gradient_values = [point["mean_kl_logit_gradient_norm"] for point in points]
    scale_values = [point["temperature_squared_scale"] for point in points]
    return {
        "points": points,
        "entropy_nondecreasing_with_temperature": bool(
            all(left <= right + 1.0e-12 for left, right in zip(entropy_values, entropy_values[1:]))
        ),
        "temperature_squared_scale_nondecreasing": bool(
            all(left <= right + 1.0e-12 for left, right in zip(scale_values, scale_values[1:]))
        ),
        "observed_gradient_norm_nondecreasing": bool(
            all(
                left <= right + 1.0e-12
                for left, right in zip(gradient_values, gradient_values[1:])
            )
        ),
        "note": (
            "entropy and the implemented T^2 loss scale should be monotone in T; "
            "the actual KL logit-gradient can be non-monotone when student-teacher "
            "peaks change direction, so observed accuracy remains the primary evidence."
        ),
    }


def _build_imbalance_audit(
    bundle: DatasetBundle,
    record: Mapping[str, Any],
    baselines: Mapping[str, float],
) -> dict[str, Any]:
    phenomenon_count = int(bundle.counts["train"]["phenomenon"])
    procedure_count = int(bundle.counts["train"]["procedure"])
    total = phenomenon_count + procedure_count
    ratio = (
        float(phenomenon_count / procedure_count) if procedure_count else None
    )
    procedure_gain = float(record["procedure"]["gain"])
    phenomenon_gain = float(record["phenomenon"]["gain"])
    visible = bool(
        ratio is not None
        and ratio > 1.0
        and procedure_gain < 0.0
        and procedure_gain < phenomenon_gain
    )
    interpretation = (
        "自然 1:1 任务权重下，少数步骤任务出现独立退化，而多数现象任务没有"
        "同等退化；这一固定种子结果与样本量失衡导致优化偏置的假设一致。"
        if visible
        else
        "该自然参考配置未出现“少数步骤任务独立退化、多数现象任务不退化”的模式，"
        "因此不能仅凭这组留出准确率把差异归因于样本量失衡；仍需结合温度与权重"
        "敏感性表判断。"
    )
    return {
        "train_counts": {"phenomenon": phenomenon_count, "procedure": procedure_count},
        "heldout_counts": dict(bundle.counts["heldout"]),
        "procedure_train_share": float(procedure_count / total) if total else 0.0,
        "phenomenon_to_procedure_ratio": ratio,
        "reference_config": {
            "temperature": float(record["temperature"]),
            "phenomenon_weight": float(record["phenomenon_weight"]),
            "procedure_weight": float(record["procedure_weight"]),
        },
        "task_accuracy_accounting": {
            task: {
                "train_count": int(bundle.counts["train"][task]),
                "heldout_count": int(bundle.counts["heldout"][task]),
                "baseline_accuracy": float(baselines[task]),
                "joint_accuracy": float(record[task]["accuracy"]),
                "gain": float(record[task]["gain"]),
                "forgetting": float(record[task]["forgetting"]),
            }
            for task in TASKS
        },
        "task_gain_gap_procedure_minus_phenomenon": procedure_gain - phenomenon_gain,
        "size_imbalance_is_visible": visible,
        "interpretation": interpretation,
    }


def _recommendation_payload(
    *,
    bundle: DatasetBundle,
    records: Sequence[Mapping[str, Any]],
    baselines: Mapping[str, float],
    baseline_summaries: Mapping[str, Mapping[str, Any]],
    reference_record: Mapping[str, Any],
    temperature_profile: Mapping[str, Any],
    imbalance_audit: Mapping[str, Any],
    dataset_path: Path,
) -> dict[str, Any]:
    feasible = [
        record
        for record in records
        if all(float(record[task]["gain"]) >= -0.01 for task in TASKS)
    ]
    pool = feasible if feasible else list(records)
    recommended = max(pool, key=_selection_key)
    recommended_gains = {task: float(recommended[task]["gain"]) for task in TASKS}
    recommended_forgetting = {
        task: float(recommended[task]["forgetting"]) for task in TASKS
    }
    reference_gains = {task: float(reference_record[task]["gain"]) for task in TASKS}
    natural_records = [
        record
        for record in records
        if abs(float(record["phenomenon_weight"]) - 1.0) < 1.0e-12
        and abs(float(record["procedure_weight"]) - 1.0) < 1.0e-12
    ]
    natural_records.sort(key=lambda record: float(record["temperature"]))
    low_natural = natural_records[0]
    high_natural = natural_records[-1]
    low_entropy = float(
        np.mean([low_natural[task]["target_entropy"] for task in TASKS])
    )
    high_entropy = float(
        np.mean([high_natural[task]["target_entropy"] for task in TASKS])
    )
    if imbalance_audit["size_imbalance_is_visible"]:
        reference_interpretation = (
            "自然 1:1 任务权重下步骤出现独立负增益，而现象任务未同等退化；"
            "固定种子指标支持样本量失衡偏置，并通过提高步骤权重验证可恢复性。"
        )
    else:
        reference_interpretation = (
            "自然 1:1 任务权重下没有复现“仅少数步骤任务退化”的模式；"
            "该批固定种子证据不足以单独支持样本量失衡归因。"
        )

    evidence: list[str] = [
        (
            f"数据含 {bundle.counts['train']['phenomenon']} 条现象描述训练样本与 "
            f"{bundle.counts['train']['procedure']} 条操作步骤训练样本；"
            "留出集两任务各 240 条，按任务分别计算准确率。"
        ),
        (
            "单任务基线以相同学生结构、相同固定种子与相同教师软目标温度独立训练，"
            f"现象基线准确率 {baselines['phenomenon']:.3f}，"
            f"步骤基线准确率 {baselines['procedure']:.3f}。"
        ),
        (
            f"自然权重、T={reference_record['temperature']:.1f} 的联合参考配置下，"
            f"现象增益 {reference_gains['phenomenon']:+.3f}，"
            f"步骤增益 {reference_gains['procedure']:+.3f}。"
            f"{reference_interpretation}"
        ),
        (
            f"推荐配置 {recommended['run_id']} 的联合准确率为 "
            f"现象 {recommended['phenomenon']['accuracy']:.3f}、"
            f"步骤 {recommended['procedure']['accuracy']:.3f}；"
            f"相对基线增益 {recommended_gains['phenomenon']:+.3f} / "
            f"{recommended_gains['procedure']:+.3f}，"
            f"遗忘幅度 {recommended_forgetting['phenomenon']:.3f} / "
            f"{recommended_forgetting['procedure']:.3f}。"
        ),
        (
            "T^2 缩放与软目标平均熵随温度变化的检查结果已写入 "
            "temperature_diagnostics.json；温度只改变软监督的平滑度和缩放，"
            "不能单独替代真实留出准确率与遗忘幅度的比较。"
        ),
        (
            f"自然 1:1 权重下，T={low_natural['temperature']:.1f} 的两任务平均软目标熵为 "
            f"{low_entropy:.4f}，T={high_natural['temperature']:.1f} 时为 "
            f"{high_entropy:.4f}；实现中的 T^2 缩放单调增加。"
            f"初始化处实际 KL logit 梯度范数随温度单调："
            f"{temperature_profile['observed_gradient_norm_nondecreasing']}，"
            "因此推荐不依赖“梯度必然随温度单调”的假设。"
        ),
    ]
    for task in TASKS:
        evidence.append(
            f"{task} 在推荐配置下的软目标熵为 {recommended[task]['target_entropy']:.4f}，"
            f"训练期平均逐任务梯度范数为 "
            f"{recommended[task]['mean_grad_norm'] if recommended[task]['mean_grad_norm'] is not None else float('nan'):.4f}。"
        )

    return {
        "schema_version": 1,
        "selection_rule": SELECTION_RULE,
        "recommended_run_id": recommended["run_id"],
        "recommended_config": {
            "temperature": recommended["temperature"],
            "phenomenon_weight": recommended["phenomenon_weight"],
            "procedure_weight": recommended["procedure_weight"],
        },
        "recommended_task_results": {
            task: {
                "accuracy": recommended[task]["accuracy"],
                "baseline_accuracy": recommended[task]["baseline_accuracy"],
                "gain": recommended[task]["gain"],
                "forgetting": recommended[task]["forgetting"],
                "target_entropy": recommended[task]["target_entropy"],
                "mean_grad_norm": recommended[task]["mean_grad_norm"],
            }
            for task in TASKS
        },
        "feasible_config_count": len(feasible),
        "baseline_run_ids": {
            task: baseline_summaries[task]["run_id"] for task in TASKS
        },
        "baselines": {task: float(baselines[task]) for task in TASKS},
        "reference_run_id": reference_record["run_id"],
        "temperature_diagnostics": temperature_profile,
        "imbalance_audit": imbalance_audit,
        "evidence": evidence,
        "dataset_path": str(dataset_path),
        "dataset_fingerprint": bundle.dataset_fingerprint,
    }


def _sensitivity_rows(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for record in records:
        rows.append(
            {
                "run_id": record["run_id"],
                "temperature": record["temperature"],
                "phenomenon_weight": record["phenomenon_weight"],
                "procedure_weight": record["procedure_weight"],
                "phenomenon_accuracy": record["phenomenon"]["accuracy"],
                "phenomenon_gain": record["phenomenon"]["gain"],
                "phenomenon_forgetting": record["phenomenon"]["forgetting"],
                "procedure_accuracy": record["procedure"]["accuracy"],
                "procedure_gain": record["procedure"]["gain"],
                "procedure_forgetting": record["procedure"]["forgetting"],
                "phenomenon_entropy": record["phenomenon"]["target_entropy"],
                "procedure_entropy": record["procedure"]["target_entropy"],
                "phenomenon_mean_grad_norm": record["phenomenon"]["mean_grad_norm"],
                "procedure_mean_grad_norm": record["procedure"]["mean_grad_norm"],
                "minimum_task_gain": record["minimum_task_gain"],
                "mean_task_gain": record["mean_task_gain"],
                "total_forgetting": record["total_forgetting"],
            }
        )
    return rows


def _markdown_report(
    *,
    bundle: DatasetBundle,
    config: ExperimentConfig,
    baselines: Mapping[str, float],
    rows: Sequence[Mapping[str, Any]],
    recommendation: Mapping[str, Any],
    imbalance_audit: Mapping[str, Any],
    temperature_diagnostics: Mapping[str, Any],
    dataset_path: Path,
    recommendation_path: Path,
) -> str:
    lines: list[str] = [
        "# 化学实验指令多任务蒸馏对照报告",
        "",
        "## 数据与基线",
        "",
        f"- 种子：`{bundle.seed}`；教师软标签生成温度：`{bundle.teacher_temperature}`；"
        f"数据集指纹：`{bundle.dataset_fingerprint}`",
        f"- 训练样本：现象描述 {bundle.counts['train']['phenomenon']} 条，"
        f"操作步骤 {bundle.counts['train']['procedure']} 条",
        f"- 留出样本：现象描述 {bundle.counts['heldout']['phenomenon']} 条，"
        f"操作步骤 {bundle.counts['heldout']['procedure']} 条",
        f"- 单任务基线准确率：现象 {baselines['phenomenon']:.4f}，"
        f"步骤 {baselines['procedure']:.4f}",
        "",
        "## 配置敏感性表",
        "",
        "| run_id | T | 现象权重 | 步骤权重 | 现象 acc | 现象增益 | 现象遗忘 | "
        "步骤 acc | 步骤增益 | 步骤遗忘 | 现象熵 | 步骤熵 | 平均梯度范数(现象/步骤) |",
        "|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for row in rows:
        ph_grad = row["phenomenon_mean_grad_norm"]
        pr_grad = row["procedure_mean_grad_norm"]
        ph_grad_text = f"{ph_grad:.4f}" if ph_grad is not None else "n/a"
        pr_grad_text = f"{pr_grad:.4f}" if pr_grad is not None else "n/a"
        lines.append(
            f"| `{row['run_id']}` | {row['temperature']:.2f} | "
            f"{row['phenomenon_weight']:.2f} | {row['procedure_weight']:.2f} | "
            f"{row['phenomenon_accuracy']:.4f} | {row['phenomenon_gain']:+.4f} | "
            f"{row['phenomenon_forgetting']:.4f} | {row['procedure_accuracy']:.4f} | "
            f"{row['procedure_gain']:+.4f} | {row['procedure_forgetting']:.4f} | "
            f"{row['phenomenon_entropy']:.4f} | {row['procedure_entropy']:.4f} | "
            f"{ph_grad_text}/{pr_grad_text} |"
        )
    lines.extend(
        [
            "",
            "## 样本量失衡核对",
            "",
            f"- 现象:步骤训练样本比：`{imbalance_audit['phenomenon_to_procedure_ratio']}`；"
            f"步骤样本占比 `{imbalance_audit['procedure_train_share']:.3f}`",
            "- 分任务基线、联合准确率、增益与遗忘幅度均在上表逐项列出，"
            "没有用宏平均掩盖少数任务。",
            f"- 样本量失衡偏置是否可见：`{imbalance_audit['size_imbalance_is_visible']}`",
            f"- 判读：{imbalance_audit['interpretation']}",
            "",
            "## 温度诊断",
            "",
            f"- 软目标熵随温度不降：`{temperature_diagnostics['entropy_nondecreasing_with_temperature']}`",
            f"- T² 损失缩放随温度不降：`{temperature_diagnostics['temperature_squared_scale_nondecreasing']}`",
            f"- 初始化处实际 KL logit 梯度范数随温度不降："
            f"`{temperature_diagnostics['observed_gradient_norm_nondecreasing']}`",
            f"- 说明：{temperature_diagnostics['note']}",
            "",
            "## 推荐配置",
            "",
            f"- 推荐运行：`{recommendation['recommended_run_id']}`",
            f"- 温度：`{recommendation['recommended_config']['temperature']}`；"
            f"任务权重：现象 `{recommendation['recommended_config']['phenomenon_weight']}`，"
            f"步骤 `{recommendation['recommended_config']['procedure_weight']}`",
            f"- 选择规则：{recommendation['selection_rule']}",
            "",
            "证据：",
        ]
    )
    for item in recommendation["evidence"]:
        lines.append(f"- {item}")
    lines.extend(
        [
            "",
            "## 产物",
            "",
            f"- 数据：`{dataset_path}`",
            f"- 推荐结论：`{recommendation_path}`",
            "- 每个 run 的逐轮损失、准确率、混淆矩阵与检查点位于 "
            f"`{Path(config.output_dir) / 'runs'}`。",
            "",
            "复现命令：",
            "",
            "```bash",
            f"python -m chem_distill experiment --seed {config.seed} "
            f"--output-dir {Path(config.output_dir)} --epochs {config.epochs} "
            f"--learning-rate {config.learning_rate} "
            f"--reference-temperature {config.reference_temperature}",
            "```",
            "",
        ]
    )
    return "\n".join(lines)


def run_experiment(
    config: ExperimentConfig,
    *,
    progress: Callable[[str], None] | None = None,
) -> dict[str, Any]:
    """Run baselines, full sensitivity matrix, and persist the recommendation."""
    config.validate()
    output_dir = Path(config.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    if config.overwrite and (output_dir / "runs").exists():
        shutil.rmtree(output_dir / "runs")

    if config.dataset_path is not None:
        dataset_path = Path(config.dataset_path)
        bundle = load_dataset(dataset_path)
    else:
        dataset_path = output_dir / "dataset.json"
        package = generate_dataset(
            config.seed,
            teacher_temperature=config.teacher_temperature,
            phenomenon_train_count=config.phenomenon_train_count,
            procedure_train_count=config.procedure_train_count,
            phenomenon_heldout_count=config.phenomenon_heldout_count,
            procedure_heldout_count=config.procedure_heldout_count,
            max_len=config.max_len,
        )
        save_dataset(package, dataset_path)
        bundle = load_dataset(package)

    if progress:
        progress(
            f"dataset {bundle.dataset_id} fingerprint {bundle.dataset_fingerprint[:12]} "
            f"train={bundle.counts['train']} heldout={bundle.counts['heldout']}"
        )
    write_json(output_dir / "dataset_summary.json", bundle.summary())

    common = {
        "epochs": config.epochs,
        "batch_size": config.batch_size,
        "learning_rate": config.learning_rate,
        "max_grad_norm": config.max_grad_norm,
        "seed": config.seed,
        "checkpoint_interval": config.checkpoint_interval,
        "embedding_dim": config.embedding_dim,
        "hidden_dim": config.hidden_dim,
    }

    baseline_summaries: dict[str, dict[str, Any]] = {}
    baselines: dict[str, float] = {}
    for task in TASKS:
        run_id = f"baseline_{task}"
        training_config = TrainingConfig(
            **common,
            temperature=config.baseline_temperature,
            soft_weight=config.baseline_soft_weight,
            active_tasks=(task,),
        )
        if progress:
            progress(f"training baseline {task}")
        _, summary, _ = _train_and_save(
            bundle=bundle,
            config=training_config,
            output_dir=output_dir,
            run_id=run_id,
            kind="single_task_baseline",
            dataset_path=dataset_path,
            overwrite=config.overwrite,
            extra={
                "role": "single_task_baseline",
                "task": task,
                "objective": "CE + T^2 KL on one task only",
                "temperature": config.baseline_temperature,
                "soft_weight": config.baseline_soft_weight,
            },
        )
        baseline_summaries[task] = summary
        baselines[task] = float(summary["final_accuracy"][task])

    temperatures = tuple(
        sorted({*config.temperatures, float(config.reference_temperature)})
    )
    weight_pairs = list(config.weight_pairs)
    if not any(
        abs(float(ph) - 1.0) < 1.0e-12 and abs(float(pr) - 1.0) < 1.0e-12
        for ph, pr in weight_pairs
    ):
        weight_pairs.append((1.0, 1.0))

    records: list[dict[str, Any]] = []
    run_summaries: list[dict[str, Any]] = [*baseline_summaries.values()]
    seen_run_ids: set[str] = set()
    for temperature in temperatures:
        for phenomenon_weight, procedure_weight in weight_pairs:
            run_id = _run_id_multitask(
                temperature, phenomenon_weight, procedure_weight
            )
            if run_id in seen_run_ids:
                continue
            seen_run_ids.add(run_id)
            training_config = TrainingConfig(
                **common,
                temperature=temperature,
                phenomenon_weight=float(phenomenon_weight),
                procedure_weight=float(procedure_weight),
                soft_weight=config.soft_weight,
                active_tasks=TASKS,
            )
            if progress:
                progress(f"training {run_id}")
            _, summary, _ = _train_and_save(
                bundle=bundle,
                config=training_config,
                output_dir=output_dir,
                run_id=run_id,
                kind="multitask",
                dataset_path=dataset_path,
                overwrite=config.overwrite,
                extra={"role": "sensitivity_cell"},
            )
            run_summaries.append(summary)
            metrics = _load_metrics(output_dir, run_id)
            records.append(
                _task_record(summary=summary, metrics=metrics, baselines=baselines)
            )

    reference_record = next(
        (
            record
            for record in records
            if abs(
                float(record["temperature"]) - float(config.reference_temperature)
            )
            < 1.0e-12
            and abs(float(record["phenomenon_weight"]) - 1.0) < 1.0e-12
            and abs(float(record["procedure_weight"]) - 1.0) < 1.0e-12
        ),
        records[0],
    )
    rows = _sensitivity_rows(records)
    row_fields = [
        "run_id",
        "temperature",
        "phenomenon_weight",
        "procedure_weight",
        "phenomenon_accuracy",
        "phenomenon_gain",
        "phenomenon_forgetting",
        "procedure_accuracy",
        "procedure_gain",
        "procedure_forgetting",
        "phenomenon_entropy",
        "procedure_entropy",
        "phenomenon_mean_grad_norm",
        "procedure_mean_grad_norm",
        "minimum_task_gain",
        "mean_task_gain",
        "total_forgetting",
    ]
    write_csv(output_dir / "sensitivity.csv", rows, row_fields)
    write_json(output_dir / "sensitivity.json", {"rows": rows})

    temperature_profile = _temperature_gradient_profile(
        bundle, config, temperatures
    )
    write_json(output_dir / "temperature_diagnostics.json", temperature_profile)
    imbalance_audit = _build_imbalance_audit(bundle, reference_record, baselines)
    write_json(output_dir / "imbalance_audit.json", imbalance_audit)

    recommendation = _recommendation_payload(
        bundle=bundle,
        records=records,
        baselines=baselines,
        baseline_summaries=baseline_summaries,
        reference_record=reference_record,
        temperature_profile=temperature_profile,
        imbalance_audit=imbalance_audit,
        dataset_path=dataset_path,
    )
    recommendation_path = output_dir / "recommendation.json"
    write_json(recommendation_path, recommendation)

    report = _markdown_report(
        bundle=bundle,
        config=config,
        baselines=baselines,
        rows=rows,
        recommendation=recommendation,
        imbalance_audit=imbalance_audit,
        temperature_diagnostics=temperature_profile,
        dataset_path=dataset_path,
        recommendation_path=recommendation_path,
    )
    (output_dir / "report.md").write_text(report, encoding="utf-8")

    write_run_index(
        output_dir,
        run_summaries=run_summaries,
        dataset_summary=bundle.summary(),
        recommendation=recommendation,
    )
    if progress:
        progress(
            f"recommended {recommendation['recommended_run_id']} "
            f"config={recommendation['recommended_config']}"
        )
    return {
        "output_dir": str(output_dir),
        "dataset_path": str(dataset_path),
        "dataset_fingerprint": bundle.dataset_fingerprint,
        "baseline_run_ids": {
            task: baseline_summaries[task]["run_id"] for task in TASKS
        },
        "run_count": len(run_summaries),
        "sensitivity_rows": rows,
        "recommendation": recommendation,
        "report_path": str(output_dir / "report.md"),
        "temperature_diagnostics": temperature_profile,
        "imbalance_audit": imbalance_audit,
    }


def _load_metrics(output_dir: Path, run_id: str) -> dict[str, Any]:
    import json

    path = output_dir / "runs" / run_id / "metrics.json"
    with path.open("r", encoding="utf-8") as handle:
        return json.load(handle)
