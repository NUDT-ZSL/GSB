"""运维报告的 Markdown 渲染（字段与 sites/ledger/compare 产物对应）。"""

from __future__ import annotations

from typing import Any


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = [
        "| " + " | ".join(headers) + " |",
        "| " + " | ".join(["---"] * len(headers)) + " |",
    ]
    for row in rows:
        lines.append("| " + " | ".join(str(cell) for cell in row) + " |")
    return "\n".join(lines)


def _format_first_divergence(divergence: dict[str, Any] | None) -> str:
    if not divergence:
        return "无"
    coord = divergence.get("coordinate", divergence)
    return (
        f"key=`{divergence.get('key')}` @step {coord.get('global_step')} "
        f"mb {coord.get('mb_index')} rank {coord.get('rank')} "
        f"{coord.get('shard_id')}#offset {coord.get('shard_offset')}"
    )


def render_recovery_report(data: dict[str, Any]) -> str:
    rec = data["recovery"]
    replay = data["replay_summary"]
    late = data["late_arrivals"]
    ledger_summary = data["ledger_summary"]
    compare_summary = data["compare_summary"]
    assignment = data["rank_assignment"]

    lines: list[str] = []
    lines.append("# 赛艇训练抢占恢复报告")
    lines.append("")
    lines.append(f"- 事件编号：`{rec['event_id']}`")
    lines.append(f"- 发生时间：{rec['occurred_at']}")
    lines.append(f"- 被回收运行：`{rec['run_id']}`")
    lines.append(
        f"- 检查点：`{rec['checkpoint_id']}`（已提交优化器更新 {rec['committed_updates']} 个，"
        f"对应全局步 0..{rec['committed_updates'] - 1}）"
    )
    lines.append(
        f"- 抢占位置：全局步 `{rec['active_global_step']}`（0-based）梯度累积窗口内，"
        f"已完成微批 `{rec['completed_microbatches_in_step']}` / {rec['grad_accum_steps']}"
    )
    lines.append("")
    lines.append("## 1. 安全续训位点")
    lines.append("")
    lines.append(
        f"- 恢复全局步：**`{rec['resume_global_step']}`**"
        f"（0-based；即第 {rec['resume_global_step'] + 1} 个优化器步）"
    )
    lines.append(
        f"- 微批下界（步内，0-based）：**`{rec['resume_mb_index_in_step']}`**"
        f"（下一个待消费微批；1-based 为第 {rec['resume_mb_index_in_step'] + 1} 个）"
    )
    lines.append(
        f"- 每 rank 微批序数下界：**`{rec['done_mb_ordinal']}`**"
        f"（= {rec['committed_updates']}×{rec['grad_accum_steps']} "
        f"+ {rec['completed_microbatches_in_step']}）"
    )
    seg = rec["resume_segment"]
    lines.append(
        f"- 续训段范围：微批序数 `{seg['mb_ordinal_range'][0]}.."
        f"{seg['mb_ordinal_range'][1] - 1}`，每 rank {seg['microbatches_per_rank']} 个微批 / "
        f"{seg['keys_per_rank']} 个样本键，全 rank 合计 {seg['total_keys_across_ranks']} 键"
    )
    lines.append("")
    rows = []
    for rank_text, bound in rec["per_rank_lower_bound"].items():
        cursor = bound["lower_bound_cursor"]
        first = bound["first_consumed_key"]
        rows.append(
            [
                rank_text,
                ", ".join(bound["shard_assignment"]),
                f"{cursor['shard_id']}#{cursor['shard_offset']}",
                f"stream@{cursor['stream_offset']}",
                f"`{first['key']}`",
                f"{first['shard_id']}#{first['shard_offset']}",
            ]
        )
    lines.append(
        _table(
            ["Rank", "分片归属（遍历顺序）", "下界游标(分片#偏移)", "拼接流偏移", "恢复首键", "首键规范偏移"],
            rows,
        )
    )
    lines.append("")
    lines.append("下界不变量校验：")
    for name, check in rec["invariants"].items():
        lines.append(f"- {'✅' if check['passed'] else '❌'} `{name}`：{check['description']}")
    lines.append("")
    lines.append("## 2. Rank 分片归属对照")
    lines.append("")
    rows = []
    for item in assignment:
        rows.append(
            [
                item["rank"],
                ", ".join(item["shard_assignment"]),
                item["pool_length"],
                item["global_step_count"],
                item["microbatch_count"],
                item["samples_per_global_step"],
            ]
        )
    lines.append(
        _table(["Rank", "分片归属", "拼接流键数", "全局步数", "微批数", "每步键数"], rows)
    )
    lines.append("")
    lines.append(
        "恢复后各 rank 归属与抢占前配置完全一致（同一 `sampling_config.json` 展开），"
        "遍历顺序为表中分片顺序 + 步块内确定性打乱。"
    )
    lines.append("")
    lines.append("## 3. 采样随机状态重放摘要")
    lines.append("")
    lines.append(
        f"- 主种子：`{data['config']['seed']}`；重放依据：已提交步数 "
        f"{rec['committed_updates']} 与步内已完成微批数。"
    )
    lines.append("")
    rows = []
    for rank_text, summary in replay["ranks"].items():
        rows.append(
            [
                rank_text,
                summary["resume_global_step"],
                summary["perm_fingerprint"],
                "一致" if summary["replay_matches_plan"] else "不一致",
                ", ".join(f"`{key}`" for key in summary["resume_first_microbatch_keys"]),
            ]
        )
    lines.append(
        _table(["Rank", "恢复首步", "排列指纹", "重放校验", "恢复首个微批键序列"], rows)
    )
    lines.append("")
    lines.append("完整排列（局部下标）见 `out/sites.json` 与 `out/recovery_report.json` 的 `replay_summary`。")
    lines.append("")
    lines.append("## 4. 晚到补传片段与回填")
    lines.append("")
    if late["affected_shard_count"] == 0:
        lines.append("- 抢占后无新增分片键，无需回填。")
    else:
        lines.append(
            f"- 受影响分片：{', '.join(late['affected_shard_ids'])}；"
            f"新增补传键 {late['total_added_keys']} 个；"
            f"需回填分片：{', '.join(late['backfill_shard_ids'])}"
        )
        lines.append("- 被跳过的补传样本键（未进入抢占前/安全续训账本）：")
        for key in late["skipped_retransmission_keys"]:
            lines.append(f"  - `{key}`")
        lines.append("")
        for shard in late["shards"]:
            lines.append(f"### 分片 `{shard['shard_id']}`（rank {shard['rank']}）")
            lines.append(
                f"- 索引键数 {shard['pre_key_count']} → {shard['post_key_count']}，"
                f"更早采集键 {shard['earlier_collected_count']} 个，"
                f"回填判定：**{'需要回填' if shard['backfill_required'] else '不需要'}**"
            )
            impact = shard["window_impact"]
            if impact["changes"]:
                lines.append("")
                rows = []
                for change in impact["changes"]:
                    before = change["before"]
                    after = change["after"]
                    rows.append(
                        [
                            change["window_id"],
                            change["kind"],
                            ", ".join(change["added_keys"]) or "-",
                            "-"
                            if before is None
                            else f"n={before['sample_count']},mean={before['mean_spm']},"
                            f"max={before['max_spm']},flag={before['flagged']}",
                            "-"
                            if after is None
                            else f"n={after['sample_count']},mean={after['mean_spm']},"
                            f"max={after['max_spm']},flag={after['flagged']}",
                        ]
                    )
                lines.append(
                    _table(["判定窗口", "变化类型", "补入键", "回填前", "回填后"], rows)
                )
                lines.append(
                    f"- 新触发异常窗口：{', '.join(impact['newly_flagged_windows']) or '无'}；"
                    "补传键采集时间早于分片原有范围，回填前对应时间桶样本缺失，"
                    "桨频尖峰不会进入判定；回填后需重算这些窗口的桨频统计与异常标签，"
                    "避免异常判定漂移。"
                )
            else:
                lines.append(
                    "- 补传键未改变完整判定窗口统计（可能落在不完整桶），仍建议回填以保证样本流完整。"
                )
            lines.append("")
    lines.append("## 5. 账本核对结论")
    lines.append("")
    for name, summary in ledger_summary["comparisons"].items():
        lines.append(
            f"- **{name}**：重叠键 {summary['overlap_key_count']}，"
            f"缺失键（相对全集）{summary['missing_count']}，"
            f"无重复={summary['no_duplication']}，无遗漏={summary['no_omission']}，"
            f"首个分歧={_format_first_divergence(summary.get('first_divergence'))}"
        )
    lines.append("")
    lines.append("## 6. 续训段逐键比对")
    lines.append("")
    lines.append(
        f"- 安全续训段 vs 未中断基线对应段：序列一致={compare_summary['sequence_matches']}，"
        f"键集合重叠 {compare_summary['set_diff']['intersection']} / "
        f"续训独有 {compare_summary['set_diff']['resume_only']} / "
        f"基线独有 {compare_summary['set_diff']['baseline_only']}，"
        f"桨频指标指纹一致={compare_summary['metrics']['fingerprint_match']}"
    )
    lines.append("- 产物：`out/resume_compare.json`、`out/ledger_diff.json`、`out/sites.json`")
    lines.append("")
    lines.append("## 7. 风险提示与运维动作")
    lines.append("")
    for risk in data["risks"]:
        lines.append(f"- {risk}")
    lines.append("")
    return "\n".join(lines) + "\n"


def render_compare_report(data: dict[str, Any]) -> str:
    lines = ["# 续训段 vs 未中断基线 逐键比对报告", ""]
    lines.append(f"- 比对段微批序数范围：`{data['segment']['mb_ordinal_range']}`")
    lines.append(f"- 每 rank 键数：续训 {data['resume_key_count']} / 基线 {data['baseline_key_count']}")
    lines.append(f"- 消费顺序序列逐键一致：**{data['sequence_matches']}**")
    lines.append(
        f"- 键集合：重叠 {data['set_diff']['intersection']}，"
        f"续训独有 {data['set_diff']['resume_only']}，"
        f"基线独有 {data['set_diff']['baseline_only']}"
    )
    lines.append(f"- 计划重放序列三方一致：{data['plan_replay_matches']}")
    metrics = data["metrics"]
    lines.append("")
    lines.append("## 桨频异常检测指标可比性")
    lines.append("")
    lines.append(
        f"- 段内样本数：{metrics['resume']['sample_count']}；"
        f"桨频均值 {metrics['resume']['mean_spm']} spm，峰值 {metrics['resume']['max_spm']} spm；"
        f"判定窗口 {metrics['resume']['window_count']} 个，"
        f"异常窗口 {metrics['resume']['flagged_window_count']} 个"
    )
    lines.append(
        f"- 指标指纹：续训 `{metrics['resume']['fingerprint']}` / "
        f"基线 `{metrics['baseline']['fingerprint']}`"
    )
    lines.append(f"- 指纹一致：**{metrics['fingerprint_match']}**")
    lines.append("")
    lines.append("可比性依据：")
    for basis in data["comparability_basis"]:
        lines.append(f"- {basis}")
    lines.append("")
    rows = []
    resume_windows = {row["window_id"]: row for row in metrics["resume"]["window_rows"]}
    baseline_windows = {row["window_id"]: row for row in metrics["baseline"]["window_rows"]}
    for window_id in sorted(set(resume_windows) | set(baseline_windows)):
        left = resume_windows.get(window_id)
        right = baseline_windows.get(window_id)
        rows.append(
            [
                window_id,
                "-"
                if left is None
                else f"n={left['sample_count']},mean={left['mean_spm']},"
                f"max={left['max_spm']},flag={left['flagged']}",
                "-"
                if right is None
                else f"n={right['sample_count']},mean={right['mean_spm']},"
                f"max={right['max_spm']},flag={right['flagged']}",
                "一致" if left == right else "分歧",
            ]
        )
    lines.append(_table(["判定窗口", "安全续训段", "未中断基线段", "核对"], rows))
    lines.append("")
    return "\n".join(lines) + "\n"
