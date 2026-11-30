"""结构化记录汇总与人工核对摘要报告导出。"""

import json
import os


def export_summary(paths: dict, mapping: dict, alignment_report: dict,
                   run_summaries: list, comparison: dict, out_path: str) -> str:
    """生成便于人工核对的 Markdown 摘要报告。"""
    lines = []
    lines.append("# 宠物健康蒸馏实验摘要报告")
    lines.append("")
    lines.append("## 1. 词表对齐")
    vc = mapping["counts"]
    lines.append(f"- 教师词表 {vc['teacher_vocab']} 词 / 学生词表 {vc['student_vocab']} 词")
    lines.append(f"- 重合词 {vc['shared']}，特殊符号 {vc['special']}，"
                 f"学生独有 {vc['student_only']}，教师独有 {vc['teacher_only']}")
    if alignment_report:
        pos = alignment_report["positions"]
        mass = alignment_report["probability_mass"]
        lines.append(f"- 训练语料位置总数 {pos['total']}："
                     f"对齐 {pos['aligned']}（{pos['aligned_ratio']:.2%}），"
                     f"学生独有（无教师目标）{pos['student_only_no_target']}"
                     f"（{pos['student_only_ratio']:.2%}）")
        lines.append(f"- 概率质量：被裁剪（教师独有）均值 "
                     f"{mass['trimmed_mean_per_aligned_position']:.6f}/位置，"
                     f"重归一化前剩余质量均值 {mass['renorm_mass_mean']:.6f}")
    lines.append("")
    lines.append("## 2. 训练运行")
    lines.append("| 运行 | 温度方案 | 配比 | 轮数 | 首轮损失 | 末轮损失 |")
    lines.append("| --- | --- | --- | --- | --- | --- |")
    for rs in run_summaries:
        lines.append(
            f"| {rs['run_id']} | {rs['temperatures']} | {rs['ratio']} | "
            f"{rs['epochs']} | {rs['first_epoch_loss']:.6f} | "
            f"{rs['last_epoch_loss']:.6f} |"
        )
    lines.append("")
    lines.append("## 3. 留出集评估（领域增益 / 通用遗忘）")
    lines.append("| 运行 | 温度 | 配比 | 领域损失 前→后 | 通用损失 前→后 | 领域增益 | 通用遗忘 |")
    lines.append("| --- | --- | --- | --- | --- | --- | --- |")
    for rs in run_summaries:
        ev = rs.get("eval")
        if not ev:
            continue
        lines.append(
            f"| {rs['run_id']} | {ev['temperature']} | {rs['ratio']} | "
            f"{ev['domain_loss_before']:.6f} → {ev['domain_loss_after']:.6f} | "
            f"{ev['general_loss_before']:.6f} → {ev['general_loss_after']:.6f} | "
            f"{ev['domain_adaptation_gain']:.6f} | {ev['general_forgetting']:.6f} |"
        )
    lines.append("")
    lines.append("## 4. 按温度 / 配比分组对比")
    lines.append("| 温度 | 配比 | 运行数 | 领域增益均值 | 通用遗忘均值 |")
    lines.append("| --- | --- | --- | --- | --- |")
    for row in comparison.get("rows", []):
        lines.append(
            f"| {row['temperature']} | {row['ratio']} | {row['n_runs']} | "
            f"{row['domain_adaptation_gain_mean']:.6f} | "
            f"{row['general_forgetting_mean']:.6f} |"
        )
    lines.append("")
    lines.append("## 5. 记录文件")
    for k, v in paths.items():
        lines.append(f"- {k}: `{v}`")
    lines.append("")
    text = "\n".join(lines)
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w", encoding="utf-8") as f:
        f.write(text)
    return text
