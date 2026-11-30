"""留出集评估：领域适配增益与通用遗忘幅度。

  领域适配增益 = 训练前领域损失 - 训练后领域损失（越大越好）
  通用遗忘幅度 = 训练后通用损失 - 训练前通用损失（越小越好）
评估样本（holdout）与训练样本由互不相交的种子流生成，保证互斥。
"""

import json
import os

import numpy as np

from .alignment import align_teacher_distribution
from .distill import kl_loss_and_grad, soften_teacher
from .models import logits_all


def holdout_loss(student: dict, teacher_logits: np.ndarray, mapping: dict,
                 sequences, temperature: float) -> float:
    """学生模型在一组序列上的平均蒸馏 KL 损失（掩蔽学生独有词位置）。"""
    emb, w_out = student["emb"], student["w_out"]
    s2t = mapping["student_to_teacher"]
    loss_sum, n_valid = 0.0, 0
    for seq in sequences:
        for sid in seq:
            tid = s2t.get(str(int(sid)))
            if tid is None:
                continue
            t_probs = soften_teacher(teacher_logits[int(tid)], temperature)
            aligned, _ = align_teacher_distribution(t_probs, mapping)
            if not np.any(aligned):
                continue
            z_row = emb[int(sid)] @ w_out
            loss, _ = kl_loss_and_grad(z_row, aligned, temperature)
            loss_sum += loss
            n_valid += 1
    return loss_sum / n_valid if n_valid else float("nan")


def evaluate_run(student_before: dict, student_after: dict, teacher: dict,
                 mapping: dict, corpus: dict, temperature: float) -> dict:
    teacher_logits = logits_all(teacher)
    dom_before = holdout_loss(student_before, teacher_logits, mapping,
                              corpus["domain_holdout"], temperature)
    dom_after = holdout_loss(student_after, teacher_logits, mapping,
                             corpus["domain_holdout"], temperature)
    gen_before = holdout_loss(student_before, teacher_logits, mapping,
                              corpus["general_holdout"], temperature)
    gen_after = holdout_loss(student_after, teacher_logits, mapping,
                             corpus["general_holdout"], temperature)
    return {
        "temperature": temperature,
        "domain_loss_before": dom_before,
        "domain_loss_after": dom_after,
        "general_loss_before": gen_before,
        "general_loss_after": gen_after,
        "domain_adaptation_gain": dom_before - dom_after,
        "general_forgetting": gen_after - gen_before,
        "eval_split": {"domain": "domain_holdout", "general": "general_holdout"},
        "mutual_exclusion": "holdout 与 train 由互不相交种子流生成，样本互斥",
    }


def save_eval(result: dict, path: str) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)


def build_comparison_table(run_evals: list) -> dict:
    """按 (温度, 配比) 分组汇总多次运行的评估结果。"""
    groups = {}
    for item in run_evals:
        key = (round(float(item["temperature"]), 6), round(float(item["ratio"]), 6))
        groups.setdefault(key, []).append(item)

    table = []
    for (temperature, ratio), items in sorted(groups.items()):
        gains = [it["eval"]["domain_adaptation_gain"] for it in items]
        forgets = [it["eval"]["general_forgetting"] for it in items]
        table.append({
            "temperature": temperature,
            "ratio": ratio,
            "n_runs": len(items),
            "run_ids": [it["run_id"] for it in items],
            "domain_adaptation_gain_mean": float(np.mean(gains)),
            "general_forgetting_mean": float(np.mean(forgets)),
        })
    return {"group_by": ["temperature", "ratio"], "rows": table}
