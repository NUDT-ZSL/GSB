"""Human-readable deterministic review rendering."""

from __future__ import annotations

from typing import Any


def _short(value: Any, length: int = 16) -> str:
    text = str(value)
    return text if len(text) <= length else text[:length] + "…"


def render_review(report: dict[str, Any]) -> str:
    account = report["account"]
    lines: list[str] = []
    lines.append(f"# 提交影响复核报告 · {report['scenario_title']}")
    lines.append("")
    lines.append(f"- Run Key: `{report['run_key']}`")
    lines.append(f"- Seed: `{report['seed']}`")
    lines.append(f"- Commit: `{report['commit'].get('commit_id', report['commit'].get('id', 'unknown'))}`")
    lines.append(f"- 输入指纹: `{report['input_fingerprint']}`")
    lines.append(f"- 提交说明: {report['commit'].get('message', '')}")
    lines.append("")
    lines.append("## 裁决总览")
    lines.append("")
    lines.append(
        f"- 受影响目标: {account['affected_target_count']}；"
        f"复用 {account['verdict_counts']['reuse']}，"
        f"部分重建 {account['verdict_counts']['partial_rebuild']}，"
        f"保守重建 {account['verdict_counts']['rebuild']}"
    )
    lines.append(
        f"- 目标缓存键命中: {account['target_cache_key_hit_count']}/"
        f"{account['affected_target_count']}（{account['target_cache_key_hit_rate']:.2%}）；"
        f"单元键命中 {account['unit_cache_hit_count']}/{account['unit_cache_total']}"
        f"（{account['unit_cache_hit_rate']:.2%}）"
    )
    lines.append(
        f"- 测试: 执行 {account['test_totals']['run_count']}，"
        f"跳过 {account['test_totals']['skipped_count']}，"
        f"范围外 {account['test_totals']['out_of_scope_count']}；"
        f"计划耗时 {account['budget']['selected_planned_duration_ms']}ms / "
        f"预算 {account['budget']['total_ms']}ms，余量 "
        f"{account['budget']['budget_remaining_ms']}ms（{account['budget']['budget_status']}）"
    )
    lines.append(f"- 降级事件: {account['degradation_event_count']}")
    lines.append("")

    lines.append("## 逐目标引入路径与裁决")
    lines.append("")
    for target in report["target_decisions"]:
        lines.append(f"### {target['target_id']} · {target['verdict_label']} `{target['verdict']}`")
        lines.append("")
        lines.append(f"- 触发变更: {', '.join(target['trigger_files'])}")
        primary = target["introduction"]["primary_path"]
        lines.append(f"- 主引入路径: `{primary['path']}`")
        lines.append(f"- 路径上触发文件: {', '.join(primary['trigger_files'])}")
        if target["introduction"]["path_count"] > 1:
            lines.append(f"- 其他路径数: {target['introduction']['path_count'] - 1}（完整路径见 decision.json）")
        cache = target["cache"]
        lines.append(
            f"- 目标缓存键: `{cache['cache_key']}`"
            + (f"；命中 `{cache['cache_record_id']}` / `{cache['artifact_id']}`" if cache["cache_hit"]
               else "；无精确命中")
        )
        lines.append(f"- 逻辑键: `{cache['logical_cache_key']}`")
        if target["declaration"]["conflicts"]:
            conflict_fields = ", ".join(
                f"{c['scope']}.{c['field']}({'/'.join(c['declaration_versions'])})"
                for c in target["declaration"]["conflicts"]
            )
            lines.append(f"- 声明冲突: {conflict_fields}")
        lines.append(f"- 测试账目: 执行 {target['test_account']['run_count']}，跳过 {target['test_account']['skipped_count']}")
        lines.append("- 裁决依据:")
        for reason in target["reasons"]:
            lines.append(f"  - {reason}")
        lines.append("- 单元缓存账目:")
        for unit in target["units"]:
            record = unit.get("cache_record_id") or "MISS"
            lines.append(
                f"  - `{unit['unit']}` → `{unit['verdict']}`；key `{_short(unit['cache_key'], 12)}`；"
                f"记录 `{record}`；原因 `{unit['reasons'][0]}`"
            )
        lines.append("")

    selection = report["test_selection"]
    lines.append("## 必须执行测试")
    lines.append("")
    if selection["selected_tests"]:
        lines.append("| 测试 | 覆盖目标 | 预计耗时 | 依据 |")
        lines.append("| --- | --- | ---: | --- |")
        for test in selection["selected_tests"]:
            targets = ", ".join(sorted({p["target_id"] for p in test["covered_points"]}))
            reasons = ", ".join(test["reasons"])
            lines.append(f"| `{test['test_id']}` | {targets} | {test['estimated_duration_ms']}ms | {reasons} |")
    else:
        lines.append("无。")
    lines.append("")

    lines.append("## 跳测证据链")
    lines.append("")
    if selection["skipped_tests"]:
        for test in selection["skipped_tests"]:
            lines.append(f"### `{test['test_id']}` · {test['test_name']}")
            lines.append("")
            lines.append(f"- 跳过依据: `{test['skip_reason']}`")
            lines.append(f"- 最新历史通过: `{test['latest_evidence_id']}` at round {test['historical_pass_round']}")
            margin = test["budget_margin"]
            lines.append(
                f"- 超时预算余量: {margin['budget_remaining_ms']}ms "
                f"(总预算 {margin['budget_total_ms']}ms，执行计划 {margin['selected_planned_duration_ms']}ms)"
            )
            for guarantee in test["coverage_guarantees"]:
                coverage = []
                if guarantee["reuse_safe"]:
                    coverage.append(f"目标 `{guarantee['target_id']}` 判定复用安全，键 `{_short(guarantee['target_cache_key'], 12)}`")
                if guarantee["covered_by_executing_tests"]:
                    coverage.append("由执行测试覆盖: " + ", ".join(guarantee["covered_by_executing_tests"]))
                evidence_ids = guarantee["matching_current_key_evidence"]
                if evidence_ids:
                    coverage.append("当前键证据: " + ", ".join(evidence_ids))
                lines.append(f"- 覆盖保障 `{guarantee['target_id']}`: " + "；".join(coverage))
            chain = "; ".join(
                f"{item['evidence_id']}@r{item['round']}={item['status']}"
                for item in test["evidence_chain"]
            )
            lines.append(f"- 证据链: {chain}")
            lines.append("")
    else:
        lines.append("无跳测。")
        lines.append("")

    delta = report["degradation_recomputation"]["test_selection_delta"]
    lines.append("## 降级重算变化")
    lines.append("")
    lines.append(f"- 降级事件数: {len(report['degradation_recomputation']['degradation_events'])}")
    lines.append(
        f"- 受影响集合前后一致: {not report['degradation_recomputation']['recomputed_impact']['affected_set_changed']}；"
        f"保守重建 {len(report['degradation_recomputation']['recomputed_impact']['conservative_rebuild_target_ids'])} 个，"
        f"部分重建 {len(report['degradation_recomputation']['recomputed_impact']['partial_rebuild_target_ids'])} 个"
    )
    lines.append(f"- 因降级提升为执行: {', '.join(delta['promoted_to_run']) or '无'}")
    lines.append(f"- 从跳测清单移除: {', '.join(delta['removed_from_skip']) or '无'}")
    lines.append("")
    lines.append("> 本报告由标准库内核确定性生成；完整逐路径、键组件与证据字段见同目录 `decision.json`。")
    return "\n".join(lines) + "\n"
