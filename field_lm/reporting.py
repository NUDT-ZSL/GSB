from __future__ import annotations

from typing import Any


def pct(value: float | None, digits: int = 4) -> str:
    if value is None:
        return "N/A"
    return f"{float(value) * 100:.{digits}f}%"


def render_markdown(report: dict[str, Any]) -> str:
    metrics = report.get("metrics", {})
    verdict = report.get("verdict", {})
    resource = report.get("resource", {})
    checks = report.get("checks", {})
    lines: list[str] = []
    lines.append("# 田野口语词扩展适配验收报告")
    lines.append("")
    lines.append(f"- 结论：**{'可用于新录音初稿' if verdict.get('usable') else '不可用于新录音初稿'}**")
    lines.append(f"- 版本标识：`{report.get('identity_key', report.get('config_hash', ''))}`")
    lines.append(f"- 词表版本：`{report.get('vocab_version')}`；留出划分：`{report.get('split_id')}`")
    lines.append(f"- 打包长度：`{report.get('pack_length')}`；参数量档位：`{report.get('param_tier')}`")
    lines.append(f"- 端到端耗时：`{resource.get('elapsed_seconds', 0):.2f}s`；峰值 RSS：`{resource.get('peak_rss_mib', 0):.1f} MiB`")
    lines.append("")
    lines.append("## 核心质量")
    lines.append("")
    lines.append("| 指标 | 结果 | 界限 | 判定 |")
    lines.append("|---|---:|---:|---|")
    lines.append(
        f"| 新增口语词留出准确率 | {pct(metrics.get('new_word_accuracy'))} | ≥60.00% | "
        f"{'通过' if checks.get('quality', {}).get('new_acc_pass') else '不通过'} |"
    )
    lines.append(
        f"| 基础模型旧词准确率 | {pct(metrics.get('old_word_accuracy_base'))} | 对照 | — |"
    )
    lines.append(
        f"| 适配后旧词准确率 | {pct(metrics.get('old_word_accuracy_adapted'))} | — | — |"
    )
    lines.append(
        f"| 旧词下降 | {pct(metrics.get('old_accuracy_drop'))} | ≤3.00% | "
        f"{'通过' if checks.get('quality', {}).get('old_drop_pass') else '不通过'} |"
    )
    lines.append(
        f"| 新词更新覆盖最低值 | {pct(metrics.get('new_update_min_coverage'))} | 按频次/份额阈值 | "
        f"{'通过' if checks.get('update', {}).get('new_update_pass') else '不通过'} |"
    )
    lines.append(
        f"| 旧行大幅变化元素比例 | {pct(metrics.get('old_large_change_element_ratio'), 6)} | ≤5.00% | "
        f"{'通过' if checks.get('update', {}).get('old_update_pass') else '不通过'} |"
    )
    lines.append("")
    lines.append("## 数据、归属与损失")
    lines.append("")
    oov = checks.get("oov", {})
    loss = checks.get("loss", {})
    lines.append(f"- 语料句对数：`{report.get('corpus_pair_count')}`；丢弃句对：`{oov.get('dropped_pair_count', 0)}`（上限 `{oov.get('drop_limit', 0)}`）")
    lines.append(f"- OOV 片段数：`{oov.get('oov_fragment_count', 0)}`；处理不一致：`{oov.get('inconsistent_fragment_count', 0)}`；打包截断改变结论：`{oov.get('boundary_truncation_changed_count', 0)}`")
    lines.append(f"- 损失审计窗口：`{loss.get('window_count', 0)}`；相对偏差超 `1e-4` 窗口：`{loss.get('windows_over_relative_tol', 0)}`；归属错误：`{loss.get('attribution_errors', 0)}`；词元计数不一致窗口：`{loss.get('class_count_mismatch_windows', 0)}`")
    lines.append(f"- 窗口有效词元分类计数：`{loss.get('global_class_counts', {})}`")
    lines.append("")
    lines.append("## 资源组合")
    lines.append("")
    for combo in resource.get("combos", []):
        lines.append(
            f"- `{combo['name']}`：time_ok={combo['time_ok']}，memory_ok={combo['memory_ok']}，成立={combo['ok']}"
        )
    lines.append("")
    lines.append("## 频次档与词形类别")
    lines.append("")
    strata = report.get("strata", {}).get("strata", {})
    for dimension, title in (("frequency_band", "频次档"), ("form_class", "词形类别"), ("band_form", "频次×词形")):
        lines.append(f"### {title}")
        lines.append("")
        lines.append("| 档 | 新词数 | 留出词元 | 新词准确率 | 旧词下降 | 小样本 | 纳入汇总 |")
        lines.append("|---|---:|---:|---:|---:|---|---|")
        for item in strata.get(dimension, {}).values():
            retention = item.get("old_retention", {})
            lines.append(
                f"| {item['key']} | {item['new_word_count']} | {item['new_holdout_targets']} | "
                f"{pct(item['new_accuracy'])} | {pct(retention.get('old_accuracy_drop'))} | "
                f"{'是' if item['small_sample'] else '否'} | {'否' if not item['included_in_summary'] else '是'} |"
            )
        lines.append("")
    flagged = report.get("strata", {}).get("flagged_small_strata", [])
    if flagged:
        lines.append("## 小样本档（单独标出，不参与汇总结论）")
        lines.append("")
        for item in flagged:
            lines.append(f"- `{item['key']}`：新词 {item['new_word_count']} 个，留出目标 {item['new_holdout_targets']} 个，准确率 {pct(item['new_accuracy'])}")
        lines.append("")
    lines.append("## 验收判定明细")
    lines.append("")
    for name, passed in verdict.get("checks", {}).items():
        lines.append(f"- {name}: **{'PASS' if passed else 'FAIL'}**")
    if verdict.get("failure_reasons"):
        lines.append("")
        lines.append("失败原因：")
        for reason in verdict["failure_reasons"]:
            lines.append(f"- {reason}")
    lines.append("")
    return "\n".join(lines)
