from __future__ import annotations

from pathlib import Path

from .batches import CorpusStore, build_update_batches, load_training_schedule
from .config import write_json
from .model import TransformerConfig
from .reference import reference_loss_and_gradients
from .tensor_parallel import run_tensor_parallel_probe, run_tensor_parallel_training
from .tokenizer import DomainTokenizer
from .trainer import (
    load_run_record,
    probe_local_parallel_gradients,
    run_local_training,
)


def relative_error(value: float, baseline: float) -> float:
    return abs(value - baseline) / max(abs(baseline), 1e-12)


def _baseline_steps(
    data_dir: str | Path,
    initial_checkpoint: dict,
    steps: int,
) -> list[dict]:
    data_dir = Path(data_dir)
    model_config = TransformerConfig.from_dict(initial_checkpoint["model_config"]["architecture"])
    tokenizer = DomainTokenizer.load(
        data_dir / "configs" / "tokenizer_vocab.json",
        max_seq_len=model_config.max_seq_len,
    )
    corpus = CorpusStore.load(data_dir)
    schedule = load_training_schedule(data_dir)
    mask_probability = float(initial_checkpoint["model_config"]["training"]["mask_probability"])
    results = []
    for update in schedule["updates"][:steps]:
        batch = build_update_batches(update, corpus, tokenizer, mask_probability)
        loss, _, norm, active = reference_loss_and_gradients(
            initial_checkpoint["state_dict"],
            batch["input_ids"],
            batch["labels"],
            model_config,
        )
        results.append(
            {
                "step": int(update["global_step"]),
                "loss": loss,
                "gradient_norm": norm,
                "active_mask_tokens": active,
            }
        )
    return results


def run_parallel_equivalence_checks(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    seed: int,
    steps: int = 3,
) -> dict:
    tolerance = plans_file["comparison_tolerance"]
    baseline = _baseline_steps(data_dir, initial_checkpoint, steps)
    local_plan_names = ["grad_accum", "data_parallel", "dp_accum"]
    configurations = {}
    all_pass = True
    for plan_name in local_plan_names:
        probed = probe_local_parallel_gradients(
            data_dir,
            initial_checkpoint,
            plans_file["plans"][plan_name],
            seed,
            probe_updates=steps,
        )
        rows = []
        for baseline_row, measured in zip(baseline, probed):
            loss_rel = relative_error(measured["loss"], baseline_row["loss"])
            norm_rel = relative_error(
                measured["gradient_norm"],
                baseline_row["gradient_norm"],
            )
            passed = (
                loss_rel <= float(tolerance["loss_relative"])
                and norm_rel <= float(tolerance["gradient_norm_relative"])
            )
            all_pass = all_pass and passed
            rows.append(
                {
                    "step": measured["step"],
                    "baseline_loss": baseline_row["loss"],
                    "measured_loss": measured["loss"],
                    "loss_relative_error": loss_rel,
                    "baseline_gradient_norm": baseline_row["gradient_norm"],
                    "measured_gradient_norm": measured["gradient_norm"],
                    "gradient_norm_relative_error": norm_rel,
                    "within_tolerance": passed,
                }
            )
        configurations[plan_name] = {
            "plan": plans_file["plans"][plan_name],
            "steps": rows,
            "max_loss_relative_error": max(row["loss_relative_error"] for row in rows),
            "max_gradient_norm_relative_error": max(
                row["gradient_norm_relative_error"] for row in rows
            ),
            "within_tolerance": all(row["within_tolerance"] for row in rows),
        }
    report = {
        "baseline": {
            "implementation": "independent functional single-device reference_forward",
            "initial_snapshot_hash": initial_checkpoint["state_hash"],
            "steps": steps,
            "metrics": baseline,
        },
        "tolerance": tolerance,
        "configurations": configurations,
        "all_within_tolerance": all_pass,
    }
    write_json(Path(artifact_dir) / "baseline_equivalence.json", report)
    return report


def run_tp_gradient_check(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    seed: int,
    steps: int = 3,
) -> dict:
    tolerance = plans_file["comparison_tolerance"]
    plan = plans_file["plans"]["tensor_parallel"]
    probe = run_tensor_parallel_probe(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plan,
        seed,
        probe_updates=steps,
    )
    baseline = _baseline_steps(data_dir, initial_checkpoint, steps)
    rows = []
    for baseline_row, tp_row in zip(baseline, probe["steps"]):
        loss_rel = relative_error(tp_row["loss_rank0"], baseline_row["loss"])
        norm_rel = relative_error(
            tp_row["gradient_norm_assembled"],
            baseline_row["gradient_norm"],
        )
        rows.append(
            {
                "step": int(tp_row["step"]),
                "baseline_loss": baseline_row["loss"],
                "tp_loss": tp_row["loss_rank0"],
                "loss_relative_error": loss_rel,
                "baseline_gradient_norm": baseline_row["gradient_norm"],
                "tp_assembled_gradient_norm": tp_row["gradient_norm_assembled"],
                "tp_assembled_gradient_norm_relative_error": norm_rel,
                "tp_shard_gradient_norms": tp_row["shard_gradient_norms"],
                "sync_log": tp_row["sync_log"],
                "within_tolerance": (
                    loss_rel <= float(tolerance["loss_relative"])
                    and norm_rel <= float(tolerance["gradient_norm_relative"])
                ),
            }
        )
    report = {
        "report_type": "tensor_parallel_shard_gradient_reduction",
        "world_size": int(plan["tensor_parallel"]),
        "initial_snapshot_hash": initial_checkpoint["state_hash"],
        "loopback_preflight": probe["loopback"],
        "steps": rows,
        "max_assembled_gradient_norm_relative_error": max(
            row["tp_assembled_gradient_norm_relative_error"] for row in rows
        ),
        "all_within_tolerance": all(row["within_tolerance"] for row in rows),
        "gradient_reduction_semantics": (
            "Row-parallel outputs and column-parallel input gradients are all-reduced; "
            "replicated parameter gradients are averaged; local weight shards retain "
            "coordinate-local gradients, and squared shard contributions are all-reduced "
            "to obtain the assembled full-parameter norm."
        ),
    }
    write_json(Path(artifact_dir) / "tp_gradient_report.json", report)
    return report


def run_resume_alignment_check(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    seed: int,
    split_at: int = 3,
) -> dict:
    plan_name = "grad_accum"
    partial_run_id = f"resume-partial-{plan_name}-seed{seed}"
    continuous_run_id = f"resume-continuous-{plan_name}-seed{seed}"
    partial_record = run_local_training(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        plan_name,
        seed,
        run_id=partial_run_id,
        max_updates=split_at,
    )
    resumed_record = run_local_training(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        plan_name,
        seed,
        run_id=partial_run_id,
        resume=True,
    )
    continuous_record = run_local_training(
        data_dir,
        artifact_dir,
        initial_checkpoint,
        plans_file,
        plan_name,
        seed,
        run_id=continuous_run_id,
    )
    partial_curve = partial_record["loss_curve"][:split_at]
    resumed_curve = resumed_record["loss_curve"]
    continuous_curve = continuous_record["loss_curve"]
    losses_aligned = [
        left["loss"] == right["loss"]
        for left, right in zip(resumed_curve, continuous_curve)
    ]
    norms_aligned = [
        left["gradient_norm"] == right["gradient_norm"]
        for left, right in zip(resumed_curve, continuous_curve)
    ]
    checkpoint_split = {
        "partial_run_id": partial_run_id,
        "split_at": split_at,
        "partial_loss_curve": partial_curve,
        "resumed_loss_curve": resumed_curve,
        "continuous_run_id": continuous_run_id,
        "continuous_loss_curve": continuous_curve,
        "bitwise_loss_alignment": all(losses_aligned),
        "bitwise_gradient_norm_alignment": all(norms_aligned),
        "resumed_final_state_hash": resumed_record.get("final_state_hash"),
        "continuous_final_state_hash": continuous_record.get("final_state_hash"),
        "bitwise_final_state_alignment": (
            resumed_record.get("final_state_hash")
            == continuous_record.get("final_state_hash")
        ),
    }
    write_json(Path(artifact_dir) / "resume_alignment.json", checkpoint_split)
    return checkpoint_split


def run_reproducibility_checks(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    seed: int,
    tp_steps: int = 2,
) -> dict:
    local_runs = []
    for suffix in ("a", "b"):
        local_runs.append(
            run_local_training(
                data_dir,
                artifact_dir,
                initial_checkpoint,
                plans_file,
                "grad_accum",
                seed,
                run_id=f"repro-grad_accum-{suffix}-seed{seed}",
            )
        )
    local_a, local_b = local_runs
    local_losses_match = [row["loss"] for row in local_a["loss_curve"]] == [
        row["loss"] for row in local_b["loss_curve"]
    ]
    local_norms_match = [row["gradient_norm"] for row in local_a["loss_curve"]] == [
        row["gradient_norm"] for row in local_b["loss_curve"]
    ]
    local_samples_match = [row["samples"] for row in local_a["loss_curve"]] == [
        row["samples"] for row in local_b["loss_curve"]
    ]
    local_report = {
        "run_a": local_a["run_id"],
        "run_b": local_b["run_id"],
        "same_init_snapshot": local_a["init_snapshot_hash"] == local_b["init_snapshot_hash"],
        "same_sample_order_hash": local_a["sample_order_hash"] == local_b["sample_order_hash"],
        "same_sample_sequences": local_samples_match,
        "bitwise_loss_curve": local_losses_match,
        "bitwise_gradient_norms": local_norms_match,
        "same_final_state_hash": local_a["final_state_hash"] == local_b["final_state_hash"],
        "final_state_hash_a": local_a["final_state_hash"],
        "final_state_hash_b": local_b["final_state_hash"],
        "pass": bool(
            local_a["init_snapshot_hash"] == local_b["init_snapshot_hash"]
            and local_a["sample_order_hash"] == local_b["sample_order_hash"]
            and local_samples_match
            and local_losses_match
            and local_norms_match
            and local_a["final_state_hash"] == local_b["final_state_hash"]
        ),
    }

    tp_runs = []
    for suffix in ("a", "b"):
        tp_runs.append(
            run_tensor_parallel_training(
                data_dir,
                artifact_dir,
                initial_checkpoint,
                plans_file,
                "tensor_parallel",
                seed,
                run_id=f"repro-tensor_parallel-{suffix}-seed{seed}",
                max_updates=tp_steps,
            )
        )
    tp_a, tp_b = tp_runs

    def shard_hashes(record: dict) -> dict[tuple[int, int], str]:
        return {
            (int(ref["step"]), int(ref["rank"])): str(ref["state_hash"])
            for ref in record["shard_snapshot_refs"]
        }

    tp_hashes_a = shard_hashes(tp_a)
    tp_hashes_b = shard_hashes(tp_b)
    tp_report = {
        "run_a": tp_a["run_id"],
        "run_b": tp_b["run_id"],
        "steps_compared": tp_steps,
        "same_init_snapshot": tp_a["init_snapshot_hash"] == tp_b["init_snapshot_hash"],
        "same_sample_order_hash": tp_a["sample_order_hash"] == tp_b["sample_order_hash"],
        "bitwise_loss_curve": [row["loss"] for row in tp_a["loss_curve"]]
        == [row["loss"] for row in tp_b["loss_curve"]],
        "bitwise_assembled_gradient_norms": [row["gradient_norm"] for row in tp_a["loss_curve"]]
        == [row["gradient_norm"] for row in tp_b["loss_curve"]],
        "same_shard_snapshot_hashes": tp_hashes_a == tp_hashes_b,
        "same_final_state_hash": tp_a["final_state_hash"] == tp_b["final_state_hash"],
        "shard_snapshot_hash_a": {
            f"{step}:{rank}": value for (step, rank), value in sorted(tp_hashes_a.items())
        },
        "shard_snapshot_hash_b": {
            f"{step}:{rank}": value for (step, rank), value in sorted(tp_hashes_b.items())
        },
        "pass": bool(
            tp_a["init_snapshot_hash"] == tp_b["init_snapshot_hash"]
            and tp_a["sample_order_hash"] == tp_b["sample_order_hash"]
            and [row["loss"] for row in tp_a["loss_curve"]]
            == [row["loss"] for row in tp_b["loss_curve"]]
            and [row["gradient_norm"] for row in tp_a["loss_curve"]]
            == [row["gradient_norm"] for row in tp_b["loss_curve"]]
            and tp_hashes_a == tp_hashes_b
            and tp_a["final_state_hash"] == tp_b["final_state_hash"]
        ),
    }
    report = {
        "local_data_parallel_gradient_accumulation": local_report,
        "tensor_parallel": tp_report,
        "all_bitwise": bool(local_report["pass"] and tp_report["pass"]),
    }
    write_json(Path(artifact_dir) / "reproducibility_report.json", report)
    return report


def build_configuration_comparison(
    data_dir: str | Path,
    artifact_dir: str | Path,
    initial_checkpoint: dict,
    plans_file: dict,
    seed: int,
    equivalence_report: dict,
    tp_report: dict,
    max_per_device_micro_batch: int = 2,
) -> dict:
    schedule = load_training_schedule(data_dir)
    artifact_dir = Path(artifact_dir)
    rows = []
    hard_mismatch = False
    for plan_name, plan in plans_file["plans"].items():
        run_id = f"{plan_name}-seed{seed}"
        record = load_run_record(artifact_dir, run_id)
        init_match = record["init_snapshot_hash"] == initial_checkpoint["state_hash"]
        order_match = record["sample_order_hash"] == schedule["sample_order_hash"]
        vocab_match = all(
            load_run_record(artifact_dir, f"{other}-seed{seed}")["tokenizer_vocab_hash"]
            == record["tokenizer_vocab_hash"]
            for other in plans_file["plans"]
        )
        comparable = bool(init_match and order_match and vocab_match)
        if not comparable:
            hard_mismatch = True
        per_device = int(plan["data_parallel"]) * int(plan["gradient_accumulation"])
        per_device_micro_batch = schedule["effective_batch_size"] / per_device
        if int(plan["tensor_parallel"]) > 1:
            per_device_micro_batch = float(schedule["effective_batch_size"])
        validation = record.get("validation_metrics") or {}
        speed = (record.get("throughput") or {}).get("samples_per_second", 0.0)
        rows.append(
            {
                "plan_name": plan_name,
                "description": plan.get("description", plan_name),
                "run_id": run_id,
                "data_parallel": int(plan["data_parallel"]),
                "gradient_accumulation": int(plan["gradient_accumulation"]),
                "tensor_parallel": int(plan["tensor_parallel"]),
                "effective_batch_size": schedule["effective_batch_size"],
                "per_device_micro_batch": per_device_micro_batch,
                "memory_constraint_ok": per_device_micro_batch <= max_per_device_micro_batch,
                "validation_loss": validation.get("masked_lm_loss"),
                "vegetation_term_coverage": validation.get("vegetation_term_coverage"),
                "masked_vegetation_term_top1_accuracy": validation.get(
                    "masked_vegetation_term_top1_accuracy"
                ),
                "vegetation_term_candidate_coverage_top20": validation.get(
                    "vegetation_term_candidate_coverage_top20"
                ),
                "masked_vegetation_tokens": validation.get("masked_vegetation_tokens"),
                "throughput_samples_per_second": speed,
                "final_loss": record["loss_curve"][-1]["loss"] if record["loss_curve"] else None,
                "final_gradient_norm": (
                    record["loss_curve"][-1]["gradient_norm"] if record["loss_curve"] else None
                ),
                "init_snapshot_match": init_match,
                "sample_order_match": order_match,
                "tokenizer_vocab_match": vocab_match,
                "comparable": comparable,
                "curriculum_within_tolerance": record["curriculum"]["all_within_tolerance"],
                "equivalence_within_tolerance": (
                    tp_report["all_within_tolerance"]
                    if plan_name == "tensor_parallel"
                    else equivalence_report["configurations"].get(plan_name, {}).get(
                        "within_tolerance",
                        plan_name == "single",
                    )
                ),
                "status": record.get("status"),
            }
        )

    all_comparable = all(row["comparable"] for row in rows) and not hard_mismatch
    curriculum_ok = all(row["curriculum_within_tolerance"] for row in rows)
    eligible = [
        row
        for row in rows
        if row["comparable"]
        and row["curriculum_within_tolerance"]
        and row["memory_constraint_ok"]
        and row["validation_loss"] is not None
        and row["equivalence_within_tolerance"]
    ]
    recommendation: dict | None = None
    if all_comparable and curriculum_ok and eligible:
        validation_tolerance = float(plans_file["comparison_tolerance"]["validation_loss_relative"])
        best_loss = min(row["validation_loss"] for row in eligible)
        loss_tied = [
            row
            for row in eligible
            if relative_error(row["validation_loss"], best_loss) <= validation_tolerance
        ]
        chosen = max(
            loss_tied,
            key=lambda row: (
                row["vegetation_term_coverage"] or 0.0,
                row["throughput_samples_per_second"] or 0.0,
            ),
        )
        recommendation = {
            "plan_name": chosen["plan_name"],
            "run_id": chosen["run_id"],
            "validation_loss": chosen["validation_loss"],
            "vegetation_term_coverage": chosen["vegetation_term_coverage"],
            "throughput_samples_per_second": chosen["throughput_samples_per_second"],
            "per_device_micro_batch": chosen["per_device_micro_batch"],
            "reason": (
                "候选方案的固定验证损失在容差内并列；在满足单设备微批次不超过 "
                f"{max_per_device_micro_batch} 的前提下，该方案的术语覆盖率与吞吐综合最优。"
            ),
        }
    else:
        reasons = []
        if not all_comparable:
            reasons.append("存在初始化参数、样本顺序或词表快照不一致的配置")
        if not curriculum_ok:
            reasons.append("课程采样频次偏差超出容差")
        if not eligible:
            reasons.append("没有同时满足内存约束、并行一致性与验证指标的配置")
        recommendation = {
            "plan_name": None,
            "reason": "拒绝生成推荐：" + "；".join(reasons),
        }

    report = {
        "seed": seed,
        "initial_snapshot_hash": initial_checkpoint["state_hash"],
        "sample_order_hash": schedule["sample_order_hash"],
        "comparison_protocol": {
            "requires_same_initial_snapshot": True,
            "requires_same_sample_order": True,
            "requires_same_tokenizer_vocabulary": True,
            "max_per_device_micro_batch": max_per_device_micro_batch,
        },
        "configurations": rows,
        "recommendation_allowed": bool(all_comparable and curriculum_ok and eligible),
        "recommendation": recommendation,
        "diagnostics": {
            "parallel_implementation_consistency": {
                "baseline_equivalence": equivalence_report["all_within_tolerance"],
                "tensor_parallel_gradient_check": tp_report["all_within_tolerance"],
            },
            "sampling_bias": {
                "curriculum_all_within_tolerance": curriculum_ok,
            },
            "course_switching": {
                "sampler_rebuild_events": schedule["curriculum"]["sampler_rebuild_events"],
            },
        },
    }
    write_json(artifact_dir / "config_comparison.json", report)
    _write_comparison_markdown(artifact_dir / "config_comparison.md", report)
    return report


def _write_comparison_markdown(path: Path, report: dict) -> None:
    lines = [
        "# 配置对比报告",
        "",
        f"- 初始参数快照：`{report['initial_snapshot_hash']}`",
        f"- 样本顺序快照：`{report['sample_order_hash']}`",
        f"- 是否允许推荐：`{report['recommendation_allowed']}`",
        "",
        "| 配置 | 设备微批次 | 验证损失 | 术语覆盖率 | 术语Top-1 | Top-20候选覆盖 | 样本/秒 | 可比 | 课程偏差合格 |",
        "|---|---:|---:|---:|---:|---:|---:|---|---|",
    ]
    for row in report["configurations"]:
        lines.append(
            "| {plan} | {micro:.1f} | {loss:.6f} | {coverage:.4f} | {top1:.4f} | {candidate:.4f} | {speed:.2f} | {comparable} | {course} |".format(
                plan=row["plan_name"],
                micro=row["per_device_micro_batch"],
                loss=row["validation_loss"] or 0.0,
                coverage=row["vegetation_term_coverage"] or 0.0,
                top1=row["masked_vegetation_term_top1_accuracy"] or 0.0,
                candidate=row["vegetation_term_candidate_coverage_top20"] or 0.0,
                speed=row["throughput_samples_per_second"],
                comparable="是" if row["comparable"] else "否",
                course="是" if row["curriculum_within_tolerance"] else "否",
            )
        )
    lines.extend(
        [
            "",
            "## 推荐",
            "",
            f"推荐配置：`{report['recommendation']['plan_name']}`",
            "",
            report["recommendation"]["reason"],
            "",
            "## 波动归因",
            "",
            "- 并行切分：以同一初始快照进行单卡基线、数据并行/梯度累积与张量并行梯度核对。",
            "- 批次采样：逐阶段输出期望配比、实际频次和最大绝对偏差，偏差超容差时不推荐。",
            "- 课程切换：每次阶段切换均清空并重建采样器，记录重建事件和种子。",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def write_acceptance_summary(
    artifact_dir: str | Path,
    validation_report: dict,
    equivalence_report: dict,
    tp_report: dict,
    resume_report: dict,
    reproducibility_report: dict,
    comparison_report: dict,
) -> dict:
    artifact_dir = Path(artifact_dir)
    data_ok = validation_report["error_count"] == 0
    parallel_ok = (
        equivalence_report["all_within_tolerance"]
        and tp_report["all_within_tolerance"]
    )
    resume_ok = (
        resume_report["bitwise_loss_alignment"]
        and resume_report["bitwise_gradient_norm_alignment"]
        and resume_report["bitwise_final_state_alignment"]
    )
    reproducibility_ok = reproducibility_report["all_bitwise"]
    curriculum_ok = comparison_report["diagnostics"]["sampling_bias"][
        "curriculum_all_within_tolerance"
    ]
    acceptance = {
        "data_validation_pass": data_ok,
        "data_load_error_count": validation_report["error_count"],
        "parallel_equivalence_pass": parallel_ok,
        "curriculum_frequency_pass": curriculum_ok,
        "resume_bitwise_alignment_pass": resume_ok,
        "same_configuration_bitwise_reproducibility_pass": reproducibility_ok,
        "comparison_has_consistent_snapshots": comparison_report["recommendation_allowed"],
        "recommended_plan": comparison_report["recommendation"].get("plan_name"),
        "overall_pass": bool(
            data_ok
            and parallel_ok
            and curriculum_ok
            and resume_ok
            and reproducibility_ok
            and comparison_report["recommendation_allowed"]
        ),
    }
    write_json(artifact_dir / "acceptance_report.json", acceptance)
    lines = [
        "# 验收报告",
        "",
        f"- 数据装载与词表校验：{'通过' if data_ok else '失败'}",
        f"- 单卡基线 / 数据并行 / 梯度累积一致性：{'通过' if equivalence_report['all_within_tolerance'] else '失败'}",
        f"- 张量并行分片梯度归约一致性：{'通过' if tp_report['all_within_tolerance'] else '失败'}",
        f"- 课程配比频次容差：{'通过' if curriculum_ok else '失败'}",
        f"- 检查点续训逐位对齐：{'通过' if resume_ok else '失败'}",
        f"- 同配置重跑逐位复现：{'通过' if reproducibility_ok else '失败'}",
        f"- 推荐配置：`{acceptance['recommended_plan']}`",
        f"- 总体验收：{'通过' if acceptance['overall_pass'] else '失败'}",
        "",
        "详细结果见 `data_validation.json`、`baseline_equivalence.json`、"
        "`tp_gradient_report.json`、`resume_alignment.json`、"
        "`reproducibility_report.json` 与 `config_comparison.md`。",
        "",
    ]
    (artifact_dir / "acceptance_report.md").write_text("\n".join(lines), encoding="utf-8")
    return acceptance
