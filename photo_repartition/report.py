"""均衡度对比 Markdown 报告（业务要求 8）。"""

from __future__ import annotations

from typing import Any


def _percent(value: float) -> str:
    return f"{value * 100:.2f}%"


def _ratio(value: float) -> str:
    return f"{value:.4f}"


def render_markdown_report(bundle: dict[str, Any]) -> str:
    config = bundle["config"]
    parse_summary = bundle["parse_summary"]
    skew = bundle["skew_evaluation"]
    sampling = bundle["sampling_estimation"]
    balance = bundle["balance_comparison"]
    uniqueness = bundle["uniqueness_check"]
    split_conservation = bundle["split_conservation"]
    byte_conservation = bundle["byte_conservation"]
    lines: list[str] = []

    lines.append("# 照片副本重分区均衡度对比报告")
    lines.append("")
    lines.append("## 1. 运行配置")
    lines.append("")
    lines.append(f"- 固定种子: `{config['seed']}`")
    lines.append(f"- 采样比例: `{config['sample_rate']}`")
    lines.append(f"- 低置信样本下限: `{config['min_sample']}`")
    lines.append(f"- 过载倾斜阈值: `{config['skew_threshold']}`")
    lines.append("")

    lines.append("## 2. 解析结果")
    lines.append("")
    lines.append(f"- 接受副本记录: {parse_summary['accepted_count']}")
    lines.append(f"- 拒绝记录: {parse_summary['rejected_count']}")
    lines.append("- 拒绝明细（行号 / 原因）:")
    for item in parse_summary["rejected_lines"]:
        lines.append(f"  - 第 {item['line_number']} 行: {item['reason']}")
    lines.append("")

    lines.append("## 3. 初始分区倾斜评估")
    lines.append("")
    lines.append(f"- 分区（目录）数量: {skew['partition_count']}")
    lines.append(
        f"- 字节最大/平均比: {_ratio(skew['byte_skew_ratio'])}，最重目录 `{skew['byte_heaviest_directory']}`"
    )
    lines.append(
        f"- 条数最大/平均比: {_ratio(skew['count_skew_ratio'])}，最重目录 `{skew['count_heaviest_directory']}`"
    )
    lines.append(f"- 双维度是否同向: {'是' if skew['dimensions_aligned'] else '否'}")
    lines.append(f"- 主导维度: {skew['dominant_dimension']}")
    lines.append("")

    lines.append("## 4. 采样预估与低置信处理")
    lines.append("")
    lines.append(
        f"- 总体样本量: {sampling['sample_size']} / {sampling['population_size']}"
    )
    lines.append(f"- 全局误差上限（最大相对误差）: {_percent(sampling['global_error_bound'])}")
    lines.append(f"- 全局相对误差 RMSE: {_percent(sampling['global_rmse'])}")
    lines.append("- 各目录估算:")
    for label, estimate in sorted(sampling["estimates"].items()):
        confidence = "低置信" if estimate["low_confidence"] else "正常"
        lines.append(
            "  - `{}` 样本 {} 条，估算 {} 字节，真值 {} 字节，相对误差 {}，{}".format(
                label,
                estimate["sample_count"],
                estimate["estimated_bytes"],
                estimate["true_bytes"],
                _percent(estimate["relative_error"]),
                confidence,
            )
        )
    if bundle["low_confidence_overrides"]:
        lines.append("- 低置信目录处理记录:")
        for label, item in sorted(bundle["low_confidence_overrides"].items()):
            lines.append(
                f"  - `{label}`: {item['action']}（样本 {item['sample_count']} 条，"
                f"估算 {item['estimated_bytes']} -> 采用 {item['effective_bytes']}）"
            )
    else:
        lines.append("- 无低置信目录，拆分决策全部采用采样估算值。")
    lines.append("")

    lines.append("## 5. 过载识别与加盐拆分方案")
    lines.append("")
    decisions = bundle["overload_decisions"]
    if decisions:
        lines.append("| 目录 | 有效字节 | 相对平均比 | 子分区数 | 低置信 |")
        lines.append("| --- | ---: | ---: | ---: | --- |")
        for decision in decisions:
            lines.append(
                "| `{}` | {} | {} | {} | {} |".format(
                    decision["directory_label"],
                    decision["effective_bytes"],
                    _ratio(decision["ratio_to_average"]),
                    decision["subpartition_count"],
                    "是" if decision["low_confidence"] else "否",
                )
            )
    else:
        lines.append("- 没有目录超过过载阈值，未生成拆分方案。")
    lines.append("")
    partition_balance = bundle["partition_level_balance"]
    lines.append(
        f"- 拆分前分区最大/平均比: {_ratio(partition_balance['before_max_avg_ratio'])}"
    )
    lines.append(
        f"- 拆分后分区最大/平均比: {_ratio(partition_balance['after_max_avg_ratio'])}"
    )
    lines.append(
        f"- 分区级严格下降: {'是' if partition_balance['strictly_improved'] else '否'}"
    )
    lines.append("")

    lines.append("## 6. 节点分配与迁移")
    lines.append("")
    initial_balance = bundle["initial_node_balance"]
    final_balance = bundle["final_node_balance"]
    lines.append(
        f"- 重分区前节点字节最大/平均比: {_ratio(initial_balance['byte_max_avg_ratio'])}，最重 `{initial_balance['byte_heaviest_node']}`"
    )
    lines.append(
        f"- 重分区后节点字节最大/平均比: {_ratio(final_balance['byte_max_avg_ratio'])}，最重 `{final_balance['byte_heaviest_node']}`"
    )
    lines.append(
        f"- 重分区前条数最大/平均比: {_ratio(initial_balance['count_max_avg_ratio'])}"
    )
    lines.append(
        f"- 重分区后条数最大/平均比: {_ratio(final_balance['count_max_avg_ratio'])}"
    )
    lines.append(f"- 迁移副本数: {bundle['change_set']['move_count']}")
    lines.append(f"- 未迁移副本数: {bundle['change_set']['unchanged_count']}")
    lines.append("")
    lines.append("| 节点 | 前字节 | 后字节 | 前副本数 | 后副本数 |")
    lines.append("| --- | ---: | ---: | ---: | ---: |")
    initial_stats = bundle["initial_node_stats"]
    final_stats = bundle["final_node_stats"]
    for node in sorted(set(initial_stats) | set(final_stats)):
        before = initial_stats.get(node, {"total_bytes": 0, "replica_count": 0})
        after = final_stats.get(node, {"total_bytes": 0, "replica_count": 0})
        lines.append(
            f"| `{node}` | {before['total_bytes']} | {after['total_bytes']} | "
            f"{before['replica_count']} | {after['replica_count']} |"
        )
    lines.append("")

    lines.append("## 7. 守恒与唯一归属核对")
    lines.append("")
    lines.append(
        f"- 副本恰好出现一次: {'通过' if uniqueness['exactly_once'] else '失败'}"
    )
    lines.append(
        f"- 缺失副本数: {len(uniqueness['missing_replica_ids'])}，"
        f"重复副本数: {len(uniqueness['duplicate_replica_ids'])}，"
        f"越界副本数: {len(uniqueness['unexpected_replica_ids'])}"
    )
    lines.append(
        f"- 拆分不重不漏且字节守恒: {'通过' if split_conservation['all_conserved'] else '失败'}"
    )
    lines.append(
        f"- 重分区前后总字节守恒: {'通过' if byte_conservation['conserved'] else '失败'}"
        f"（{byte_conservation['before_total_bytes']} -> {byte_conservation['after_total_bytes']}）"
    )
    lines.append("")

    lines.append("## 8. 扩容审批结论")
    lines.append("")
    lines.append(
        f"- 重分区前节点字节最大/平均比: {_ratio(balance['before_byte_max_avg_ratio'])}"
    )
    lines.append(
        f"- 重分区后节点字节最大/平均比: {_ratio(balance['after_byte_max_avg_ratio'])}"
    )
    lines.append(f"- 绝对下降幅度: {_ratio(balance['absolute_reduction'])}")
    lines.append(
        f"- 均衡度是否严格下降: {'是，满足验收' if balance['strictly_improved'] else '否，需要复核'}"
    )
    lines.append("")
    return "\n".join(lines)
