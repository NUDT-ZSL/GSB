from __future__ import annotations

import argparse
import json
import math
import random
import sys
from pathlib import Path
from typing import Any, Sequence

import torch
import torch.nn.functional as F

from .config import (
    ARTIFACTS_DIR,
    DATA_DIR,
    DEFAULT_BATCH_SIZE,
    DEFAULT_EPOCHS,
    DEFAULT_LEARNING_RATE,
    DEFAULT_MARGIN,
    DEFAULT_MARGIN_WEIGHT,
    DEFAULT_WEIGHT_DECAY,
    FAULTS_PATH,
    HOLDOUT_RATIO,
    METADATA_PATH,
    MODEL_MANIFEST_PATH,
    MODEL_PATH,
    PAIRWISE_ACCURACY_THRESHOLD,
    PREFERENCES_PATH,
    REPORTS_DIR,
    RISK_RULES_PATH,
    SEED,
    SUGGESTIONS_PATH,
)
from .conflicts import ResolvedPair
from .io_utils import read_json, read_jsonl, sha256_file, write_json, write_jsonl
from .metrics import evaluate_holdout_pairs
from .model import (
    RewardModel,
    encode_texts,
    model_parameter_groups,
    save_checkpoint,
    state_dict_sha256,
)
from .reproducibility import set_global_seed
from .split import load_resolved_pairs, load_samples, split_pairs
from .tokenizer import CharTokenizer


def _parameter_delta_norm(
    parameters: Sequence[torch.nn.Parameter],
    before: dict[int, torch.Tensor],
) -> float:
    total = 0.0
    for parameter in parameters:
        previous = before[id(parameter)]
        delta = parameter.detach() - previous
        total += float(torch.sum(delta * delta).item())
    return math.sqrt(total)


def _build_conflict_markdown(report: dict[str, Any]) -> str:
    lines = [
        "# 偏好标注冲突报告",
        "",
        f"- 原始标注数：{report['raw_annotation_count']}",
        f"- 唯一偏好对数：{report['unique_pair_count']}",
        f"- 冲突对数：{report['conflict_pair_count']}",
        f"- 消解方法：{report['resolution_method']}",
        "",
        "| 偏好对 | 现象 | 候选 A | 候选 B | 加权支持 | 最终偏好 | 方法 |",
        "| --- | --- | --- | --- | --- | --- | --- |",
    ]
    for item in report["conflicts"]:
        support_a = item["weighted_support"][item["candidate_a"]]
        support_b = item["weighted_support"][item["candidate_b"]]
        lines.append(
            "| {pair_id} | {fault_id} | {candidate_a} | {candidate_b} | "
            "A={support_a:.4f}, B={support_b:.4f} | {selected} | {method} |".format(
                pair_id=item["pair_id"],
                fault_id=item["fault_id"],
                candidate_a=item["candidate_a"],
                candidate_b=item["candidate_b"],
                support_a=support_a,
                support_b=support_b,
                selected=item["selected_preferred_candidate"],
                method=item["resolution"],
            )
        )
    lines.append("")
    return "\n".join(lines)


def _train_epoch(
    model: RewardModel,
    tokenizer: CharTokenizer,
    pairs: Sequence[ResolvedPair],
    fault_text_by_id: dict[str, str],
    suggestion_text_by_id: dict[str, str],
    optimizer: torch.optim.Optimizer,
    rng: random.Random,
    batch_size: int,
    margin: float,
    margin_weight: float,
    encoder_parameters: Sequence[torch.nn.Parameter],
) -> dict[str, Any]:
    indices = list(range(len(pairs)))
    rng.shuffle(indices)
    total_loss = 0.0
    total_bt_loss = 0.0
    total_margin_loss = 0.0
    total_examples = 0
    correct = 0
    ties = 0
    encoder_grad_parameters: set[str] = set()

    model.train()
    for start in range(0, len(indices), batch_size):
        batch_indices = indices[start : start + batch_size]
        batch = [pairs[index] for index in batch_indices]
        fault_texts: list[str] = []
        suggestion_texts: list[str] = []
        chosen_positions: list[int] = []
        rejected_positions: list[int] = []
        for pair in batch:
            fault_texts.append(fault_text_by_id[pair.fault_id])
            suggestion_texts.append(suggestion_text_by_id[pair.preferred_candidate])
            chosen_positions.append(len(fault_texts) - 1)
            fault_texts.append(fault_text_by_id[pair.fault_id])
            suggestion_texts.append(suggestion_text_by_id[pair.rejected_candidate])
            rejected_positions.append(len(fault_texts) - 1)

        encoded = encode_texts(tokenizer, fault_texts, suggestion_texts)
        scores = model(encoded.input_ids, encoded.attention_mask)
        chosen_scores = scores[chosen_positions]
        rejected_scores = scores[rejected_positions]
        difference = chosen_scores - rejected_scores
        bt_loss = F.softplus(-difference).mean()
        margin_loss = F.relu(margin - difference).pow(2).mean()
        loss = bt_loss + margin_weight * margin_loss

        optimizer.zero_grad(set_to_none=True)
        loss.backward()
        for name, parameter in model.encoder.named_parameters():
            if parameter.grad is not None:
                encoder_grad_parameters.add(name)
        trainable = [parameter for parameter in model.parameters() if parameter.requires_grad]
        torch.nn.utils.clip_grad_norm_(trainable, max_norm=1.0)
        optimizer.step()

        batch_count = len(batch)
        total_examples += batch_count
        total_loss += float(loss.item()) * batch_count
        total_bt_loss += float(bt_loss.item()) * batch_count
        total_margin_loss += float(margin_loss.item()) * batch_count
        with torch.no_grad():
            correct += int((difference > 0.0).sum().item())
            ties += int((difference.abs() <= 1e-12).sum().item())

    return {
        "loss": total_loss / total_examples,
        "bradley_terry_loss": total_bt_loss / total_examples,
        "margin_loss": total_margin_loss / total_examples,
        "train_accuracy": (correct + 0.5 * ties) / total_examples,
        "encoder_grad_parameter_count": len(encoder_grad_parameters),
    }


def train_reward_model(
    data_dir: Path = DATA_DIR,
    reports_dir: Path = REPORTS_DIR,
    artifacts_dir: Path = ARTIFACTS_DIR,
    seed: int = SEED,
    epochs: int = DEFAULT_EPOCHS,
    batch_size: int = DEFAULT_BATCH_SIZE,
    learning_rate: float = DEFAULT_LEARNING_RATE,
    weight_decay: float = DEFAULT_WEIGHT_DECAY,
    margin: float = DEFAULT_MARGIN,
    margin_weight: float = DEFAULT_MARGIN_WEIGHT,
    holdout_ratio: float = HOLDOUT_RATIO,
    accuracy_threshold: float = PAIRWISE_ACCURACY_THRESHOLD,
) -> dict[str, Any]:
    set_global_seed(seed)
    reports_dir.mkdir(parents=True, exist_ok=True)
    artifacts_dir.mkdir(parents=True, exist_ok=True)
    faults_path = data_dir / FAULTS_PATH.name
    suggestions_path = data_dir / SUGGESTIONS_PATH.name
    preferences_path = data_dir / PREFERENCES_PATH.name
    metadata_path = data_dir / METADATA_PATH.name
    if not all(
        path.exists()
        for path in (
            faults_path,
            suggestions_path,
            preferences_path,
            metadata_path,
        )
    ):
        raise FileNotFoundError(
            "样本文件不完整，请先运行 python -m maintenance_reward.generate"
        )

    faults, suggestions = load_samples(faults_path, suggestions_path)
    pairs, conflict_report = load_resolved_pairs(preferences_path)
    train_pairs, holdout_pairs, split_manifest = split_pairs(
        pairs, seed=seed, holdout_ratio=holdout_ratio
    )
    write_json(reports_dir / "conflict_report.json", conflict_report)
    (reports_dir / "conflict_report.md").write_text(
        _build_conflict_markdown(conflict_report), encoding="utf-8"
    )
    write_json(reports_dir / "split_manifest.json", split_manifest)

    all_texts = [fault.fault_text for fault in faults.values()]
    all_texts.extend(suggestion.text for suggestion in suggestions.values())
    tokenizer = CharTokenizer.build(all_texts)
    model = RewardModel(vocab_size=len(tokenizer.vocab))
    model.freeze_encoder()

    groups = model_parameter_groups(model)
    encoder_parameters = [parameter for _, parameter in groups["encoder"]]
    adapter_parameters = [parameter for _, parameter in groups["adapter"]]
    head_parameters = [parameter for _, parameter in groups["reward_head"]]
    trainable_parameters = adapter_parameters + head_parameters
    encoder_parameter_count = sum(parameter.numel() for parameter in encoder_parameters)
    trainable_parameter_count = sum(parameter.numel() for parameter in trainable_parameters)
    unexpected_trainable = [
        name
        for name, parameter in model.named_parameters()
        if parameter.requires_grad and name.startswith("encoder.")
    ]
    if unexpected_trainable:
        raise RuntimeError(f"编码器参数未被冻结: {unexpected_trainable[:5]}")
    if not all(parameter.requires_grad for parameter in trainable_parameters):
        raise RuntimeError("适配层或奖励头存在未启用梯度的参数")

    optimizer = torch.optim.AdamW(
        trainable_parameters,
        lr=learning_rate,
        weight_decay=weight_decay,
    )
    fault_text_by_id = {fault_id: fault.fault_text for fault_id, fault in faults.items()}
    suggestion_text_by_id = {
        suggestion_id: suggestion.text for suggestion_id, suggestion in suggestions.items()
    }
    rng = random.Random(seed)
    epoch_records: list[dict[str, Any]] = []
    log_path = reports_dir / "training_log.jsonl"
    with log_path.open("w", encoding="utf-8", newline="\n") as log_handle:
        for epoch in range(1, epochs + 1):
            frozen_before = {
                id(parameter): parameter.detach().clone()
                for parameter in encoder_parameters
            }
            trainable_before = {
                id(parameter): parameter.detach().clone()
                for parameter in trainable_parameters
            }
            epoch_metrics = _train_epoch(
                model=model,
                tokenizer=tokenizer,
                pairs=train_pairs,
                fault_text_by_id=fault_text_by_id,
                suggestion_text_by_id=suggestion_text_by_id,
                optimizer=optimizer,
                rng=rng,
                batch_size=batch_size,
                margin=margin,
                margin_weight=margin_weight,
                encoder_parameters=encoder_parameters,
            )
            record = {
                "epoch": epoch,
                **epoch_metrics,
                "encoder_parameter_delta_l2": _parameter_delta_norm(
                    encoder_parameters, frozen_before
                ),
                "adapter_parameter_delta_l2": _parameter_delta_norm(
                    adapter_parameters, trainable_before
                ),
                "reward_head_parameter_delta_l2": _parameter_delta_norm(
                    head_parameters, trainable_before
                ),
                "trainable_parameter_delta_l2": _parameter_delta_norm(
                    trainable_parameters, trainable_before
                ),
            }
            epoch_records.append(record)
            log_handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            log_handle.flush()
            print(
                "epoch {epoch:03d} loss={loss:.6f} bt={bradley_terry_loss:.6f} "
                "margin={margin_loss:.6f} train_acc={train_accuracy:.4f} "
                "frozen_delta={encoder_parameter_delta_l2:.3e}".format(**record),
                flush=True,
            )

    holdout_metrics = evaluate_holdout_pairs(
        model,
        tokenizer,
        holdout_pairs,
        faults,
        suggestions,
    )
    alignment_sufficient = (
        holdout_metrics["pairwise_accuracy"] >= accuracy_threshold
    )
    data_hashes = {
        "faults.jsonl": sha256_file(faults_path),
        "suggestions.jsonl": sha256_file(suggestions_path),
        "preference_annotations.jsonl": sha256_file(preferences_path),
        "risk_rules.json": sha256_file(data_dir / RISK_RULES_PATH.name),
        "metadata.json": sha256_file(metadata_path),
    }
    model_state_hash = state_dict_sha256(model)
    metadata = {
        "seed": seed,
        "epochs": epochs,
        "batch_size": batch_size,
        "learning_rate": learning_rate,
        "weight_decay": weight_decay,
        "margin": margin,
        "margin_weight": margin_weight,
        "holdout_ratio": holdout_ratio,
        "encoder_frozen": True,
        "encoder_parameter_count": encoder_parameter_count,
        "trainable_parameter_count": trainable_parameter_count,
        "encoder_grad_parameter_count": sum(
            item["encoder_grad_parameter_count"] for item in epoch_records
        ),
        "max_encoder_parameter_delta_l2": max(
            item["encoder_parameter_delta_l2"] for item in epoch_records
        ),
        "data_hashes": data_hashes,
        "split_manifest": split_manifest,
        "holdout_metrics": holdout_metrics,
        "accuracy_threshold": accuracy_threshold,
        "alignment_sufficient": alignment_sufficient,
        "model_state_sha256": model_state_hash,
    }
    model_output_path = artifacts_dir / MODEL_PATH.name
    save_checkpoint(model_output_path, model, tokenizer, metadata)
    manifest = {
        "model_path": str(model_output_path),
        "model_sha256": sha256_file(model_output_path),
        "model_state_sha256": model_state_hash,
        "tokenizer_vocab_size": len(tokenizer.vocab),
        "encoder_frozen": True,
        "seed": seed,
        "data_hashes": data_hashes,
        "pairwise_accuracy": holdout_metrics["pairwise_accuracy"],
        "ndcg_at_k": holdout_metrics["ndcg"]["mean_ndcg"],
        "ndcg_k": holdout_metrics["ndcg"]["k"],
        "alignment_threshold": accuracy_threshold,
        "alignment_sufficient": alignment_sufficient,
    }
    write_json(artifacts_dir / MODEL_MANIFEST_PATH.name, manifest)

    report = {
        "status": "aligned" if alignment_sufficient else "alignment_insufficient",
        "alignment_sufficient": alignment_sufficient,
        "warning": (
            None
            if alignment_sufficient
            else (
                "留出偏好对成对准确率低于阈值，偏好对齐不足，"
                "不得将本模型用于自动采纳决策。"
            )
        ),
        "seed": seed,
        "training_config": {
            "epochs": epochs,
            "batch_size": batch_size,
            "learning_rate": learning_rate,
            "weight_decay": weight_decay,
            "margin": margin,
            "margin_weight": margin_weight,
            "holdout_ratio": holdout_ratio,
            "accuracy_threshold": accuracy_threshold,
        },
        "data_hashes": data_hashes,
        "model_manifest": manifest,
        "split_manifest": split_manifest,
        "conflict_summary": {
            "raw_annotation_count": conflict_report["raw_annotation_count"],
            "unique_pair_count": conflict_report["unique_pair_count"],
            "conflict_pair_count": conflict_report["conflict_pair_count"],
        },
        "freezing": {
            "encoder_frozen": True,
            "encoder_parameter_count": encoder_parameter_count,
            "trainable_parameter_count": trainable_parameter_count,
            "all_epoch_encoder_grad_parameter_counts": [
                item["encoder_grad_parameter_count"] for item in epoch_records
            ],
            "all_epoch_encoder_parameter_delta_l2": [
                item["encoder_parameter_delta_l2"] for item in epoch_records
            ],
            "max_encoder_parameter_delta_l2": metadata[
                "max_encoder_parameter_delta_l2"
            ],
        },
        "epochs": epoch_records,
        "holdout_metrics": holdout_metrics,
        "model_state_sha256": model_state_hash,
    }
    write_json(reports_dir / "training_report.json", report)
    write_jsonl(reports_dir / "training_epochs.jsonl", epoch_records)
    _write_training_markdown(reports_dir / "training_report.md", report)
    if not alignment_sufficient:
        print(
            f"WARNING: 留出集成对准确率 {holdout_metrics['pairwise_accuracy']:.4f} "
            f"低于阈值 {accuracy_threshold:.4f}，报告已标记 alignment_insufficient。",
            file=sys.stderr,
        )
    return report


def _write_training_markdown(path: Path, report: dict[str, Any]) -> None:
    metrics = report["holdout_metrics"]
    freezing = report["freezing"]
    lines = [
        "# 奖励模型训练报告",
        "",
        f"- 状态：`{report['status']}`",
        f"- 随机种子：{report['seed']}",
        f"- 训练轮数：{report['training_config']['epochs']}",
        f"- 编码器参数数（冻结）：{freezing['encoder_parameter_count']}",
        f"- 可训练参数数：{freezing['trainable_parameter_count']}",
        f"- 编码器最大参数更新范数：{freezing['max_encoder_parameter_delta_l2']:.3e}",
        f"- 留出偏好对数：{metrics['pair_count']}",
        f"- 成对排序准确率：{metrics['pairwise_accuracy']:.4f}",
        f"- 平均分数间隔：{metrics['mean_margin']:.4f}",
        f"- NDCG@{metrics['ndcg']['k']}：{metrics['ndcg']['mean_ndcg']:.4f}",
        f"- 对齐阈值：{report['training_config']['accuracy_threshold']:.4f}",
        "",
    ]
    if report["warning"]:
        lines.extend([f"> **对齐不足：** {report['warning']}", ""])
    lines.extend(
        [
            "## 冻结验证",
            "",
            "| 轮次 | 损失 | 编码器梯度参数数 | 编码器参数差 L2 | 适配层更新 L2 | 奖励头更新 L2 |",
            "| --- | --- | --- | --- | --- | --- |",
        ]
    )
    for epoch in report["epochs"]:
        lines.append(
            "| {epoch} | {loss:.6f} | {encoder_grad_parameter_count} | "
            "{encoder_parameter_delta_l2:.3e} | {adapter_parameter_delta_l2:.6f} | "
            "{reward_head_parameter_delta_l2:.6f} |".format(**epoch)
        )
    lines.append("")
    path.write_text("\n".join(lines), encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser(description="训练设备运维偏好奖励模型")
    parser.add_argument("--data-dir", type=Path, default=DATA_DIR)
    parser.add_argument("--reports-dir", type=Path, default=REPORTS_DIR)
    parser.add_argument("--artifacts-dir", type=Path, default=ARTIFACTS_DIR)
    parser.add_argument("--seed", type=int, default=SEED)
    parser.add_argument("--epochs", type=int, default=DEFAULT_EPOCHS)
    parser.add_argument("--batch-size", type=int, default=DEFAULT_BATCH_SIZE)
    parser.add_argument("--learning-rate", type=float, default=DEFAULT_LEARNING_RATE)
    parser.add_argument("--margin", type=float, default=DEFAULT_MARGIN)
    parser.add_argument("--margin-weight", type=float, default=DEFAULT_MARGIN_WEIGHT)
    parser.add_argument("--holdout-ratio", type=float, default=HOLDOUT_RATIO)
    parser.add_argument(
        "--accuracy-threshold",
        type=float,
        default=PAIRWISE_ACCURACY_THRESHOLD,
    )
    args = parser.parse_args()
    report = train_reward_model(
        data_dir=args.data_dir,
        reports_dir=args.reports_dir,
        artifacts_dir=args.artifacts_dir,
        seed=args.seed,
        epochs=args.epochs,
        batch_size=args.batch_size,
        learning_rate=args.learning_rate,
        margin=args.margin,
        margin_weight=args.margin_weight,
        holdout_ratio=args.holdout_ratio,
        accuracy_threshold=args.accuracy_threshold,
    )
    if not report["alignment_sufficient"]:
        raise SystemExit(2)


if __name__ == "__main__":
    main()
