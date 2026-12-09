from __future__ import annotations

from typing import Any


def _bool_mark(value: bool) -> str:
    return "通过" if value else "未通过"


def _scientific(value: float) -> str:
    return f"{float(value):.3e}"


def render_markdown(verdict: dict[str, Any]) -> str:
    gates = verdict["gates"]
    performance = gates["performance_time_memory_tradeoff"]
    scaling = gates["fourfold_scaling"]
    correctness = gates["required_matrix_correctness"]
    consistency = gates["ownership_and_cross_split_consistency"]
    snapshots = gates["snapshot_version_compatibility"]

    lines: list[str] = []
    lines.append("# 包裹分片推理核验报告")
    lines.append("")
    lines.append(f"- 裁定：**{verdict['decision']}**")
    lines.append(f"- 运行批次矩阵：`{verdict['matrix_id']}`")
    lines.append(f"- 生成时间（UTC）：{verdict['generated_at_utc']}")
    lines.append(f"- 内核版本：`parcel-shard-kernel {verdict['kernel_version']}`")
    lines.append("")
    lines.append("## 闸门汇总")
    lines.append("")
    lines.append("| 闸门 | 要求 | 实测 | 结论 |")
    lines.append("|---|---|---|---|")
    lines.append(
        f"| 逐样本标签与置信度 | N=1/2/4/8 及多种顺序；标签全一致，相对偏差≤1e-4，N≥4 p99≤1e-5 | "
        f"案例 {correctness['case_count']}，标签错配 {correctness['label_mismatches']}，"
        f"归属错配 {correctness['ownership_mismatches']}，最大相对偏差 {_scientific(correctness['global_max_rel_error'])}，"
        f"最大 p99 {_scientific(correctness['global_max_p99'])} | {_bool_mark(correctness['pass'])} |"
    )
    lines.append(
        f"| 归属与跨切分一致 | 归属错配 0；条码集合相同；同包裹跨切分逐字段一致 | "
        f"比对样本 {consistency['samples_compared']}，字段不一致 {consistency['exact_field_mismatches']}，"
        f"条码集合异常 {consistency['barcode_set_mismatches']} | {_bool_mark(consistency['pass'])} |"
    )
    lines.append(
        f"| 分片快照版本 | 版本/指纹一致，拒绝跨版本混用 | 校验快照 {snapshots['snapshots_checked']}，"
        f"账目复算 {snapshots['accounts_recomputed']}，异常 {snapshots['errors']} | {_bool_mark(snapshots['pass'])} |"
    )
    lines.append(
        f"| 耗时与内存互换 | S≥2.5；R≤min(2.6, 2.0+0.4(S-2.5)) | S={performance['speedup']:.3f}，"
        f"PSS 内存比={performance['memory_ratio_pss']:.3f}，允许上限={performance['memory_allowed_by_tradeoff']:.3f}，"
        f"单进程峰值 RSS 比={performance['process_memory_ratio']:.3f} | {_bool_mark(performance['pass'])} |"
    )
    lines.append(
        f"| 四倍扩样 | 时间增长≤3.2，内存增长≤2.2，偏差/归属不变 | 时间增长={scaling['time_growth']:.3f}，"
        f"PSS 内存增长={scaling['memory_growth']:.3f} | {_bool_mark(scaling['pass'])} |"
    )
    lines.append("")
    lines.append("## 性能观测")
    lines.append("")
    lines.append(
        f"- 单进程全量串行参考中位计时（{performance.get('baseline_timing_repeats', 1)} 次）："
        f"`{performance['baseline_wall_seconds']:.3f}s`"
    )
    lines.append(
        f"- 分片配置中位数墙钟（{performance.get('shard_repeat_count', 1)} 次独立进程池）："
        f"`{performance['shard_wall_seconds']:.3f}s`"
    )
    lines.append(f"- 加速比：`{performance['speedup']:.3f}x`")
    lines.append(f"- 参考峰值 PSS：`{performance['baseline_peak_pss_bytes'] / 1024 / 1024:.1f} MiB`")
    lines.append(f"- 分片进程树峰值 PSS：`{performance['shard_tree_pss_peak_bytes'] / 1024 / 1024:.1f} MiB`")
    lines.append(
        f"- 最大单进程峰值 RSS：`{performance['shard_max_process_peak_rss_bytes'] / 1024 / 1024:.1f} MiB`；"
        f"参考峰值 RSS：`{performance['baseline_peak_rss_bytes'] / 1024 / 1024:.1f} MiB`"
    )
    lines.append("")
    lines.append("## 四倍扩样观测")
    lines.append("")
    lines.append(
        f"- 基准批次墙钟中位数：`{scaling['base_wall_seconds']:.3f}s`；"
        f"四倍批次：`{scaling['scaled_wall_seconds']:.3f}s`；增长 `{scaling['time_growth']:.3f}x`"
    )
    lines.append(
        f"- 基准进程树 PSS 峰值：`{scaling['base_tree_pss_peak_bytes'] / 1024 / 1024:.1f} MiB`；"
        f"四倍批次：`{scaling['scaled_tree_pss_peak_bytes'] / 1024 / 1024:.1f} MiB`；"
        f"增长 `{scaling['memory_growth']:.3f}x`"
    )
    lines.append("")
    lines.append("## 逐轮案例")
    lines.append("")
    lines.append("| 批次 | 案例 | 片数 | 投递顺序 | 片内顺序 | 墙钟(s) | 最大相对偏差 | p99 | 标签错配 | 归属错配 | 结论 |")
    lines.append("|---|---|---:|---|---|---:|---:|---:|---:|---:|---|")
    for batch_name, batch_data in verdict["batches"].items():
        for case in batch_data["case_results"]:
            config = case["config"]
            lines.append(
                f"| {batch_name} | {case['case_id']} | {config['shard_count']} | "
                f"{config['delivery_strategy']}:{config.get('delivery_seed')} | {config['intra_strategy']} | "
                f"{case['wall_seconds']:.3f} | {_scientific(case['max_relative_error'])} | "
                f"{_scientific(case['p99_relative_error'])} | {case['label_mismatches']} | "
                f"{case['ownership_mismatches']} | {_bool_mark(case['pass'])} |"
            )
    lines.append("")
    lines.append("## 产物与复算")
    lines.append("")
    for name, path in verdict["artifacts"].items():
        lines.append(f"- `{name}`: `{path}`")
    lines.append("")
    lines.append("复跑命令：")
    lines.append("")
    lines.append("```bash")
    lines.append(verdict["reproduction_command"])
    lines.append("```")
    lines.append("")
    lines.append("每个案例目录均包含 `snapshot.json`、`sample_account.csv`、`deviation_list.csv`、`ownership_map.csv`、")
    lines.append("`sample_results.jsonl`、`run_report.json` 与 `recomputed_verification.json`。")
    return "\n".join(lines) + "\n"
