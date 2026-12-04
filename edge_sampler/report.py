"""逐站点诊断视图（JSON + Markdown）与发现清单汇总。"""

from __future__ import annotations

from typing import Any

from .constants import event_type_label


def collect_findings(*groups: list[dict[str, Any]]) -> list[dict[str, Any]]:
    findings: list[dict[str, Any]] = []
    for group in groups:
        findings.extend(group or [])
    code_order = {"E_SITE": 0, "E_BUDGET": 1, "E_ARB": 2, "E_DIAG": 3, "E_VER": 4}
    findings.sort(
        key=lambda f: (
            code_order.get(f.get("code", ""), 9),
            str(f.get("site_id", "")),
            str(f.get("type", "")),
            str(f.get("kind", "")),
        )
    )
    return findings


def count_findings(findings: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for finding in findings:
        code = finding.get("code", "UNKNOWN")
        counts[code] = counts.get(code, 0) + 1
    return dict(sorted(counts.items()))


def build_diagnostic_view(
    *,
    sites: dict[str, dict[str, Any]],
    cell_records: list[dict[str, Any]],
    hierarchy_result: dict[str, Any],
    diag_result: dict[str, Any],
    findings: list[dict[str, Any]],
    summary: dict[str, Any],
) -> dict[str, Any]:
    cells_by_site: dict[str, list[dict[str, Any]]] = {}
    for record in cell_records:
        cells_by_site.setdefault(record["site_id"], []).append(record)

    site_views = []
    for sid in sorted(sites):
        site = sites[sid]
        records = sorted(cells_by_site.get(sid, []), key=lambda r: r["type"])
        diag = diag_result["site_diagnostics"].get(sid)
        site_views.append(
            {
                "site_id": sid,
                "name": site.get("name"),
                "level": site.get("level"),
                "parent_id": site.get("parent_id"),
                "budget": site.get("budget"),
                "budget_effective": next(
                    (r.get("budget_effective") for r in records if r.get("budget_effective") is not None),
                    site.get("budget"),
                ),
                "e_diag": bool(diag and diag.get("e_diag")),
                "e_diag_reasons": (diag or {}).get("e_diag_reasons", []),
                "cells": records,
            }
        )
    return {
        "view_schema": "edge-diagnostic-view/v1",
        "sort_order": "site_id asc, type asc（字典序稳定输出）",
        "summary": summary,
        "finding_counts": count_findings(findings),
        "hierarchy": hierarchy_result["hierarchy"],
        "sites": site_views,
    }


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}"
    return str(value)


def render_markdown(
    view: dict[str, Any],
    *,
    title: str = "边缘观测网络采样裁决诊断视图",
    burst_recovery: dict[str, Any] | None = None,
) -> str:
    lines: list[str] = []
    lines.append(f"# {title}")
    lines.append("")
    summary = view.get("summary", {})
    lines.append(
        f"- 种子：`{summary.get('seed')}`；站点数：{summary.get('site_count')}；"
        f"单元数：{summary.get('cell_count')}；事件总数：{summary.get('total_events')}"
    )
    lines.append(
        f"- 容差：{summary.get('tolerance_rel')}（门禁口径 `{summary.get('gate_basis')}`）；"
        f"不可重建单元：{summary.get('unreconstructable_count')}"
    )
    lines.append(
        "- 发现计数："
        + "，".join(f"`{code}`×{count}" for code, count in view.get("finding_counts", {}).items())
        or "无"
    )
    lines.append("")
    if burst_recovery:
        lines.append("## 注入突发片段恢复对照（自适应 vs 统一低采样）")
        lines.append("")
        lines.append(
            f"- 注入 {burst_recovery['summary']['injected_total']} 条突发触发事件："
            f"自适应采样恢复 {burst_recovery['summary']['adaptive_total_recovered']} 条，"
            f"统一 k={burst_recovery['episodes'][0]['legacy_uniform_stride'] if burst_recovery['episodes'] else '—'} "
            f"低采样仅恢复 {burst_recovery['summary']['legacy_total_recovered']} 条。"
        )
        lines.append("")
        lines.append("| 片段 | 站点/类型 | 时刻(s) | 注入 | 自适应k | 自适应恢复 | 旧策略k | 旧策略恢复 |")
        lines.append("|---|---|---:|---:|---:|---:|---:|---:|")
        for row in burst_recovery["episodes"]:
            lines.append(
                f"| {row['episode_id']}({row['kind']}) | {row['site_id']}/{row['type']} "
                f"| {row['at_sec']} | {row['injected_count']} | {row['adaptive_stride']} "
                f"| {row['adaptive_recovered']}/{row['injected_count']} "
                f"({row['adaptive_recovery_ratio']:.0%}) | {row['legacy_uniform_stride']} "
                f"| {row['legacy_recovered']}/{row['injected_count']} "
                f"({row['legacy_recovery_ratio']:.0%}) |"
            )
        lines.append("")
    lines.append("## 站点逐类型核对表（按站点编号、事件类型排序）")
    lines.append("")
    for site in view["sites"]:
        lines.append(
            f"### {site['site_id']} {site.get('name') or ''} "
            f"（层级 L{site.get('level')}，父={site.get('parent_id') or '根'}，"
            f"预算 {site.get('budget_effective')} 条）"
        )
        if site.get("e_diag"):
            lines.append(
                f"> **E_DIAG**：{'；'.join(site.get('e_diag_reasons', []))}"
            )
        lines.append("")
        lines.append(
            "| 事件类型 | 原始N | 基线速率/分 | 窗口速率/分 | 突变幅度 | 错误密度 | "
            "零样本 | 期望k | 最终k | 触发条件 | 层级仲裁 | 保留 | 偏差 | 相对偏差 | 可重建 |"
        )
        lines.append(
            "|---|---:|---:|---:|---:|---:|:---:|---:|---:|---|---|---:|---:|---:|:---:|"
        )
        for cell in site["cells"]:
            triggers = "<br>".join(t["code"] for t in cell.get("triggers", [])) or "—"
            arb = cell.get("arbitration")
            arb_text = "—"
            if arb:
                arb_text = (
                    f"继承自 {arb['inherited_from']}，k→{arb['resolved_stride']}"
                    if arb.get("direction") == "DOWNSTREAM_INHERITS_UPSTREAM"
                    else arb.get("direction", "—")
                )
            zero = "是" if cell.get("zero_sample") else ""
            ok = "✅" if cell.get("reconstructable") else "❌"
            lines.append(
                f"| {cell['type']}({event_type_label(cell['type'])}) | {cell['original_count']} "
                f"| {_fmt(cell.get('baseline_rate_per_min'))} | {_fmt(cell.get('window_rate_per_min'))} "
                f"| {_fmt(cell.get('surge_ratio'))} | {_fmt(cell.get('error_density'))} "
                f"| {zero} | {cell.get('desired_stride')} | {cell.get('final_stride')} "
                f"| {triggers} | {arb_text} | {cell.get('kept_count')} "
                f"| {cell.get('deviation')} | {_fmt(cell.get('relative_deviation'), 4)} | {ok} |"
            )
        lines.append("")
        flagged = [c for c in site["cells"] if not c.get("reconstructable")]
        if flagged:
            lines.append("**触发回查与诊断：**")
            for cell in flagged:
                trace = cell.get("trace") or {}
                peak = trace.get("peak_cluster") or {}
                anchor = peak.get("anchor_event") or {}
                lines.append(
                    f"- `{cell['type']}`：峰值簇 {peak.get('start_ts')}–{peak.get('end_ts')}s "
                    f"含 {peak.get('count')} 条；锚点事件 `{anchor.get('event_id')}` "
                    f"@ {anchor.get('ts')}s（error={anchor.get('error')}）；"
                    f"突变幅度={trace.get('surge_ratio')}，错误密度={trace.get('error_density')}"
                )
                for ep in trace.get("injected_episodes", []):
                    lines.append(
                        f"  - 注入片段 `{ep['episode_id']}`（{ep['kind']}）："
                        f"{ep['at_sec']}s 起 {ep['span_sec']}s 内 {ep['count']} 条，"
                        f"错误比例 {ep['error_ratio']}；{ep.get('note', '')}"
                    )
                recs = cell.get("recommendations", [])
                if recs:
                    for rec in recs:
                        lines.append(f"  - 建议：{rec.get('conclusion')}")
                else:
                    lines.append("  - **无可行调整（E_DIAG）**：预算/层级约束下找不到满足容差的细化方案。")
            lines.append("")
    return "\n".join(lines) + "\n"
